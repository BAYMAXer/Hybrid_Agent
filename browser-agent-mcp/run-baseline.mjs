// run-baseline.mjs — 5 个用户指定任务的基线评测跑批
// 用法: node run-baseline.mjs [taskNo...]   （缺省全部 5 个；任务串行，上一个结束才跑下一个）
// 每个任务: start → 轮询 wait(60s) 直到终态/等待用户 → 收集指标 → 写 baseline-results.jsonl
import { spawn } from 'node:child_process';
import { appendFileSync, mkdirSync } from 'node:fs';

const NODE = process.execPath;
const SERVER = new URL('./browser-agent-mcp.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const OUT = new URL('./baseline-results.jsonl', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
mkdirSync(new URL('./baseline-screens', import.meta.url), { recursive: true });

const TODAY = (() => { const d = new Date(Date.now() + 8 * 3600e3); return d.toISOString().slice(0, 10); })();
const TOMORROW = (() => { const d = new Date(Date.now() + 8 * 3600e3 + 24 * 3600e3); return d.toISOString().slice(0, 10); })();

// 用户指定的 5 个任务（日期用运行时推算的明天，避免指令里写死日期过期）
const TASKS = [
  {
    no: 1, name: '方案中心下载文档',
    instruction: '打开 https://itsc-soft-lb.sd.huawei.com/itsc/portal/#/portal-page ，进入方案中心，搜索并下载「Z项目IP韧性网络评估与目标网规划」。',
    url: 'https://itsc-soft-lb.sd.huawei.com/itsc/portal/#/portal-page', scope: 'new_tab', budget_min: 20, types: ['SPA', '文件列表'],
  },
  {
    no: 2, name: '谷歌搜索下载论文',
    instruction: '打开 https://www.google.com/ ，搜索论文 Attention Is All You Need，从搜索结果进入可下载的版本（如 PDF 链接侧的 [PDF] 入口），把论文 PDF 下载下来。',
    url: 'https://www.google.com/', scope: 'new_tab', budget_min: 15, types: ['搜索', '文件列表', '下载回执'],
  },
  {
    no: 3, name: 'W3会议预定',
    instruction: `在 W3（https://w3.huawei.com/next/indexa.html）中进入会议预订，在创建视频会议中预订一个主题为 GUI Agent 的会议，时间为明天（${TOMORROW}）下午两点到三点（14:00-15:00）。`,
    url: 'https://w3.huawei.com/next/indexa.html', scope: 'new_tab', budget_min: 20, types: ['表单', '日期选择器'],
  },
  {
    no: 4, name: '会议AI听导出',
    instruction: '打开 https://w3.huawei.com/emeeting/#/ ，找到会议 AI 听（会议AI听/AI听记入口），点击 XXXX，点击导出，选择语音转文字，然后确认导出。（注：「XXXX」按页面实际呈现的会议/记录条目理解，选取一条已有的 AI 听记录执行导出流程。）',
    url: 'https://w3.huawei.com/emeeting/#/', scope: 'new_tab', budget_min: 20, types: ['SPA', '弹窗', '导出'],
  },
  {
    no: 5, name: 'iLearning课程',
    instruction: '打开课程页 https://ilearning.huawei.com/course/100000/application-learn/COU20250731000005?classCode=Self-paced&typeId=mooc&sxz-lang=zh_CN ，完成课程报名（如有报名按钮），并完成课程学习进度（课程学习类任务可使用 skill:ilearning 技能整段完成）。',
    url: 'https://ilearning.huawei.com/course/100000/application-learn/COU20250731000005?classCode=Self-paced&typeId=mooc&sxz-lang=zh_CN', scope: 'new_tab', budget_min: 30, types: ['技能', '课程学习'],
  },
];

// ---- MCP stdio 客户端（带韧性：服务被其他实例接管/退出时自动重启并继续轮询）----
let child = null, intentionalExit = false, inited = false;
let buf = ''; const q = []; let waiter = null;
function startServer() {
  buf = ''; waiter = null;
  child = spawn(NODE, [SERVER], { env: { ...process.env, BAGENT_WS_PORT: '17902' }, stdio: ['pipe', 'pipe', 'pipe'] });
  child.stdout.on('data', (d) => { buf += d.toString(); let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1); if (!line.trim()) continue; if (waiter) { const w = waiter; waiter = null; w(line); } else q.push(line); } });
  child.stderr.on('data', (d) => { const s = d.toString(); if (/error|失败|EADDR|接管/i.test(s)) process.stderr.write('[srv] ' + s); });
  child.on('exit', () => {
    if (intentionalExit) return;
    process.stderr.write('[client] 服务进程退出（可能被其他 MCP 客户端接管端口），3s 后重启并重连\n');
    child = null; inited = false;
    setTimeout(() => { try { startServer(); } catch (e) { process.stderr.write('[client] 重启失败: ' + e.message + '\n'); } }, 3000);
  });
}
const readLine = (t = 320000) => new Promise((res, rej) => { if (q.length) return res(q.shift()); waiter = res; setTimeout(() => rej(new Error('rpc timeout')), t); });
let seq = 0;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function ensureServer() {
  for (let i = 0; i < 40; i++) {
    if (child && inited) return;
    if (!child) startServer();
    if (!inited) {
      try { child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'b-init', method: 'initialize', params: { protocolVersion: '2024-11-05', capabilities: {}, clientInfo: { name: 'baseline', version: '1' } } }) + '\n'); await readLine(15000); inited = true; }
      catch (_) { inited = false; }
    }
    if (child && inited) return;
    await sleep(1000);
  }
  throw new Error('MCP 服务无法启动/重连');
}
const rpc = async (method, params) => { await ensureServer(); child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 'b-' + (++seq), method, params }) + '\n'); return JSON.parse(await readLine()); };
const call = async (name, args) => { const r = await rpc('tools/call', { name, arguments: args || {} }); return r.result ?? r; };
// 可重试调用：服务重启期间任务仍在扩展侧执行，重连后继续轮询即可
const callRetry = async (name, args, retries = 6) => {
  for (let i = 0; ; i++) {
    try { return await call(name, args); }
    catch (e) {
      if (i >= retries) throw e;
      process.stderr.write(`[client] ${name} 失败（${String(e.message).slice(0, 80)}），等待服务恢复后重试 ${i + 1}/${retries}\n`);
      inited = false; await sleep(5000);
    }
  }
};
const health = async () => { try { const r = await fetch('http://127.0.0.1:17902/health', { signal: AbortSignal.timeout(2000) }); return await r.json(); } catch (_) { return null; } };

async function waitPlugin() {
  for (let i = 0; i < 60; i++) { const h = await health(); if (h && h.plugin_connected) return true; await sleep(1000); }
  return false;
}

async function runTask(t) {
  const started = Date.now();
  const rec = { no: t.no, name: t.name, types: t.types, started_at: new Date().toISOString(), instruction: t.instruction };
  let s = null;
  try {
    const st = await callRetry('start_browser_flow', { raw_user_message: t.instruction, scope: t.scope, source_urls: [t.url], observation_mode: 'auto' });
    s = st.structuredContent || st;
    rec.task_id = s.task_id || null;
    console.log(`[T${t.no}] start kind=${s.kind} task=${s.task_id || '-'}`);
    s = await pollUntilDone(t, s, started);
    const elapsedMin = (Date.now() - started) / 60000;
    const cur = s || last || {};
    Object.assign(rec, {
      elapsed_min: +elapsedMin.toFixed(2), poll_rounds: rec.poll_rounds || 0, final_state: cur.state, kind: cur.kind,
      step: cur.step, model_call_count: cur.model_call_count, model_calls_summary: cur.model_calls_summary,
      waiting_reason: cur.waiting_reason || cur.prompt || null,
      recent_reviews: cur.recent_reviews || null, last_model_calls: cur.last_model_calls || null,
      finish_result: cur.finish_result || null,
      answer: cur.answer ? String(cur.answer).slice(0, 800) : null,
      verification_status: cur.verification_status || null,
      downloads: cur.downloads || null, downloaded_files: cur.downloaded_files || null,
      recent_reviews_full: cur.recent_reviews || null,
    });
    const k = cur.kind;
    rec.outcome = k === 'complete_text' ? 'PASS' : k === 'needs_user_input' ? 'WAIT_USER' : k === 'failed' ? 'FAIL' : 'TIMEOUT';
    rec.finished_at = new Date().toISOString();
  } catch (e) {
    rec.outcome = 'ERROR'; rec.error = String(e && e.message || e).slice(0, 500);
    rec.elapsed_min = +((Date.now() - started) / 60000).toFixed(2);
  }
  // 失败/等待归因补充：拉一次最终状态
  try { const fin = await callRetry('browser_status', {}); const f = fin.structuredContent || fin; rec.final_snapshot = { state: f.state, waiting_reason: f.waiting_reason || null, model_call_count: f.model_call_count, model_calls_summary: f.model_calls_summary, recent_reviews: f.recent_reviews || null }; } catch (_) {}
  appendFileSync(OUT, JSON.stringify(rec) + '\n');
  console.log(`[T${t.no}] ==> ${rec.outcome}  ${rec.elapsed_min}min  calls=${rec.model_call_count ?? '-'}  ${rec.waiting_reason ? 'reason=' + String(rec.waiting_reason).slice(0, 160) : ''}`);
  return rec;
}

let finished = false;
let last = null; // 当前任务的最新状态，供断线恢复后继续判断

async function pollUntilDone(t, s, startedAt) {
  let polls = 0;
  let cur = s;
  while (cur.kind === 'pending' && polls < 40) {
    polls++;
    await sleep(3000);
    try {
      const r = await callRetry('wait_browser_flow', { task_id: cur.task_id, wait_seconds: 60 });
      cur = r.structuredContent || r;
    } catch (e) {
      process.stderr.write(`[T${t.no}] 轮询中断: ${String(e.message).slice(0, 100)}，改用 browser_status 续查\n`);
      try { const st = await callRetry('browser_status', {}); cur = st.structuredContent || st; } catch (_) { continue; }
    }
    if (!cur) continue;
    last = cur;
    console.log(`[T${t.no}] wait#${polls} kind=${cur.kind} state=${cur.state} step=${cur.step ?? '-'} calls=${cur.model_call_count ?? '-'}`);
    if (cur.kind === 'needs_user_input') { console.log(`[T${t.no}] ⏸ 需要用户: ${String(cur.prompt || '').slice(0, 300)}`); break; }
  }
  return cur;
}
await ensureServer();
if (!(await waitPlugin())) { console.error('插件未连入（检查 Chrome 与扩展）'); intentionalExit = true; child?.kill(); process.exit(2); }
console.log('插件已连接，开始基线跑批：' + (process.argv[2] ? '任务 ' + process.argv.slice(2).join(',') : '全部 5 个'));
const wanted = process.argv.slice(2).map(Number).filter(Boolean);
const results = [];
for (const t of TASKS.filter((t) => !wanted.length || wanted.includes(t.no))) {
  console.log(`\n===== T${t.no} ${t.name}（类型: ${t.types.join('/')}，预算 ${t.budget_min} 分钟）=====`);
  results.push(await runTask(t));
  await sleep(5000); // 任务间隔，让上一个任务资源释放
}
finished = true;
console.log('\n===== 基线汇总 =====');
for (const r of results) console.log(`T${r.no} ${r.name}: ${r.outcome}  ${r.elapsed_min}min  calls=${r.model_call_count ?? '-'}  steps=${r.step ?? '-'}`);
intentionalExit = true;
child?.kill();
process.exit(0);
