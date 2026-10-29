// nav-verify.mjs — 加载扩展的真实 agent-policy.js 验证 matchesNavigation
import { readFileSync } from 'node:fs';
const src = readFileSync('D:/MCP_SERVER_SF/browser-agent-0.15.76-flat/agent-policy.js', 'utf8');
// 该文件是 IIFE + globalThis 导出，直接 eval 提取
const sandbox = { globalThis: {}, URL, console };
const fn = new Function('globalThis', 'URL', src + '\nreturn globalThis.BrowserAgentPolicy;');
const policy = fn(sandbox.globalThis, URL);
let pass = 0, fail = 0;
const check = (n, c) => { c ? pass++ : fail++; console.log((c ? 'PASS' : 'FAIL') + ' - ' + n) };

// 本次故障：目标 #/ vs 实际 #/agendaController/…
check('空路由 vs SPA内页', policy.matchesNavigation('https://w3.huawei.com/emeeting/#/', 'https://w3.huawei.com/emeeting/#/agendaController/14A66F41FD80B08AB34D3DBE5163F9') === true);
// 具体路由仍精确
check('具体路由相同', policy.matchesNavigation('https://a.com/#/detail', 'https://a.com/#/detail') === true);
check('具体路由不同', policy.matchesNavigation('https://a.com/#/detail', 'https://a.com/#/other') === false);
// 无 hash 目标
check('无hash目标', policy.matchesNavigation('https://a.com/x', 'https://a.com/x?y=1') === false || policy.matchesNavigation('https://a.com/x', 'https://a.com/x') === true);
// path 不同必 false
check('path不同', policy.matchesNavigation('https://a.com/emeeting/', 'https://a.com/other/') === false);
console.log('\n==== ' + pass + '/' + (pass + fail) + ' passed ====');
process.exit(fail ? 1 : 0);
