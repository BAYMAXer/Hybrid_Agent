// mcp-probe.mjs — 以 stdio MCP 客户端身份直连 browser-agent-mcp.mjs，复现 GTS 的 tool error
import { spawn } from 'node:child_process';
const NODE = 'D:/node-v21.7.1-win-x64/node.EXE';
const SCRIPT = 'D:/MCP_SERVER_SF/browser-agent-mcp/browser-agent-mcp.mjs';
const child = spawn(NODE, [SCRIPT], {
  env: { ...process.env, BAGENT_WS_PORT: '17902', BROWSER_AGENT_EXT_DIR: 'D:/MCP_SERVER_SF/browser-agent-0.15.76-flat' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
let buf = '';
const pending = new Map();
child.stdout.on('data', d => {
  buf += d;
  let i;
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i); buf = buf.slice(i + 1);
    if (!line.trim()) continue;
    try { const msg = JSON.parse(line); if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); } } catch {}
  }
});
child.stderr.on('data', d => process.stderr.write('[mcp-err] ' + d));
const send = (id, method, params) => new Promise(res => {
  pending.set(id, res);
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n');
});
// 1) initialize
const init = await send(1, 'initialize', { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'probe', version: '0.0.1' } });
console.log('initialize:', init.result ? 'OK server=' + init.result.serverInfo?.name : JSON.stringify(init.error));
child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n');
// 2) tools/list
const tools = await send(2, 'tools/list', {});
console.log('tools:', tools.result?.tools?.map(t => t.name).join(', '));
// 3) browser_status
const st = await send(3, 'tools/call', { name: 'browser_status', arguments: {} });
console.log('browser_status →', JSON.stringify(st.result ?? st.error).slice(0, 400));
child.kill();
process.exit(0);
