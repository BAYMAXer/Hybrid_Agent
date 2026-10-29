// live-verify-dual.mjs — 真机验证：新代码接管端口，双端口监听，等真插件连入
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: '17902' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + d));
child.stdout.on('data', () => {});
child.on('exit', (c) => { console.log('[srv] exit', c); process.exit(0); });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function health() {
  try {
    const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) });
    return await r.json();
  } catch (_) { return null; }
}

// 最多等 90s：插件重连退避最长 30s + SW 保活 alarm 周期 30s
for (let i = 0; i < 90; i++) {
  await sleep(1000);
  if (i % 10 === 0) {
    const h = await health();
    console.log(`[${i}s] bound=${h?.ws_bound} ports=${JSON.stringify(h?.ws_ports)} plugin=${h?.plugin_connected} sessions=${h?.session_count}`);
  }
  if (i === 89 || (i > 20 && i % 5 === 0)) {
    const h = await health();
    if (h?.plugin_connected) {
      console.log(`\n✅ 插件已连入！ sessions=${JSON.stringify(h.sessions)}`);
      console.log(`ports=${JSON.stringify(h.ws_ports)} active_sid=${h.active_sid}`);
      child.kill();
      process.exit(0);
    }
  }
}
console.log('\n❌ 90s 内插件未连入');
child.kill();
process.exit(1);
