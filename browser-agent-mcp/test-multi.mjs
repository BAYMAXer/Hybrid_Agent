// test-multi.mjs — 验证多会话（多台浏览器）、令牌鉴权、按 target 路由
// 令牌语义：本机回环免令牌（零配置）；来自局域网地址的连接必须带正确令牌。
import { spawn } from 'node:child_process';
import os from 'node:os';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = 17910;
const TOKEN = 'secret-token-123';

function lanIp() {
  const ifs = os.networkInterfaces();
  for (const name of Object.keys(ifs)) {
    for (const a of ifs[name] || []) {
      if (a && a.family === 'IPv4' && !a.internal) return a.address;
    }
  }
  return null;
}
const LAN = lanIp();
console.log('LAN_IP :: ' + LAN);

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_HOST: '0.0.0.0', BAGENT_WS_PORT: String(PORT), BAGENT_WS_TOKEN: TOKEN, AUTO_LAUNCH_CHROME: '0' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', () => {});

let buf = '';
const q = [];
let waiter = null;
child.stdout.on('data', (d) => {
  buf += d.toString();
  let i;
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i).replace(/\r$/, '');
    buf = buf.slice(i + 1);
    if (!line.trim()) continue;
    if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line);
  }
});
const readLine = (t = 20000) => new Promise((res, rej) => {
  if (q.length) return res(q.shift());
  waiter = res;
  setTimeout(() => rej(new Error('readLine timeout')), t);
});
let seq = 0;
async function rpc(method, params) {
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'm-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}
const call = async (name, args) => {
  const r = await rpc('tools/call', { name, arguments: args || {} });
  return r.result && r.result.structuredContent;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function mockPlugin(sid, { token = TOKEN, host = '127.0.0.1' } = {}) {
  const state = { sid, starts: [], host };
  const q2 = [`sid=${sid}`];
  if (token) q2.push('token=' + token);
  const ws = new WebSocket(`ws://${host}:${PORT}/ws?${q2.join('&')}`);
  state.opened = new Promise((res) => {
    ws.onopen = () => res(true);
    ws.onerror = () => res(false);
    setTimeout(() => res(false), 4000);
  });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type !== 'cmd') return;
    if (m.action === 'ensureReady') {
      ws.send(JSON.stringify({ type: 'result', id: m.id, ok: true, data: { state: { connected: true, anchor: { id: 1, url: 'about:blank' }, state: { state: 'authorized' } } } }));
    } else if (m.action === 'start') {
      state.starts.push(m.payload && m.payload.instruction);
      ws.send(JSON.stringify({ type: 'result', id: m.id, ok: true, data: { state: { state: 'running', task: { task_id: 'task-' + sid, state: 'running', step: 1 } } } }));
    } else {
      ws.send(JSON.stringify({ type: 'result', id: m.id, ok: true, data: { state: { state: 'running', task: { task_id: 'task-' + sid, state: 'running', step: 1 } } } }));
    }
  };
  return state;
}

const results = [];
const check = (n, c, x) => { results.push(!!c); console.log((c ? 'PASS' : 'FAIL') + ' - ' + n + (x !== undefined ? ' :: ' + JSON.stringify(x) : '')); };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'm', version: '1' } });
await sleep(300);

// 1) 局域网来源 + 错误令牌 → 拒绝
if (LAN) {
  const bad = mockPlugin('intruder', { token: 'wrong', host: LAN });
  check('局域网错误令牌被拒绝', (await bad.opened) === false, { host: LAN });
  // 2) 局域网来源 + 正确令牌 → 允许
  const good = mockPlugin('machine-LAN', { token: TOKEN, host: LAN });
  check('局域网正确令牌可接入', (await good.opened) === true, { host: LAN });
} else {
  console.log('SKIP - 无局域网 IP，跳过局域网令牌用例');
}

// 3) 本机回环不带令牌 → 允许（零配置）
const A = mockPlugin('machine-A', { token: '' });
const B = mockPlugin('machine-B', { token: '' });
check('本机回环免令牌可接入 A', (await A.opened) === true);
check('本机回环免令牌可接入 B', (await B.opened) === true);
await sleep(500);

const list = await call('browser_list_connections');
const sids = (list.connections || []).map((c) => c.sid);
check('会话列表包含 A 与 B', sids.includes('machine-A') && sids.includes('machine-B'), { sids, count: list.count });

// 4) 按 target 路由
const r1 = await call('start_browser_flow', { raw_user_message: 'A 的任务', target: 'machine-A' });
check('下发到 A 成功', r1 && r1.kind === 'pending', { kind: r1 && r1.kind });
check('A 收到任务、B 未收到', A.starts.length === 1 && B.starts.length === 0, { a: A.starts.length, b: B.starts.length });

const r2 = await call('start_browser_flow', { raw_user_message: 'B 的任务', target: 'machine-B' });
check('下发到 B 成功', r2 && r2.kind === 'pending', { kind: r2 && r2.kind });
check('B 收到任务、A 不增加', B.starts.length === 1 && A.starts.length === 1, { a: A.starts.length, b: B.starts.length });

// 5) 不存在的 target
const r3 = await rpc('tools/call', { name: 'start_browser_flow', arguments: { raw_user_message: 'x', target: 'nope' } });
check('不存在的 target 报错', !!(r3.result && r3.result.isError), { isError: r3.result && r3.result.isError });

child.kill();
console.log('\n==== ' + results.filter(Boolean).length + '/' + results.length + ' passed ====');
process.exit(results.every(Boolean) ? 0 : 1);
