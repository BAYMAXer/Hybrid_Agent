// reload-and-run.mjs — 重载扩展载入新代码，然后立即执行一个任务
// 用法：node reload-and-run.mjs "<指令>" [起始URL] [scope]
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const INSTRUCTION = String(process.argv[2] || '');
const URL0 = process.argv[3] || '';
const SCOPE = process.argv[4] || 'current';
if (!INSTRUCTION) { console.error('用法: node reload-and-run.mjs "<指令>" [起始URL] [scope]'); process.exit(2); }

const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', (d) => { const s = d.toString(); if (/状态事件|插件日志|重投|续跑|取消|失败|error|重载/i.test(s)) process.stderr.write('[srv] ' + s); });
let buf = ''; const q = []; let waiter = null;
child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
const readLine = (t = 300000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('rpc timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'r-' + (++seq), method, params }) + '\n'); const raw = await readLine(); const m = JSON.parse(raw); if (m.error) throw new Error('rpc error: ' + JSON.stringify(m.error)); return m.result; };
const call = async (name, args) => rpc('tools/call', { name, arguments: args || {} });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'reload-run', version: '1' } });
let h = null;
for (let i = 0; i < 40 && !((h = await health()) && h.plugin_connected); i++) await sleep(1000);
if (!h || !h.plugin_connected) { console.log('RESULT kind=failed reason=插件未连入'); try { child.kill(); } catch (_) {} process.exit(2); }

console.log('[0] 下发扩展重载…');
await call('browser_reload_extension', {});
await sleep(9000); // SW 重建 + 重连
for (let i = 0; i < 30 && !((h = await health()) && h.plugin_connected); i++) await sleep(1000);
console.log('[0.1] 插件重连: ' + (h && h.plugin_connected));
if (!h || !h.plugin_connected) { try { child.kill(); } catch (_) {} process.exit(2); }

console.log('[1] 提交任务: ' + INSTRUCTION.slice(0, 120) + (URL0 ? ' | 起始: ' + URL0 : ' | scope=' + SCOPE));
const args = { raw_user_message: INSTRUCTION, scope: SCOPE };
if (URL0) args.source_urls = [URL0];
const st = await call('start_browser_flow', args);
let last = st.structuredContent || {};
console.log('[2] START kind=' + last.kind + ' state=' + (last.state || '') + (last.task_id ? ' task=' + last.task_id : ''));

const t0 = Date.now();
for (let w = 0; w < 30 && Date.now() - t0 < 22 * 60 * 1000; w++) {
  if (last.kind !== 'pending') break;
  const r = await call('wait_browser_flow', { task_id: last.task_id, wait_seconds: 120 });
  last = r.structuredContent || last;
  const el = Math.round((Date.now() - t0) / 1000);
  console.log(`WAIT#${w + 1}(${el}s) kind=${last.kind} state=${last.state || ''}` + (last.step !== undefined ? ' step=' + last.step : ''));
  if (last.answer) console.log('  answer: ' + String(last.answer).slice(0, 500));
  if (last.prompt && last.kind === 'needs_user_input') console.log('  prompt: ' + String(last.prompt).slice(0, 300));
  if (last.finish_result) console.log('  finish: ' + JSON.stringify(last.finish_result).slice(0, 260));
}

console.log('==== FINAL kind=' + last.kind + ' state=' + (last.state || '') + ' ====');
console.log(JSON.stringify(last).slice(0, 3000));
try { child.kill(); } catch (_) {}
process.exit(last.kind === 'complete_text' ? 0 : 1);
