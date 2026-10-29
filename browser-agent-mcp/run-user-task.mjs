// run-user-task.mjs — 执行用户指定的真实任务：w3.huawei.com 会议预定
import { spawn } from 'node:child_process';
const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
// 服务日志直接透传（能看到插件状态事件，便于观察进度）
child.stderr.on('data', (d) => { const s = d.toString(); if (/状态事件|插件日志|error|失败/i.test(s)) process.stderr.write('[srv] ' + s); });
child.on('exit', () => process.exit(1));
let buf = ''; const q = []; let waiter = null;
child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
const readLine = (t = 300000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'u-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => (await rpc('tools/call', { name, arguments: args || {} })).result;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'user-task', version: '1' } });
let h = null;
for (let i = 0; i < 60 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
if (!h || !h.plugin_connected) { console.log('插件未连入'); child.kill(); process.exit(2); }

// 重载扩展，载入全部修复（静态文本证据/下载路径/核验阈值）
await call('browser_reload_extension', {});
console.log('[1] 扩展重载指令已下发，等待重连...');
await sleep(8000);
for (let i = 0; i < 30 && !((h = await health()) && h.plugin_connected); i++) await sleep(1000);
console.log('[2] 插件重连: ' + (h && h.plugin_connected));

// 用户指定的任务（原样）
const INSTRUCTION = '在https://w3.huawei.com/next/indexa.html中进入会议预定，在创建视频会议中预定一个主题为GUI Agent的会议，时间为明天下午两点到三点';
console.log('[3] 任务: ' + INSTRUCTION);
const st = await call('start_browser_flow', { raw_user_message: INSTRUCTION, scope: 'new_tab', source_urls: ['https://w3.huawei.com/next/indexa.html'] });
let last = st.structuredContent || {};
console.log('[4] START kind=' + last.kind + (last.task_id ? ' task=' + last.task_id : ''));

for (let w = 0; w < 10; w++) {
  const r = await call('wait_browser_flow', { task_id: last.task_id, wait_seconds: 120 });
  last = r.structuredContent || last;
  console.log('WAIT#' + (w + 1) + ' kind=' + last.kind + ' state=' + last.state + (last.step !== undefined ? ' step=' + last.step : ''));
  if (last.answer) console.log('  answer: ' + String(last.answer).slice(0, 400));
  if (last.prompt && last.kind !== 'complete_text') console.log('  prompt: ' + String(last.prompt).slice(0, 250));
  if (last.finish_result) console.log('  finish: ' + JSON.stringify(last.finish_result).slice(0, 280));
  if (last.downloaded_files) console.log('  downloaded_files: ' + JSON.stringify(last.downloaded_files));
  if (last.kind !== 'pending') break;
}
console.log(last.kind === 'complete_text' ? '✅ 任务完成' : '❌ 未完成: kind=' + last.kind);
child.kill();
process.exit(last.kind === 'complete_text' ? 0 : 1);
