// resume-wait.mjs — 对当前暂停/等待中的任务执行「继续」，并等到终态
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = Number(process.env.PORT || 17902);
const MAX_WAIT_S = Number(process.env.MAX_WAIT || 300);
const ROUNDS = Number(process.env.RESUME_ROUNDS || 2);

const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: String(PORT) }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', (d) => {
  for (const line of String(d).split('\n')) {
    if (/状态事件|插件日志：|残留/.test(line)) console.log('   ' + line.replace('[browser-agent-mcp] ', '').trim());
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
const readLine = (t = 300000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('readLine timeout')), t); });
let seq = 0;
async function rpc(method, params) {
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'rw-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}
const call = async (name, args) => (await rpc('tools/call', { name, arguments: args || {} })).result;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => new Date().toISOString().slice(11, 19);

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'rw', version: '1' } });
for (let i = 0; i < 40; i++) {
  try { const h = await (await fetch(`http://127.0.0.1:${PORT}/health`, { signal: AbortSignal.timeout(1500) })).json(); if (h.plugin_connected) break; } catch (_) {}
  await sleep(1000);
}

let last = null;
for (let round = 1; round <= ROUNDS; round++) {
  const r = await call('continue_browser_flow', {});
  last = r && r.structuredContent;
  console.log(`[${now()}] RESUME#${round}: kind=${last && last.kind} state=${last && last.state}`);
  if (!last || last.kind === 'complete_text' || last.kind === 'failed') break;

  const deadline = Date.now() + MAX_WAIT_S * 1000;
  while (Date.now() < deadline) {
    const w = (await call('wait_browser_flow', { wait_seconds: 120 })) || {};
    last = w.structuredContent || last;
    console.log(`[${now()}] WAIT: kind=${last.kind} state=${last.state} step=${last.step}`);
    if (last.kind !== 'pending') break;
  }
  if (!last || (last.kind !== 'needs_user_input' && last.kind !== 'pending')) break;
}

console.log('RESULT :: ' + JSON.stringify(last));
child.kill();
process.exit(last && last.kind === 'complete_text' ? 0 : 1);
