// peek.mjs — 起服务并查询当前状态（含插件记录的下载列表），用于核实下载结果
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = Number(process.env.PEEK_PORT || 17902);

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: String(PORT) },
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
const readLine = (t = 60000) => new Promise((res, rej) => {
  if (q.length) return res(q.shift());
  waiter = res;
  setTimeout(() => rej(new Error('readLine timeout')), t);
});
let seq = 0;
async function rpc(method, params) {
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'p-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'peek', version: '1' } });
for (let i = 0; i < 30; i++) {
  try {
    const r = await fetch(`http://127.0.0.1:${PORT}/health`, { signal: AbortSignal.timeout(1500) });
    const h = await r.json();
    if (h.plugin_connected) break;
  } catch (_) {}
  await sleep(1000);
}
const r = await rpc('tools/call', { name: 'browser_status', arguments: {} });
console.log(JSON.stringify(r.result && (r.result.structuredContent || r.result), null, 2));
child.kill();
process.exit(0);
