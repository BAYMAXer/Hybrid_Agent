import { readFileSync } from 'node:fs';
const bridge = readFileSync('D:/MCP_SERVER_SF/browser-agent-0.15.76-flat/command-bridge.js', 'utf8');
const i = bridge.indexOf('function pushEvent');
console.log('pushEvent >>>', bridge.slice(i, i + 600));
const bg = readFileSync('D:/MCP_SERVER_SF/browser-agent-0.15.76-flat/background.js', 'utf8');
const j = bg.indexOf("notify('action'");
console.log('action telemetry present:', j > 0);
if (j > 0) console.log(bg.slice(j - 60, j + 260));
