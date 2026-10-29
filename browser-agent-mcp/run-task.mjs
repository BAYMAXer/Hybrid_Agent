// run-task.mjs — 真机执行一个浏览器任务，打印全过程与最终结果
// 用法：TASK_INSTRUCTION="..." TASK_URL="https://..." node run-task.mjs
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = Number(process.env.TASK_PORT || 17902);
const INSTRUCTION = process.env.TASK_INSTRUCTION || '';
const START_URL = process.env.TASK_URL || '';
const MAX_WAIT_S = Number(process.env.TASK_MAX_WAIT || 420);

if (!INSTRUCTION) { console.error('缺少 TASK_INSTRUCTION'); process.exit(2); }

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: String(PORT) },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', (d) => {
  for (const line of String(d).split('\n')) {
    if (!line.trim()) continue;
    if (/状态事件|插件日志|插件已接入|已断开|无窗口|自动打开|观测模式|残留任务/.test(line)) {
      console.log('   ' + line.replace('[browser-agent-mcp] ', '').trim());
    }
  }
});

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
const readLine = (t = 300000) => new Promise((res, rej) => {
  if (q.length) return res(q.shift());
  waiter = res;
  setTimeout(() => rej(new Error('readLine timeout')), t);
});
let seq = 0;
async function rpc(method, params) {
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'r-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}
const call = async (name, args) => {
  const r = await rpc('tools/call', { name, arguments: args || {} });
  return r.result && r.result.structuredContent;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => new Date().toISOString().slice(11, 19);

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'runner', version: '1' } });

// 等插件
let health = null;
for (let i = 0; i < 60; i++) {
  try {
    const r = await fetch(`http://127.0.0.1:${PORT}/health`, { signal: AbortSignal.timeout(1500) });
    health = await r.json();
    if (health.plugin_connected) break;
  } catch (_) {}
  await sleep(1000);
}
console.log(`[${now()}] 插件会话: ` + (health && health.plugin_connected ? '已连接 (' + health.session_count + ')' : '未连接'));
if (!health || !health.plugin_connected) { child.kill(); process.exit(3); }

const st = await call('start_browser_flow', {
  raw_user_message: INSTRUCTION,
  scope: process.env.TASK_SCOPE === 'current' ? 'current' : 'new_tab',
  source_urls: START_URL ? [START_URL] : [],
});
console.log(`[${now()}] START: kind=${st && st.kind} task_id=${st && st.task_id}`);
if (!st || st.kind === 'failed') { console.log('RESULT :: ' + JSON.stringify(st)); child.kill(); process.exit(1); }

const started = Date.now();
let last = st;
while (Date.now() - started < MAX_WAIT_S * 1000) {
  const w = await call('wait_browser_flow', { task_id: last && last.task_id, wait_seconds: 120 });
  last = w || last;
  console.log(`[${now()}] WAIT: kind=${last && last.kind} state=${last && last.state} step=${last && last.step}`);
  if (last && last.kind !== 'pending') break;
}

console.log('RESULT :: ' + JSON.stringify(last));
child.kill();
process.exit(last && last.kind === 'complete_text' ? 0 : 1);
