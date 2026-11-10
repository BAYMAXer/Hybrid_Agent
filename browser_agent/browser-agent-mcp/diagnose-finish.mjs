// diagnose-finish.mjs — 起服务，等插件，跑任务，waiting_user 时打印完整诊断字段
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));
child.on('exit', (c) => process.exit(1));

let buf = ''; const q = []; let waiter = null;
child.stdout.on('data', (d) => {
  buf += d.toString();
  let i;
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1);
    if (!line.trim()) continue;
    if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line);
  }
});
const readLine = (t = 300000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('timeout')), t); });
let seq = 0;
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'd-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => (await rpc('tools/call', { name, arguments: args || {} })).result;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'diag', version: '1' } });
let h = null;
for (let i = 0; i < 60 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
if (!h || !h.plugin_connected) { console.log('插件未连入'); child.kill(); process.exit(2); }

const INSTRUCTION = process.env.E2E_INSTRUCTION || '打开 https://example.com ，读取页面主标题（h1）文字并原样告诉我。不需要点击其它内容。';
const st = await call('start_browser_flow', { raw_user_message: INSTRUCTION, scope: 'new_tab', source_urls: ['https://example.com'] });
console.log('START kind=' + (st.structuredContent || {}).kind);

let last = st.structuredContent;
for (let i = 0; i < 4; i++) {
  const w = await call('wait_browser_flow', { task_id: last && last.task_id, wait_seconds: 100 });
  last = w.structuredContent || last;
  console.log('\n===== WAIT#' + (i + 1) + ' kind=' + last.kind + ' state=' + last.state + ' =====');
  // 打印全部诊断字段
  for (const k of ['waiting_reason', 'finish_result', 'recent_reviews', 'last_model_calls', 'prompt', 'error']) {
    if (last[k] !== undefined) console.log(k + ': ' + JSON.stringify(last[k]).slice(0, 500));
  }
  if (last.kind !== 'pending') break;
}
child.kill();
