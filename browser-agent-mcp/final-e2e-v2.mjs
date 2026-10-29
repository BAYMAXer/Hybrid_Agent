// final-e2e-v2.mjs — 重载扩展后：读文本任务（无 h1 依赖）+ 完成 answer 检查
import { spawn } from 'node:child_process';
const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));
let buf = ''; const q = []; let waiter = null;
child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
const readLine = (t = 300000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'v2-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => (await rpc('tools/call', { name, arguments: args || {} })).result;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'v2', version: '1' } });
let h = null;
for (let i = 0; i < 60 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
if (!h || !h.plugin_connected) { console.log('插件未连入'); child.kill(); process.exit(2); }

const rl = await call('browser_reload_extension', {});
console.log('reload sent');
await sleep(8000);
for (let i = 0; i < 30 && !((h = await health()) && h.plugin_connected); i++) await sleep(1000);
console.log('reconnected: ' + (h && h.plugin_connected));

// 任务：读页面文字内容并总结（静态文本证据应让核验通过）
const st = await call('start_browser_flow', { raw_user_message: '打开 https://example.com ，用两三句话告诉我这个页面的用途（根据页面正文内容总结）。', scope: 'new_tab', source_urls: ['https://example.com'] });
let last = st.structuredContent || {};
console.log('START kind=' + last.kind);
for (let w = 0; w < 3; w++) {
  const r = await call('wait_browser_flow', { task_id: last.task_id, wait_seconds: 150 });
  last = r.structuredContent || last;
  console.log('WAIT#' + (w + 1) + ' kind=' + last.kind + ' state=' + last.state);
  if (last.answer) console.log('  answer: ' + String(last.answer).slice(0, 300));
  if (last.prompt && last.kind !== 'complete_text') console.log('  prompt: ' + String(last.prompt).slice(0, 200));
  if (last.finish_result) console.log('  finish: ' + JSON.stringify(last.finish_result).slice(0, 260));
  if (last.downloaded_files) console.log('  downloaded_files: ' + JSON.stringify(last.downloaded_files));
  if (last.kind !== 'pending') break;
}
console.log(last.kind === 'complete_text' ? '✅ PASS' : '❌ FAIL kind=' + last.kind);
child.kill();
process.exit(last.kind === 'complete_text' ? 0 : 1);
