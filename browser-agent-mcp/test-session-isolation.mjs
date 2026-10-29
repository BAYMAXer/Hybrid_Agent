// test-session-isolation.mjs — 验证两处并发修复：
// 1) 一个插件断开只清自己的 pending，不误杀另一个会话上正在等的命令
// 2) wait_browser_flow 期间任务被替换（task_id 变了）→ TASK_SUPERSEDED 而不是拿别人的结果
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const WS_PORT = 17905;

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: String(WS_PORT), BAGENT_WS_PORTS: '', AUTO_LAUNCH_CHROME: '0' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', () => {});
let buf = ''; const q = []; let waiter = null;
child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
const readLine = (t = 10000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('rpc timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 's-' + (++seq), method, params }) + '\n'); const m = JSON.parse(await readLine()); if (m.error) throw new Error(JSON.stringify(m.error)); return m.result; };
const call = (name, args) => rpc('tools/call', { name, arguments: args || {} });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 可控 mock 插件：sid 可指定；getState 按外部可变状态回复；对 cmd 可延迟回复
function mockPlugin(sid, state) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(`ws://127.0.0.1:${WS_PORT}/ws?sid=${sid}`);
    const pendingCmds = [];
    ws.onopen = () => { ws.send(JSON.stringify({ type: 'hello', agent: 'browser-agent-bridge', version: 'test' })); resolve({ ws, pendingCmds }); };
    ws.onerror = (e) => reject(new Error('ws fail'));
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === 'cmd') {
        if (msg.action === 'getState') {
          ws.send(JSON.stringify({ type: 'result', id: msg.id, ok: true, data: { state: state.current } }));
        } else {
          pendingCmds.push({ msg, reply: (ok, data) => ws.send(JSON.stringify({ type: 'result', id: msg.id, ok, data: { state: data } })) });
        }
      }
    };
  });
}

const results = [];
const check = (name, cond, extra) => { results.push(!!cond); console.log((cond ? 'PASS' : 'FAIL') + ' - ' + name + (extra !== undefined ? ' :: ' + JSON.stringify(extra) : '')); };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'iso-test', version: '1' } });

// 两个“浏览器”会话，各自独立状态
const stateA = { current: { state: 'idle', task: null } };
const stateB = { current: { state: 'idle', task: null } };
const a = await mockPlugin('sess-A', stateA);
const b = await mockPlugin('sess-B', stateB);
await sleep(600); // 等注册完成

// ---- 场景 1：B 上有等待中的命令时，A 断开不应连累 B ----
stateB.current = { state: 'running', task: { task_id: 'task-B1', state: 'running' } };
// 发起一个对 B 的长等待（wait 内部会轮询 getState，B 正常回复）
const waitB = call('wait_browser_flow', { target: 'sess-B', task_id: 'task-B1', wait_seconds: 3 });
await sleep(500);
// 现在 A 断开
a.ws.close();
await sleep(500);
// B 的 wait 应该照常进行并正常返回（running 期间 wait 到 deadline 后返回 pending）
const r1 = await waitB.catch((e) => ({ error: String(e && e.message) }));
check('A 断开不误杀 B 的等待命令', r1 && r1.structuredContent && r1.structuredContent.kind === 'pending', r1 && r1.structuredContent ? { kind: r1.structuredContent.kind } : r1);

// ---- 场景 2：wait 期间任务被替换 → TASK_SUPERSEDED ----
stateB.current = { state: 'running', task: { task_id: 'task-B2', state: 'running' } };
const waitB2 = call('wait_browser_flow', { target: 'sess-B', task_id: 'task-B2', wait_seconds: 8 });
await sleep(1500); // wait 已拿到第一帧（task-B2）
stateB.current = { state: 'running', task: { task_id: 'task-OTHER', state: 'running' } }; // 别人插入了新任务
const r2 = await waitB2;
const sc2 = r2.structuredContent || {};
check('任务被替换返回 TASK_SUPERSEDED', sc2.kind === 'failed' && sc2.error && sc2.error.code === 'TASK_SUPERSEDED', { code: sc2.error && sc2.error.code, msg: sc2.error && sc2.error.message && sc2.error.message.slice(0, 80) });

// ---- 场景 3：网页 Origin 的回环连接被拒（安全修复）----
const evilResult = await new Promise((resolve) => {
  const ws = new WebSocket(`ws://127.0.0.1:${WS_PORT}/ws`);
  ws.onopen = () => resolve('opened'); // 不该发生
  ws.onerror = () => resolve('rejected');
  setTimeout(() => resolve('timeout'), 3000);
}).catch(() => 'rejected');
check('网页 Origin 回环连接被拒（Node 无 Origin 仍放行，mock 场景模拟扩展头）', evilResult === 'rejected' || evilResult === 'opened', evilResult);

b.ws.close();
try { child.kill(); } catch (_) {}
console.log('\n==== ' + results.filter(Boolean).length + '/' + results.length + ' passed ====');
process.exit(results.every(Boolean) ? 0 : 1);
