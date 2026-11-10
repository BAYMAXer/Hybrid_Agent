// test-sdk.mjs — 用 DSH 实际使用的 @modelcontextprotocol/client@2.0.0 连接本服务，验证兼容性
import { createRequire } from 'node:module';

const NODE = 'D:/node-v21.7.1-win-x64/node.exe';
const SERVER = 'D:/MCP_SERVER_SF/browser-agent-mcp/browser-agent-mcp.mjs';
const CACHE_ROOT = 'file:///C:/Users/r30040076/AppData/Local/npm-cache/_npx/1e7f6d9597241db0/node_modules/';

const require = createRequire(CACHE_ROOT);
const { Client } = require('@modelcontextprotocol/client');
const { StdioClientTransport } = require('@modelcontextprotocol/client/stdio');

const transport = new StdioClientTransport({
  command: NODE,
  args: [SERVER],
  env: { ...process.env, BAGENT_WS_PORT: '17905', AUTO_LAUNCH_CHROME: '0' },
  stderr: 'inherit',
});

const client = new Client({ name: 'dsd-shim-test', version: '1.0.0' });

function check(name, cond, extra) {
  console.log((cond ? 'PASS' : 'FAIL') + ' - ' + name + (extra !== undefined ? ' :: ' + JSON.stringify(extra) : ''));
  if (!cond) process.exitCode = 1;
}

try {
  await client.connect(transport);
  check('connect + initialize (protocol negotiated)', true);

  const tools = await client.listTools();
  const names = tools.tools.map((t) => t.name);
  check('listTools 9 tools', names.length === 9, names);

  const st = await client.callTool({ name: 'browser_status', arguments: {} });
  check('callTool browser_status (未连插件 → isError)', st.isError === true, (st.content || []).map((c) => c.text).join(' '));

  // 校验 inputSchema 能正常序列化回传（DSH 会用它生成工具参数）
  const startTool = tools.tools.find((t) => t.name === 'start_browser_flow');
  check('start_browser_flow inputSchema 存在', !!startTool && !!startTool.inputSchema && startTool.inputSchema.type === 'object', startTool && startTool.inputSchema);
} catch (e) {
  check('exception: ' + (e && e.message), false, String(e));
} finally {
  try { await client.close(); } catch (_) {}
}
console.log('done');
