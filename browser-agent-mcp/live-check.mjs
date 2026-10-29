// live-check.mjs — 保持 MCP 服务存活 20s，观察真实 Chrome 插件是否重连到本服务(17902)
import { spawn } from 'node:child_process';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const DURATION = Number(process.env.LIVE_SECONDS || 20) * 1000;

const child = spawn(NODE, [SERVER], {
  env: { ...process.env, BAGENT_WS_PORT: process.env.BAGENT_WS_PORT || '17902' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
child.stderr.on('data', (d) => process.stdout.write('[srv] ' + d.toString()));
child.stdout.on('data', (d) => process.stdout.write('[srv-stdout] ' + d.toString()));
child.on('exit', (c) => { console.log('[live-check] server exit', c); process.exit(0); });

// 不 end stdin，保持子进程存活
const tick = setInterval(() => { try { child.stdin.write(''); } catch (_) {} }, 1000);
setTimeout(() => { clearInterval(tick); try { child.stdin.end(); } catch (_) {}; try { child.kill(); } catch (_) {}; setTimeout(() => process.exit(0), 500); }, DURATION);
console.log('[live-check] 观察 ' + (DURATION / 1000) + 's，等待真实插件重连…');
