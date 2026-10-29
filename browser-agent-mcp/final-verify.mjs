// final-verify.mjs — 完整链路稳定性验证：重载扩展 → 3 个任务连续跑 → 统计成功率
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));
child.on('exit', () => process.exit(1));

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
const rpc = async (method, params) => { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'v-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => (await rpc('tools/call', { name, arguments: args || {} })).result;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'verify', version: '1' } });
let h = null;
for (let i = 0; i < 60 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); }
if (!h || !h.plugin_connected) { console.log('插件未连入'); child.kill(); process.exit(2); }

// 重载扩展加载新代码（judge 阈值 + finish 诊断）
const rl = await call('browser_reload_extension', {});
console.log('reload: ' + rl.content[0].text);
await sleep(8000);
h = await health();
if (!h.plugin_connected) { for (let i = 0; i < 30 && !(h && h.plugin_connected); i++) { h = await health(); await sleep(1000); } }
console.log('plugin reconnected: ' + (h && h.plugin_connected));

const TASKS = [
  { msg: '打开 https://example.com ，读取页面主标题（h1）文字并原样告诉我。不需要点击其它内容。', url: 'https://example.com' },
  { msg: '打开 https://www.iana.org/help/example-domains ，告诉我这个页面是做什么用的，两三句话总结。', url: 'https://www.iana.org/help/example-domains' },
  { msg: '打开 https://example.com ，告诉我页面里 "More information" 链接指向哪个网址。', url: 'https://example.com' },
];

let pass = 0;
for (let i = 0; i < TASKS.length; i++) {
  console.log('\n########## 任务 ' + (i + 1) + '/' + TASKS.length + ' ##########');
  const st = await call('start_browser_flow', { raw_user_message: TASKS[i].msg, scope: 'new_tab', source_urls: [TASKS[i].url] });
  let last = st.structuredContent || {};
  console.log('START kind=' + last.kind);
  for (let w = 0; w < 3; w++) {
    const r = await call('wait_browser_flow', { task_id: last.task_id, wait_seconds: 150 });
    last = r.structuredContent || last;
    console.log('WAIT#' + (w + 1) + ' kind=' + last.kind + ' state=' + last.state);
    if (last.answer) console.log('  answer: ' + String(last.answer).slice(0, 220));
    if (last.prompt && last.kind !== 'complete_text') console.log('  prompt: ' + String(last.prompt).slice(0, 220));
    if (last.finish_result) console.log('  finish: ' + JSON.stringify(last.finish_result).slice(0, 300));
    if (last.kind !== 'pending') break;
  }
  if (last.kind === 'complete_text') { pass++; console.log('✅ 成功'); } else console.log('❌ 未完成');
}
console.log('\n========== ' + pass + '/' + TASKS.length + ' 成功 ==========');
child.kill();
process.exit(pass === TASKS.length ? 0 : 1);
