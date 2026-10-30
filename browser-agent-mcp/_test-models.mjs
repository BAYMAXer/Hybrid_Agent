// 用真实网络验证「测试连接」路径：只给 endpoint/model/key（模拟侧栏），确认自动带上网关头。
import { readFileSync } from 'node:fs';

const src = readFileSync('D:/MCP_SERVER_SF/browser-agent-0.15.76-flat/model-client.js', 'utf8');
const serviceSrc = readFileSync('D:/MCP_SERVER_SF/browser-agent-0.15.76-flat/model-service.js', 'utf8');
const g = {};
const load = (code) => new Function('globalThis', 'URL', 'AbortController', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'TextDecoder', 'JSON', 'fetch', code)(
  g, URL, AbortController, setTimeout, clearTimeout, setInterval, clearInterval, TextDecoder, JSON, globalThis.fetch);
load(serviceSrc);
globalThis.BrowserAgentModels = g.BrowserAgentModels;
load(src);

const { Client } = g.BrowserAgentModelClient;
const client = new Client({ profileStorage: { get: async () => ({}), set: async () => {} }, fetcher: globalThis.fetch.bind(globalThis) });

const cases = [
  ['decision', { endpoint: 'https://apigw-dgg-b0.huawei.com/api/GUIagent/Qwen27Bnew', model: 'Qwen3.6-27B', api_key: '', protocol: 'openai' }],
  ['grounding', { endpoint: 'https://apigw-dgg-b0.huawei.com/api/GUIagent/Venusnew', model: 'UI-Venus-2-9B', api_key: '', protocol: 'openai' }],
  ['verification', { endpoint: 'https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevd3flash', model: 'd3-flash', api_key: '', protocol: 'systemone', selection_policy: 'maximum_probability' }],
];

for (const [role, profile] of cases) {
  const started = Date.now();
  try {
    const result = await client.testProfile(role, profile);
    console.log(`${role}: OK ${Date.now() - started}ms`, JSON.stringify(result));
  } catch (error) {
    console.log(`${role}: FAIL ${Date.now() - started}ms`, error?.safeCode || error?.message || error);
  }
}
