// test-mcp.mjs — 端到端测试 browser-agent-mcp.mjs（不依赖真实 Chrome 插件，用 mock 插件）
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const WS_PORT = 17903; // 避开正在运行的 daemon(17902)

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: String(WS_PORT), AUTO_LAUNCH_CHROME: '0' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', (d) => process.stderr.write('[srv-stderr] ' + d));
child.on('exit', (c) => console.log('[srv] exit', c));

let stdoutBuf = '';
let resolveLine = null;
const lineQueue = [];
child.stdout.on('data', (d) => {
  stdoutBuf += d.toString('utf8');
  let i;
  while ((i = stdoutBuf.indexOf('\n')) >= 0) {
    const line = stdoutBuf.slice(0, i).replace(/\r$/, '');
    stdoutBuf = stdoutBuf.slice(i + 1);
    if (!line.trim()) continue;
    if (resolveLine) { const r = resolveLine; resolveLine = null; r(line); }
    else lineQueue.push(line);
  }
});
function readLine(timeout = 5000) {
  return new Promise((res, rej) => {
    if (lineQueue.length) return res(lineQueue.shift());
    resolveLine = res;
    setTimeout(() => rej(new Error('readLine timeout')), timeout);
  });
}
let rpcSeq = 0;
function rpc(method, params) {
  const id = 't-' + (++rpcSeq);
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n');
  return (async () => {
    const line = await readLine(8000);
    return JSON.parse(line);
  })();
}

// mock 插件：连接后回 hello，收到 cmd 就按 action 回 fake state
async function mockPlugin(port) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = (e) => rej(new Error('ws connect fail')); });
  ws.send(JSON.stringify({ type: 'hello', agent: 'browser-agent-bridge', version: '0.15.76' }));
  const states = {
    ensureReady: { connected: true, anchor: { id: 1, url: 'about:blank' }, state: { state: 'authorized' } },
    start: { state: 'running', task: { task_id: 'task-1', state: 'running', step: 1, outcome: null } },
    status: { state: 'running', task: { task_id: 'task-1', state: 'running', step: 1, outcome: null } },
    resume: { state: 'running', task: { task_id: 'task-1', state: 'running', step: 1, outcome: null } },
  };
  let completed = false;
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === 'cmd') {
      let st = states[msg.action] || states.status;
      if ((msg.action === 'status' || msg.action === 'getState') && completed) st = { state: 'completed', task: { task_id: 'task-1', state: 'completed', step: 9, outcome: { answer: '任务完成：已找到页脚版权信息', verification_status: 'passed' }, sources: [{ title: 'example', url: 'https://example.com' }] } };
      ws.send(JSON.stringify({ type: 'result', id: msg.id, ok: true, data: { state: st } }));
      if (msg.action === 'start') { /* keep running until a flag flips */ }
    }
  };
  return {
    ws,
    complete() { completed = true; },
  };
}

const results = [];
function check(name, cond, extra) {
  results.push({ name, pass: !!cond, extra });
  console.log((cond ? 'PASS' : 'FAIL') + ' - ' + name + (extra !== undefined ? ' :: ' + JSON.stringify(extra) : ''));
}

async function main() {
  // 1) MCP initialize
  const init = await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'test', version: '1' } });
  check('initialize', init.id === 't-1' && init.result.serverInfo.name === 'browser-agent', init.result && init.result.serverInfo);

  // 2) tools/list
  const tl = await rpc('tools/list', {});
  const names = (tl.result.tools || []).map((t) => t.name);
  check('tools/list 10 tools', names.length === 10 && names.includes('start_browser_flow') && names.includes('wait_browser_flow') && names.includes('browser_bridge_status'), names);

  // 3) 未连插件时 browser_status 应报错
  const st0 = await rpc('tools/call', { name: 'browser_status', arguments: {} });
  check('未连插件 browser_status isError', st0.result.isError === true, st0.result && st0.result.structuredContent);

  // 4) 连接 mock 插件
  const mock = await mockPlugin(WS_PORT);

  // 5) browser_status 应返回 pending(running)
  const st1 = await rpc('tools/call', { name: 'browser_status', arguments: {} });
  check('连插件后 browser_status pending', st1.result.structuredContent.kind === 'pending' && st1.result.structuredContent.task_id === 'task-1', st1.result.structuredContent);

  // 6) start_browser_flow
  const start = await rpc('tools/call', { name: 'start_browser_flow', arguments: { raw_user_message: '打开 example.com 找到页脚版权信息' } });
  check('start_browser_flow pending+task_id', start.result.structuredContent.kind === 'pending' && start.result.structuredContent.task_id === 'task-1', start.result.structuredContent);

  // 7) wait_browser_flow 完成
  setTimeout(() => mock.complete(), 500);
  const wait = await rpc('tools/call', { name: 'wait_browser_flow', arguments: { wait_seconds: 5 } });
  check('wait_browser_flow complete_text', wait.result.structuredContent.kind === 'complete_text' && wait.result.structuredContent.answer.includes('页脚版权'), wait.result.structuredContent);

  mock.ws.close();
  child.kill();
  const failed = results.filter((r) => !r.pass);
  console.log('\n==== ' + (results.length - failed.length) + '/' + results.length + ' passed ====');
  process.exit(failed.length ? 1 : 0);
}

main().catch((e) => { console.error('TEST ERROR', e); child.kill(); process.exit(2); });
