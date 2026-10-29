// test-live-e2e.mjs — 真实端到端：新代码起在 17902，等真插件连上，跑一个真实小任务
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = Number(process.env.E2E_PORT || 17902);

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: String(PORT) },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));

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
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'e-' + (++seq), method, params }) + '\n');
  return JSON.parse(await readLine());
}
const call = async (name, args) => {
  const r = await rpc('tools/call', { name, arguments: args || {} });
  return { isError: !!(r.result && r.result.isError), sc: r.result && r.result.structuredContent, text: r.result && r.result.content && r.result.content[0] && r.result.content[0].text };
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'e2e', version: '1' } });

// 1) 等插件接入
let health = null;
for (let i = 0; i < 45; i++) {
  try {
    const r = await fetch(`http://127.0.0.1:${PORT}/health`, { signal: AbortSignal.timeout(1500) });
    health = await r.json();
    if (health.plugin_connected) break;
  } catch (_) {}
  await sleep(1000);
}
console.log('HEALTH :: ' + JSON.stringify(health));

if (process.env.E2E_ONLY_HEALTH === '1') {
  child.kill();
  process.exit(health && health.plugin_connected ? 0 : 2);
}

// 2) 诊断工具
const bs = await call('browser_bridge_status');
console.log('BRIDGE :: ' + JSON.stringify(bs.sc));

if (!health || !health.plugin_connected) {
  console.log('结论：插件未接入，跳过真实任务');
  child.kill();
  process.exit(2);
}

// 3) 真实小任务
const INSTRUCTION = process.env.E2E_INSTRUCTION ||
  '打开 https://example.com ，读取页面主标题（h1）文字并原样告诉我。不需要点击其它内容。';
const START_URL = process.env.E2E_URL || 'https://example.com';
const st = await call('start_browser_flow', {
  raw_user_message: INSTRUCTION,
  scope: 'new_tab',
  source_urls: [START_URL],
});
console.log('START :: kind=' + (st.sc && st.sc.kind) + ' task_id=' + (st.sc && st.sc.task_id));

// 4) 等待
let last = st.sc;
for (let i = 0; i < 3; i++) {
  const w = await call('wait_browser_flow', { task_id: st.sc && st.sc.task_id, wait_seconds: 120 });
  last = w.sc || last;
  console.log('WAIT#' + (i + 1) + ' :: ' + JSON.stringify(w.sc));
  if (last && last.kind !== 'pending') break;
}

console.log('FINAL_KIND :: ' + (last && last.kind));
console.log('FINAL :: ' + JSON.stringify(last));
child.kill();
process.exit(last && last.kind === 'complete_text' ? 0 : 1);
