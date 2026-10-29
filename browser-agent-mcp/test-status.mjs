// test-status.mjs — 真实插件联调：验证 browser_status 走 getState 不再报 "Unknown command"
import { createRequire } from 'node:module';
import { setTimeout as sleep } from 'node:timers/promises';

const NODE = 'D:/node-v21.7.1-win-x64/node.exe';
const SERVER = 'D:/MCP_SERVER_SF/browser-agent-mcp/browser-agent-mcp.mjs';
const CACHE = 'file:///C:/Users/r30040076/AppData/Local/npm-cache/_npx/1e7f6d9597241db0/node_modules/';
const require = createRequire(CACHE);
const { Client } = require('@modelcontextprotocol/client');
const { StdioClientTransport } = require('@modelcontextprotocol/client/stdio');

const transport = new StdioClientTransport({
  command: NODE, args: [SERVER],
  env: { ...process.env, BAGENT_WS_PORT: '17902' },
  stderr: 'inherit',
});
const client = new Client({ name: 'status-test', version: '1.0.0' });

try {
  await client.connect(transport);
  console.log('== connected ==');
  let final = null;
  for (let i = 0; i < 20; i++) {
    const st = await client.callTool({ name: 'browser_status', arguments: {} });
    const sc = st.structuredContent || {};
    const text = (st.content || []).map((c) => c.text).join(' ');
    console.log(`[${i}] isError=${st.isError} state=${sc.state} kind=${sc.kind} text=${text}`);
    if (!/Unknown command/.test(text) && !/插件未连接/.test(text)) { final = sc; break; }
    await sleep(1000);
  }
  if (final) {
    console.log('PASS - browser_status 返回正常状态:', JSON.stringify(final));
  } else {
    console.log('FAIL - 仍未拿到状态（可能插件未连上）');
    process.exitCode = 1;
  }
} catch (e) {
  console.log('EXCEPTION:', e && e.message);
  process.exitCode = 1;
} finally {
  try { await client.close(); } catch (_) {}
}
console.log('done');
