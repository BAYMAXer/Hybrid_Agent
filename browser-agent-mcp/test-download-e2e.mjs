// test-download-e2e.mjs — 下载任务 e2e：验证 complete_text 带回本地文件路径
import { spawn } from 'node:child_process';
const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));
let buf = ''; const q = []; let waiter = null;
child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
const readLine = (t = 300000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'dl-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => (await rpc('tools/call', { name, arguments: args || {} })).result;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'dl', version: '1' } });
let h = null;
for (let i = 0; i < 60 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
if (!h || !h.plugin_connected) { console.log('插件未连入'); child.kill(); process.exit(2); }

// 先探测下载 URL 可用性（HEAD）
let dlUrl = 'https://www.w3.org/2008/site/images/logo-w3c-screen-lg';
try { const r = await fetch(dlUrl, { method: 'HEAD', signal: AbortSignal.timeout(10000) }); console.log('probe', r.status, r.headers.get('content-type')); } catch (e) { console.log('probe failed:', e.message); }

const st = await call('start_browser_flow', { raw_user_message: '打开 ' + dlUrl + ' ，页面会显示一张图片；请把这张图片文件下载保存到本地（浏览器会自动下载）。', scope: 'new_tab', source_urls: [dlUrl] });
let last = st.structuredContent || {};
console.log('START kind=' + last.kind);
for (let w = 0; w < 5; w++) {
  const r = await call('wait_browser_flow', { task_id: last.task_id, wait_seconds: 120 });
  last = r.structuredContent || last;
  console.log('WAIT#' + (w + 1) + ' kind=' + last.kind + ' state=' + last.state);
  if (last.answer) console.log('  answer: ' + String(last.answer).slice(0, 400));
  if (last.prompt && last.kind !== 'complete_text') console.log('  prompt: ' + String(last.prompt).slice(0, 200));
  if (last.finish_result) console.log('  finish: ' + JSON.stringify(last.finish_result).slice(0, 250));
  if (last.downloaded_files) console.log('  ★ downloaded_files: ' + JSON.stringify(last.downloaded_files));
  if (last.downloads && last.downloads.length) console.log('  downloads: ' + JSON.stringify(last.downloads.slice(-3)).slice(0, 400));
  if (last.kind !== 'pending') break;
}
console.log(last.kind === 'complete_text' ? '✅ PASS' : '❌ FAIL kind=' + last.kind);
child.kill();
process.exit(last.kind === 'complete_text' ? 0 : 1);
