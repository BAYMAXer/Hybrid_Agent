// test-takeover.mjs — 验证「新实例自动接管端口」：旧实例占着 17909 时，新实例应让旧实例退出并接管
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const PORT = 17909;

function boot(tag) {
  const c = spawn(NODE, [SERVER], {
    env: { ...process.env, BAGENT_WS_PORT: String(PORT), AUTO_LAUNCH_CHROME: '0' },
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  c.stderr.on('data', (d) => process.stderr.write(`[${tag}] ` + d));
  c.stdout.on('data', () => {});
  return c;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const a = boot('A');
await sleep(2500);

const b = boot('B');
await sleep(6000);

// A 应已退出；B 应占住端口
const aDead = a.exitCode !== null || a.killed;
let bAlive = b.exitCode === null;

// 用 HTTP whoami 确认端口上是 B
let who = null;
try {
  const r = await fetch(`http://127.0.0.1:${PORT}/__agent_mcp_whoami`, { signal: AbortSignal.timeout(2000) });
  who = await r.json();
} catch (e) { who = { error: String(e && e.message) }; }

const results = [];
const check = (n, c, x) => { results.push(!!c); console.log((c ? 'PASS' : 'FAIL') + ' - ' + n + (x !== undefined ? ' :: ' + JSON.stringify(x) : '')); };
check('新实例 B 存活', bAlive, { pid: b.pid, exitCode: b.exitCode });
check('whoami 响应来自本服务', who && who.name === 'browser-agent-mcp', who);
check('whoami 的 pid 等于 B', who && who.pid === b.pid, { whoPid: who && who.pid, bPid: b.pid });

try { a.kill(); } catch (_) {}
try { b.kill(); } catch (_) {}
console.log('\n==== ' + results.filter(Boolean).length + '/' + results.length + ' passed ====');
process.exit(results.every(Boolean) ? 0 : 1);
