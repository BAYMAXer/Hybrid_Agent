// run-direct.mjs — 直连 Chrome 扩展的基线跑批（零依赖，自带 WebSocket 服务端）
// 扩展 command-bridge.js 当前连 ws://127.0.0.1:17903/ws（基线测试期临时端口，避开 DSH 常驻 MCP 的 17902）
// 协议：扩展连接后发 hello；本脚本发 {type:'cmd',id,action,payload}；扩展回 {type:'result',id,ok,data:{state}}
// 用法: node run-direct.mjs [taskNo...]
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const PORT = Number(process.env.DIRECT_WS_PORT || 17903);
const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';
const OUT = new URL('./baseline-results.jsonl', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const LOG = new URL('./baseline-progress.log', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const say = (line) => { console.log(line); try { appendFileSync(LOG, line + '\n'); } catch (_) {} };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- 运行轨迹落盘：每个任务一个目录，人可直接读 Markdown，机器可读 steps.jsonl ----
const RUNS_ROOT = process.env.RUNS_DIR || resolve(dirname(fileURLToPath(import.meta.url)), '..', 'runs');
let traceState = null;
let currentTaskNo = null;

function stampLocal(date = new Date()) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
    .format(date).replace(/[ :]/g, '').replace('-', '').replace('-', '');
}
function writeImage(dir, name, dataUrl) {
  try {
    const m = String(dataUrl || '').match(/^data:image\/(jpeg|png);base64,(.+)$/);
    if (!m) return null;
    const file = `${name}.${m[1] === 'png' ? 'png' : 'jpg'}`;
    writeFileSync(join(dir, 'shots', file), Buffer.from(m[2], 'base64'));
    return `shots/${file}`;
  } catch (_) { return null; }
}
function traceFor(data) {
  if (traceState && traceState.taskId === data.task_id) return traceState;
  const dir = join(RUNS_ROOT, `T${currentTaskNo || 0}-${stampLocal()}-${String(data.task_id || '').slice(0, 8)}`);
  mkdirSync(join(dir, 'shots'), { recursive: true });
  writeFileSync(join(dir, 'index.md'), [
    `# 任务轨迹 · T${currentTaskNo || '?'}`,
    '',
    `- 任务 ID：\`${data.task_id}\``,
    `- 指令：${String(data.instruction || '').replace(/\n/g, ' ')}`,
    `- 开始时间：${new Date().toISOString()}`,
    `- 目录：\`${dir}\``,
    '',
    '> 每一步：页面、计划步骤、动作与理由、执行结果、独立核验、模型调用、动作前后截图。',
    '',
  ].join('\n'));
  traceState = { taskId: data.task_id, dir, steps: 0 };
  return traceState;
}
function writeTrace(data) {
  if (!data || !data.task_id) return;
  try {
    const state = traceFor(data);
    if (data.kind === 'final') {
      const lines = [
        '', '',
        `## 结束 · ${data.at || ''}`,
        '',
        `- **最终状态**：**${data.state || '—'}**`,
        `- **步数**：${data.step_total ?? data.step ?? '—'}`,
        `- **模型调用总数**：${data.calls_count ?? '—'}`,
        data.outcome?.answer ? `- **回答**：${String(data.outcome.answer).slice(0, 800)}` : '',
        data.outcome?.verification_status ? `- **验收**：${data.outcome.verification_status}` : '',
        data.waiting_reason ? `- **停在这里的原因**：${data.waiting_reason}` : '',
        '',
      ];
      appendFileSync(join(state.dir, 'index.md'), lines.join('\n') + '\n');
      writeFileSync(join(state.dir, 'task.json'), JSON.stringify({ task_id: data.task_id, instruction: data.instruction, state: data.state, steps: data.step_total ?? data.step, calls: data.calls_count, outcome: data.outcome || null, waiting_reason: data.waiting_reason || null, updated_at: new Date().toISOString() }, null, 2));
      return;
    }
    state.steps += 1;
    const no = String(state.steps).padStart(2, '0');
    const before = writeImage(state.dir, `step-${no}-before`, data.before);
    const after = writeImage(state.dir, `step-${no}-after`, data.after);
    const action = data.action || {};
    const review = data.review || {};
    const calls = (data.calls || []).map((c) => `${c.role}/${c.purpose} ${c.elapsed_ms}ms`).join('、') || '—';
    const step = data.plan_step || {};
    const block = [
      '',
      '',
      `## 第 ${state.steps} 步 · ${data.at || ''}`,
      '',
      `- **页面**：${data.title ? data.title + ' — ' : ''}${data.url || ''}`,
      `- **计划步骤**：${step.id ? '`' + step.id + '` ' : ''}${String(step.goal || '—')}`,
      `- **动作**：\`${action.tool || '—'}\` ${action.target ? 'target=' + action.target : ''}${action.text ? ' text="' + action.text + '"' : ''}`,
      `- **理由**：${String(action.reason || '—')}`,
      `- **结果**：**${review.status || '—'}** · 页面有变化：${review.changed === false ? '否' : review.changed === true ? '是' : '未知'}`,
      `- **说明**：${String(review.reason || '—')}`,
      `- **子目标核验**：${review.subgoal || '—'}`,
      `- **模型调用**：${calls}`,
      '',
      before ? `\n**动作前**\n\n![before](${before})` : '',
      after ? `\n**动作后**\n\n![after](${after})` : '',
    ].join('\n');
    appendFileSync(join(state.dir, 'index.md'), block + '\n');
    appendFileSync(join(state.dir, 'steps.jsonl'), JSON.stringify({ no: state.steps, at: data.at, url: data.url, title: data.title, plan_step: step, action, review, calls: data.calls || [], before, after }) + '\n');
    writeFileSync(join(state.dir, 'task.json'), JSON.stringify({ task_id: data.task_id, instruction: data.instruction, steps: state.steps, last_url: data.url, updated_at: new Date().toISOString() }, null, 2));
  } catch (error) {
    console.log('[trace] 写入失败：' + (error?.message || error));
  }
}

// ---------- 任务定义（与 run-baseline.mjs 一致） ----------
const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' });
const TOMORROW = fmt.format(new Date(Date.now() + 86400000));
const TASKS = [
  {
    no: 1, name: '方案中心下载文档',
    instruction: '打开 https://itsc-soft-lb.sd.huawei.com/itsc/portal/#/portal-page ，进入方案中心，搜索并下载「Z项目IP韧性网络评估与目标网规划」。',
    url: 'https://itsc-soft-lb.sd.huawei.com/itsc/portal/#/portal-page', scope: 'new_tab', types: ['SPA', '文件列表'],
  },
  {
    no: 2, name: '谷歌搜索下载论文',
    instruction: '打开 https://www.google.com/ ，搜索论文 Attention Is All You Need，从搜索结果进入可下载的版本（如 PDF 链接侧的 [PDF] 入口），把论文 PDF 下载下来。',
    url: 'https://www.google.com/', scope: 'new_tab', types: ['搜索', '文件列表', '下载回执'],
  },
  {
    no: 3, name: 'W3会议预订',
    instruction: `在 W3（https://w3.huawei.com/next/indexa.html）中进入会议预订，在创建视频会议中预订一个主题为 GUI Agent 的会议，时间为明天（${TOMORROW}）下午两点到三点（14:00-15:00）。`,
    url: 'https://w3.huawei.com/next/indexa.html', scope: 'new_tab', types: ['表单', '日期选择器'],
  },
  {
    no: 4, name: '会议AI听导出',
    instruction: '打开 https://w3.huawei.com/emeeting/#/ ，找到会议 AI 听（会议AI听/AI听记入口），点击 XXXX，点击导出，选择语音转文字，然后确认导出。（注：「XXXX」按页面实际呈现的会议/记录条目理解，选取一条已有的 AI 听记录执行导出流程。）',
    url: 'https://w3.huawei.com/emeeting/#/', scope: 'new_tab', types: ['SPA', '弹窗', '导出'],
  },
  {
    no: 5, name: 'iLearning课程',
    instruction: '打开课程页 https://ilearning.huawei.com/course/100000/application-learn/COU20250731000005?classCode=Self-paced&typeId=mooc&sxz-lang=zh_CN ，完成课程报名并进入课程学习页。若页面显示「报名学习」，先点击它完成报名；报名成功后必须再点击「查看课程」进入课程学习页。',
    url: 'https://ilearning.huawei.com/course/100000/application-learn/COU20250731000005?classCode=Self-paced&typeId=mooc&sxz-lang=zh_CN', scope: 'new_tab', types: ['技能', '课程学习'],
  },
];

// ---------- 极简 WebSocket 服务端（RFC6455，仅文本帧 + ping/pong/close） ----------
let client = null;          // {socket, buf, frag, hello:{}}
const pendingCmds = new Map();
let seq = 0;

function parseFrame(buf) {
  if (buf.length < 2) return null;
  const op = buf[0] & 0x0f, fin = (buf[0] & 0x80) !== 0;
  const masked = (buf[1] & 0x80) !== 0;
  let len = buf[1] & 0x7f, off = 2;
  if (len === 126) { if (buf.length < 4) return null; len = buf.readUInt16BE(2); off = 4; }
  else if (len === 127) { if (buf.length < 10) return null; len = Number(buf.readBigUInt64BE(2)); off = 10; }
  if (len > 64 * 1024 * 1024) throw new Error('frame too large');
  const maskLen = masked ? 4 : 0;
  if (buf.length < off + maskLen + len) return null;
  let payload = buf.subarray(off + maskLen, off + maskLen + len);
  if (masked) {
    const mask = buf.subarray(off, off + 4);
    const out = Buffer.allocUnsafe(len);
    for (let i = 0; i < len; i++) out[i] = payload[i] ^ mask[i & 3];
    payload = out;
  }
  return { fin, op, payload, rest: buf.subarray(off + maskLen + len) };
}
function frame(op, payload) {
  const len = payload.length;
  let head;
  if (len < 126) head = Buffer.from([0x80 | op, len]);
  else if (len < 65536) { head = Buffer.alloc(4); head[0] = 0x80 | op; head[1] = 126; head.writeUInt16BE(len, 2); }
  else { head = Buffer.alloc(10); head[0] = 0x80 | op; head[1] = 127; head.writeBigUInt64BE(BigInt(len), 2); }
  return Buffer.concat([head, payload]);
}
function sendText(text) { try { client.socket.write(frame(0x1, Buffer.from(text, 'utf8'))); } catch (_) {} }

function onMessage(text) {
  let msg; try { msg = JSON.parse(text); } catch { return; }
  if (process.env.DIRECT_DEBUG) {
    if (msg.type === 'result') console.log(`[dbg] <- result id=${msg.id} ok=${msg.ok} bytes=${text.length}${msg.ok === false ? ' err=' + String(msg.error).slice(0, 120) : ''}`);
    else if (msg.type === 'event') console.log(`[dbg] <- event ${msg.event} bytes=${text.length}`);
    else console.log(`[dbg] <- ${msg.type} bytes=${text.length}`);
  }
  if (msg.type === 'hello') {
    console.log(`[ws] 扩展已连接：${msg.agent} v${msg.version}`);
    return;
  }
  if (msg.type === 'result' && typeof msg.id === 'string') {
    const p = pendingCmds.get(msg.id);
    if (!p) return;
    pendingCmds.delete(msg.id); clearTimeout(p.timer);
    if (msg.ok) p.resolve(msg.data && msg.data.state !== undefined ? msg.data.state : msg.data);
    else p.reject(new Error(String(msg.error || 'command failed')));
    return;
  }
  if (msg.type === 'event') {
    if (process.env.DIRECT_DEBUG && msg.event !== 'state') {
      const data = msg.data && (msg.data.label || msg.data.message || JSON.stringify(msg.data).slice(0, 200));
      console.log(`[dbg] <- event ${msg.event} ${String(data || '')}`.slice(0, 260));
    }
    if (msg.event === 'trace' && msg.data) { writeTrace(msg.data); return; }
    if (msg.event === 'action' && msg.data) {
      const a = msg.data;
      console.log(`[act] step=${a.step || '-'} ${a.tool} target=${a.target || '-'} ${a.text ? 'text="' + a.text + '" ' : ''}${String(a.reason || '').slice(0, 90)}`);
    }
    return;
  }
}

const http = createServer((req, res) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify({ ok: true, plugin_connected: !!client })); });
http.on('upgrade', (req, socket) => {
  const key = req.headers['sec-websocket-key'];
  if (!key) { socket.destroy(); return; }
  const accept = createHash('sha1').update(key + GUID).digest('base64');
  socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
  const c = { socket, buf: Buffer.alloc(0), frag: null };
  client = c;
  socket.on('data', (chunk) => {
    c.buf = Buffer.concat([c.buf, chunk]);
    for (;;) {
      let f; try { f = parseFrame(c.buf); } catch (e) { try { socket.destroy(); } catch (_) {} return; }
      if (!f) return;
      c.buf = f.rest;
      if (f.op === 0x1 || f.op === 0x0) {
        c.frag = Buffer.concat([c.frag || Buffer.alloc(0), f.payload]);
        if (f.fin) { const t = c.frag.toString('utf8'); c.frag = null; onMessage(t); }
      } else if (f.op === 0x9) { try { socket.write(frame(0xA, f.payload)); } catch (_) {} }
      else if (f.op === 0x8) { try { socket.end(); } catch (_) {} }
    }
  });
  socket.on('error', () => {});
  socket.on('close', () => { if (client === c) { client = null; console.log('[ws] 扩展断开'); } });
});

const cmd = (action, payload = {}, timeoutMs = 30000) => {
  if (!client) return Promise.reject(new Error('扩展未连接'));
  const id = 'd-' + (++seq);
  if (process.env.DIRECT_DEBUG) console.log(`[dbg] -> cmd ${action} id=${id}`);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { pendingCmds.delete(id); reject(new Error('命令超时: ' + action)); }, timeoutMs);
    pendingCmds.set(id, { resolve, reject, timer });
    sendText(JSON.stringify({ type: 'cmd', id, action, payload }));
  });
};
// getState 带重试：偶发无回包（扩展忙/SW 抖动）不该中断整轮基线
async function getState(retries = 3) {
  for (let i = 0; ; i++) {
    try { return await cmd('getState', {}, 60000); }
    catch (e) { if (i >= retries) throw e; console.log(`[dbg] getState 失败(${String(e.message).slice(0, 60)})，重试 ${i + 1}/${retries}`); await sleep(3000); }
  }
}

// ---------- 跑批 ----------
function snapshot(cur) {
  const task = (cur && cur.task) || {};
  const calls = Array.isArray(task.model_calls) ? task.model_calls : (Array.isArray(task.calls) ? task.calls : []);
  const agg = {};
  for (const c of calls) { const k = c.role + '/' + (c.purpose || ''); agg[k] = agg[k] || { role: c.role, purpose: c.purpose || '', count: 0, total_ms: 0 }; agg[k].count++; agg[k].total_ms += c.elapsed_ms || 0; }
  return {
    state: cur && cur.state, task_id: task.task_id || null,
    step: task.step, model_call_count: calls.length,
    url: (cur && cur.page_url) || (task.before && task.before.url) || null,
    last_actions: Array.isArray(task.ledger) ? Object.values(task.ledger).slice(-6).map((e) => ({ tool: e.action && e.action.tool, target: e.action && e.action.arguments && (e.action.arguments.target || e.action.arguments.url), status: e.status, reason: String((e.action && e.action.reason) || '').slice(0, 120) })) : null,
    model_calls_summary: Object.values(agg).sort((a, b) => b.count - a.count),
    waiting_reason: task.waiting_reason || (cur && (cur.error || cur.waitingMessage)) || null,
    reviews: Array.isArray(task.reviews) ? task.reviews.slice(-3).map((r) => ({ status: r.status, scope: r.scope || '', reason: String(r.reason || '').slice(0, 200) })) : null,
    finish_result: task.finish_result ? { status: task.finish_result.status, reason: String(task.finish_result.reason || '').slice(0, 300) } : null,
    answer: task.outcome && task.outcome.answer ? String(task.outcome.answer).slice(0, 800) : null,
    verification_status: task.outcome && task.outcome.verification_status || null,
    downloads: Array.isArray(cur && cur.downloads) ? cur.downloads.slice(-5) : null,
    downloaded_files: task.outcome && task.outcome.downloaded_files || null,
  };
}

async function runTask(t) {
  const started = Date.now();
  currentTaskNo = t.no; traceState = null;
  const rec = { no: t.no, name: t.name, types: t.types, channel: 'direct', started_at: new Date().toISOString(), instruction: t.instruction };
  try {
    await cmd('ensureReady', {}, 90000);
    const before = await getState();
    const bState = String((before && before.state) || '');
    const bTask = (before && before.task) || {};
    const running = before && !['idle', 'completed', 'failed', 'cancelled', 'authorized', 'connected', 'disconnected'].includes(bState);
    if (running && bTask.instruction === t.instruction) {
      // 接管同指令的残留任务（例如上一轮脚本被中断，任务仍在扩展侧执行）
      console.log(`[T${t.no}] 接管进行中的同指令任务 state=${bState} step=${bTask.step}，继续轮询`);
      rec.attached = true;
    } else {
      if (running) { console.log(`[T${t.no}] 清理残留任务 state=${bState}（指令不同）`); await cmd('cancel', {}, 30000).catch(() => {}); await sleep(2000); }
      await cmd('setObservationMode', { mode: 'auto' }, 30000).catch(() => {});
      await cmd('start', { instruction: t.instruction, scope: t.scope, url: t.url }, 120000);
      console.log(`[T${t.no}] start 已下发`);
    }
    await sleep(3000);
    let cur = await getState(), polls = 0;
    const HALT = new Set(['completed', 'failed', 'cancelled', 'waiting_user', 'paused']);
    while (!HALT.has(String(cur && cur.state)) && polls < 450) {
      polls++;
      await sleep(5000);
      try { cur = await getState(); } catch (e) { console.log(`[T${t.no}] getState 失败: ${String(e.message).slice(0, 80)}，继续`); continue; }
      const s = snapshot(cur);
      console.log(`[T${t.no}] poll#${polls} state=${s.state} step=${s.step ?? '-'} calls=${s.model_call_count}`);
      if (s.waiting_reason && HALT.has(String(s.state))) console.log(`[T${t.no}] ⏸ ${String(s.waiting_reason).slice(0, 260)}`);
    }
    const snap = snapshot(cur);
    Object.assign(rec, snap, { elapsed_min: +((Date.now() - started) / 60000).toFixed(2), poll_rounds: polls, finished_at: new Date().toISOString() });
    rec.outcome = snap.state === 'completed' ? 'PASS' : snap.state === 'waiting_user' || snap.state === 'paused' ? 'WAIT_USER' : snap.state === 'failed' || snap.state === 'cancelled' ? 'FAIL' : 'TIMEOUT';
  } catch (e) {
    rec.outcome = 'ERROR'; rec.error = String((e && e.message) || e).slice(0, 500);
    rec.elapsed_min = +((Date.now() - started) / 60000).toFixed(2);
  }
  appendFileSync(OUT, JSON.stringify(rec) + '\n');
  console.log(`[T${t.no}] ==> ${rec.outcome}  ${rec.elapsed_min}min  calls=${rec.model_call_count ?? '-'}  ${rec.waiting_reason ? 'reason=' + String(rec.waiting_reason).slice(0, 160) : ''}`);
  return rec;
}

// ---------- 启动 ----------
await new Promise((res) => http.listen(PORT, '127.0.0.1', res));
console.log(`[direct] WebSocket 服务端监听 ws://127.0.0.1:${PORT}/ws （等待扩展连接）`);
for (let i = 0; i < 180 && !client; i++) await sleep(1000);
if (!client) { console.error('扩展未连接：请在 chrome://extensions 里点一下 Browser Agent 的刷新（重载）按钮'); process.exit(2); }
if (process.env.DIRECT_ACTION === 'cancel') {
  const st = await cmd('getState', {}, 60000).catch(() => null);
  console.log('[direct] 当前 state=', st && st.state, 'url=', st && st.page_url);
  const r = await cmd('cancel', {}, 30000).catch((e) => ({ error: String(e.message) }));
  console.log('[direct] cancel =>', JSON.stringify(r).slice(0, 200));
  try { client && client.socket.end(); } catch (_) {}
  http.close(); process.exit(0);
}
if (process.env.DIRECT_ACTION === 'dump') {
  const st = await cmd('getState', {}, 60000);
  const task = (st && st.task) || {};
  const ledger = (st && st.ledger && Object.values(st.ledger)) || (task.ledger && Object.values(task.ledger)) || [];
  const out = {
    state: st && st.state, url: (st && st.page_url) || (task.before && task.before.url) || null,
    step: task.step, goal: task.plan && task.plan.steps && task.plan.steps.map((s) => ({ id: s.id, done: s.status || s.state, goal: String(s.goal || '').slice(0, 80) })),
    current_step: task.current_plan_step_id || null,
    waiting_reason: task.waiting_reason || (st && st.error) || null,
    last_actions: ledger.slice(-12).map((e) => ({ tool: (e.action && e.action.tool) || e.tool, target: (e.action && e.action.arguments && e.action.arguments.target) || e.target || null, status: e.status, reason: String((e.action && e.action.reason) || e.reason || '').slice(0, 100) })),
    reviews: (task.reviews || []).slice(-6).map((r) => ({ status: r.status, scope: r.scope, reason: String(r.reason || '').slice(0, 120) })),
    memory_records: (task.memory && task.memory.records || []).length,
  };
  console.log(JSON.stringify(out, null, 1));
  try { client && client.socket.end(); } catch (_) {}
  http.close(); process.exit(0);
}
const wanted = process.argv.slice(2).map(Number).filter(Boolean);
if (process.env.DIRECT_ACTION === 'reload') {
  const r = await cmd('reloadExtension', {}, 30000).catch((e) => ({ error: String(e.message) }));
  console.log('[direct] reloadExtension =>', JSON.stringify(r).slice(0, 240));
  try { client && client.socket.end(); } catch (_) {}
  http.close(); process.exit(0);
}
const list = TASKS.filter((t) => !wanted.length || wanted.includes(t.no));
console.log('开始直连基线跑批：' + list.map((t) => 'T' + t.no).join(','));
const results = [];
for (const t of list) {
  console.log(`\n===== T${t.no} ${t.name}（${t.types.join('/')}）=====`);
  results.push(await runTask(t));
  await sleep(4000);
}
console.log('\n===== 直连基线汇总 =====');
for (const r of results) console.log(`T${r.no} ${r.name}: ${r.outcome}  ${r.elapsed_min}min  calls=${r.model_call_count ?? '-'}  steps=${r.step ?? '-'}`);
try { client && client.socket.end(); } catch (_) {}
http.close();
process.exit(0);
