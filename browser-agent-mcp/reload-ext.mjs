// reload-ext.mjs — 一次性引导：起临时 MCP 服务(17902) → 等扩展接入 → 下发 reloadExtension
// 目的：让扩展加载 command-bridge.js 的新端口(17903)，之后由 run-direct.mjs 直连跑批
import { spawn } from 'node:child_process';
const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', () => {});
let buf = '', waiter = null; const q = [];
child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
const readLine = (t = 60000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'r-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => { const r = await rpc('tools/call', { name, arguments: args || {} }); return r.result ?? r; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'reload-ext', version: '1' } });
let h = null;
for (let i = 0; i < 90 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
if (!h || !h.plugin_connected) { console.error('扩展未接入 17902，无法下发重载（请确认 Chrome 与扩展已启用）'); child.kill(); process.exit(2); }
const r = await call('browser_reload_extension', {});
console.log('reloadExtension 已下发:', JSON.stringify(r.structuredContent || r).slice(0, 200));
child.kill();
process.exit(0);
