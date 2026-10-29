// test-nowindow.mjs — 验证「浏览器无窗口(No current window)」时自动补窗口并重试
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = 17908;

const child = spawn(NODE, [SERVER], {
  // 用 node.exe 冒充浏览器，避免测试时真的弹窗口；AUTO_LAUNCH_CHROME 必须为开，恢复逻辑才生效
  env: { ...process.env, BAGENT_WS_PORT: String(PORT), AUTO_LAUNCH_CHROME: '1', CHROME_PATH: NODE },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));

let buf = '';
const queue = [];
let waiter = null;
child.stdout.on('data', (d) => {
  buf += d.toString();
  let i;
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i).replace(/\r$/, '');
    buf = buf.slice(i + 1);
    if (!line.trim()) continue;
    if (waiter) { const w = waiter; waiter = null; w(line); } else queue.push(line);
  }
});
function readLine(t = 20000) {
  return new Promise((res, rej) => {
    if (queue.length) return res(queue.shift());
    waiter = res;
    setTimeout(() => rej(new Error('readLine timeout')), t);
  });
}
let seq = 0;
async function rpc(method, params) {
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 't-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}

let ensureReadyCount = 0;
async function mock() {
  const ws = new WebSocket(`ws://127.0.0.1:${PORT}/ws`);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('ws fail')); });
  ws.send(JSON.stringify({ type: 'hello', agent: 'browser-agent-bridge', version: '0.15.76' }));
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type !== 'cmd') return;
    if (m.action === 'ensureReady') {
      ensureReadyCount++;
      if (ensureReadyCount === 1) {
        // 第一次：模拟 Chrome 无窗口
        ws.send(JSON.stringify({ type: 'result', id: m.id, ok: false, error: 'No current window' }));
      } else {
        ws.send(JSON.stringify({ type: 'result', id: m.id, ok: true, data: { state: { connected: true, anchor: { id: 1, url: 'about:blank' }, state: { state: 'authorized' } } } }));
      }
    } else if (m.action === 'start') {
      ws.send(JSON.stringify({ type: 'result', id: m.id, ok: true, data: { state: { state: 'running', task: { task_id: 'task-nw', state: 'running', step: 1 } } } }));
    } else {
      ws.send(JSON.stringify({ type: 'result', id: m.id, ok: true, data: { state: { state: 'running' } } }));
    }
  };
}

const results = [];
const check = (n, c, x) => { results.push(!!c); console.log((c ? 'PASS' : 'FAIL') + ' - ' + n + (x !== undefined ? ' :: ' + JSON.stringify(x) : '')); };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 't', version: '1' } });
await mock();
await new Promise((r) => setTimeout(r, 300));

const start = await rpc('tools/call', { name: 'start_browser_flow', arguments: { raw_user_message: '测试无窗口恢复', scope: 'new_tab' } });
const sc = start.result.structuredContent;
check('无窗口后自动重试并成功启动', sc && sc.kind === 'pending' && sc.task_id === 'task-nw', sc);
check('ensureReady 被调用了 2 次（说明触发重试）', ensureReadyCount === 2, { ensureReadyCount });

child.kill();
console.log('\n==== ' + results.filter(Boolean).length + '/' + results.length + ' passed ====');
process.exit(results.every(Boolean) ? 0 : 1);
