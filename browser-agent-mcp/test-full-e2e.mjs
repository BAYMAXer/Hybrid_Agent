// test-full-e2e.mjs — 完整真机验证：重载扩展（加载新 planner 代码）→ 等重连 → 跑真实任务到终态
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: '17902' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
let srvLog = '';
child.stderr.on('data', (d) => { const s = d.toString(); srvLog += s; process.stderr.write('[srv] ' + s); });
child.on('exit', (c) => { console.log('[srv] exit', c); process.exit(1); });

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
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'f-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}
const call = async (name, args) => {
  const r = await rpc('tools/call', { name, arguments: args || {} });
  return { isError: !!(r.result && r.result.isError), sc: r.result && r.result.structuredContent, text: r.result && r.result.content && r.result.content[0] && r.result.content[0].text };
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'full-e2e', version: '1' } });

// 1) 等插件接入（接管旧实例 + 插件自动重连）
let h = null;
for (let i = 0; i < 60 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
console.log('STEP1 plugin_connected=' + (h && h.plugin_connected));
if (!h || !h.plugin_connected) { console.log('FAIL: 插件未连入'); child.kill(); process.exit(2); }

// 2) 触发扩展重载（让新 planner 代码生效）
console.log('STEP2 发送 browser_reload_extension');
const rl = await call('browser_reload_extension', {});
console.log('STEP2 result: isError=' + rl.isError + ' text=' + rl.text);
await sleep(8000); // 等扩展重载 + 插件重连

// 2b) 确认插件已重连
h = await health();
console.log('STEP2b 插件重连: ' + (h && h.plugin_connected));
if (!h || !h.plugin_connected) {
  for (let i = 0; i < 30 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
  console.log('STEP2b 最终: plugin_connected=' + (h && h.plugin_connected));
  if (!h || !h.plugin_connected) { console.log('FAIL: 扩展重载后未重连'); child.kill(); process.exit(2); }
}

// 3) 真实任务
const INSTRUCTION = process.env.E2E_INSTRUCTION || '打开 https://example.com ，读取页面主标题（h1）文字并原样告诉我。不需要点击其它内容。';
const st = await call('start_browser_flow', { raw_user_message: INSTRUCTION, scope: 'new_tab', source_urls: ['https://example.com'] });
console.log('START :: kind=' + (st.sc && st.sc.kind) + ' task_id=' + (st.sc && st.sc.task_id) + ' state=' + (st.sc && st.sc.state));

let last = st.sc;
for (let i = 0; i < 3; i++) {
  const w = await call('wait_browser_flow', { task_id: last && last.task_id, wait_seconds: 120 });
  last = w.sc || last;
  console.log('WAIT#' + (i + 1) + ' :: kind=' + last.kind + ' state=' + last.state + (last.prompt ? ' prompt=' + JSON.stringify(String(last.prompt).slice(0, 120)) : '') + (last.answer ? ' answer=' + JSON.stringify(String(last.answer).slice(0, 200)) : ''));
  if (last.kind !== 'pending') break;
}

console.log('FINAL_KIND :: ' + last.kind);
console.log(last.kind === 'complete_text' ? '✅ 端到端成功' : '❌ 未完成（kind=' + last.kind + '）');
child.kill();
process.exit(last.kind === 'complete_text' ? 0 : 1);
