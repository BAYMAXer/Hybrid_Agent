'use strict';

const $ = id => document.getElementById(id);
const state = {
  runs: [], selected: null, detail: null, cursor: 0, more: false,
  messages: [], model: null, steps: [], tools: new Map(), results: new Set(),
  rows: [], images: [], errors: [], revision: 0, listKey: '', panelKey: '',
  filter: 'all', view: 'timeline', following: true, visibleRows: 80,
  token: '', authBlocked: false, loaded: false,
  listAt: 0, detailAt: 0, controller: null, poll: null, imageUrls: new Map(),
  requestedId: new URLSearchParams(location.search).get('id'),
};
const statusText = {
  running: '运行中', starting: '启动中', queued: '等待运行', preparing: '准备中',
  completed: '运行结束', verified: '结果已校验', succeeded: '运行结束', failed: '失败',
  error: '失败', timed_out: '已超时', timeout: '已超时', interrupted: '已中断', login_required: '需要登录',
  login_timeout: '等待登录超时', needs_review: '需要人工核验', browser_failed: '浏览器故障',
  cancelled: '已取消', aborted: '已中止', incomplete: '日志未完成', unknown: '状态未知',
};
const stopText = {
  stop: '正常结束', toolUse: '请求工具', tool_calls: '请求工具', tool_use: '请求工具',
  length: '达到长度限制', error: '执行出错', aborted: '已中止',
  content_filter: '内容过滤', max_tokens: '达到输出限制',
};
const phaseText = { setup: '准备工具', model_start: '启动模型', executing: '执行任务', waiting_login: '请在任务窗口登录，验证后自动继续', finalizing: '整理结果', finished: '结束' };
const roleText = { user: '用户', system: '系统', assistant: '模型', toolResult: '工具结果', tool: '工具结果', developer: '运行指令' };
const numberFormat = new Intl.NumberFormat('zh-CN');
const dateFormat = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const clockFormat = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });

function el(tag, css, value) {
  const element = document.createElement(tag);
  if (css) element.className = css;
  if (value !== undefined && value !== null) element.textContent = String(value);
  return element;
}

function jsonText(value) {
  if (typeof value === 'string') return value;
  try { return JSON.stringify(value, null, 2) ?? ''; }
  catch { return String(value); }
}

function dateValue(value) {
  if (value == null || value === '') return null;
  const date = new Date(typeof value === 'number' && Math.abs(value) < 1e11 ? value * 1000 : value);
  return Number.isFinite(date.getTime()) ? date : null;
}

function formatDate(value, format = dateFormat) {
  const date = dateValue(value);
  return date ? format.format(date) : '—';
}

function formatDuration(value) {
  if (value == null || !Number.isFinite(Number(value)) || value < 0) return '—';
  const seconds = Number(value);
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`;
  return `${Math.floor(seconds / 3600)} 小时 ${Math.floor(seconds % 3600 / 60)} 分`;
}

function group(run) {
  const status = run?.status;
  if (run?.active || ['running', 'starting', 'preparing', 'queued'].includes(status)) return 'active';
  if (['verified', 'completed', 'succeeded'].includes(status)) return 'finished';
  if (['failed', 'error', 'timed_out', 'timeout', 'interrupted', 'aborted', 'cancelled', 'incomplete', 'login_required', 'login_timeout', 'needs_review', 'browser_failed'].includes(status)) return 'failed';
  return 'unknown';
}

function applyStatus(element, run) {
  const value = group(run);
  const message = statusText[run.status] || (value === 'active' ? statusText.running : run.status || statusText.unknown);
  element.dataset.state = value;
  element.replaceChildren(el('span', 'dot'), document.createTextNode(message));
}

function titleOf(run) {
  const task = typeof run.task === 'string' ? run.task.trim().split(/\r?\n/, 1)[0].trim() : '';
  return task ? `${task.slice(0, 140)}${task.length > 140 ? '…' : ''}` : (run.id?.split('/').at(-1) || '未命名任务');
}

function endpoint(path, parameters) {
  const query = new URLSearchParams(parameters).toString();
  return `${path}?${query}`;
}

async function getJSON(path, signal) {
  const headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
  const result = await fetch(path, { signal, headers, cache: 'no-store' });
  if (result.status === 401) {
    const error = new Error('需要有效的日志查看令牌。');
    error.auth = true;
    throw error;
  }
  if (!result.ok) {
    let message;
    try { message = (await result.json()).error; } catch { /* non-JSON response */ }
    throw new Error(message || `日志服务返回 HTTP ${result.status}。`);
  }
  return result.json();
}

function setConnection(status, text) {
  $('connection').dataset.state = status;
  $('connection-label').textContent = text;
}

function showNotice(value) {
  $('notice').hidden = !value;
  $('notice').textContent = value || '';
}

function renderList() {
  const query = $('run-search').value.trim().toLocaleLowerCase();
  const records = state.runs.filter(run => (state.filter === 'all' || group(run) === state.filter)
    && (!query || [run.task, run.model, run.id].some(value => String(value ?? '').toLocaleLowerCase().includes(query))));
  $('run-count').textContent = numberFormat.format(state.runs.length);
  $('list-footer').textContent = state.loaded ? `显示 ${records.length} 项 · 共 ${state.runs.length} 项` : '正在读取任务记录…';
  const key = JSON.stringify([state.selected, state.loaded, records.map(run => [run.id, run.task, run.model, run.status, run.active, run.started_at])]);
  if (key === state.listKey) return;
  state.listKey = key;
  const list = $('run-list');
  const focusedRun = list.contains(document.activeElement) ? document.activeElement.dataset.run : null;
  const oldTop = list.scrollTop;
  const content = document.createDocumentFragment();
  for (const run of records) {
    const row = el('li');
    const button = el('button', 'run-row');
    button.type = 'button';
    button.dataset.run = run.id;
    button.setAttribute('aria-pressed', String(run.id === state.selected));
    button.title = run.task || run.id;
    const badge = el('span', 'status-badge');
    applyStatus(badge, run);
    const meta = el('span', 'row-meta');
    meta.append(el('span', 'row-model', run.model || run.id.split('/').at(-1)), el('span', 'row-date', formatDate(run.started_at)));
    button.append(el('span', 'row-title', titleOf(run)), badge, meta);
    row.append(button);
    content.append(row);
  }
  if (!records.length) content.append(el('li', 'list-empty', state.loaded ? '没有符合条件的任务' : '正在加载…'));
  list.replaceChildren(content);
  list.scrollTop = oldTop;
  if (focusedRun) Array.from(list.querySelectorAll('button')).find(node => node.dataset.run === focusedRun)?.focus({ preventScroll: true });
}

function resetEvents() {
  state.cursor = 0;
  state.more = true;
  state.revision += 1;
  state.rows = [];
  state.messages = [];
  state.steps = [];
  state.model = null;
  state.tools = new Map();
  state.results = new Set();
  state.images = [];
  state.errors = [];
}

function beginModel(event) {
  if (state.model) return state.model;
  const model = {
    kind: 'model', key: `model-${event.offset}`, index: state.steps.length + 1,
    inputCount: state.messages.length, start: event.timestamp, end: null,
    message: event.message || {}, event, finished: false, tools: [], drafts: new Map(),
  };
  state.model = model;
  state.steps.push(model);
  state.rows.push(model);
  return model;
}

function attachTool(event, model = state.steps.at(-1)) {
  const id = event.toolCallId || `offset-${event.offset}`;
  let tool = state.tools.get(id);
  if (!tool) {
    tool = { kind: 'tool', key: `tool-${id}`, id, name: event.toolName || '工具', args: event.args, start: null, end: null };
    state.tools.set(id, tool);
    if (model) model.tools.push(tool);
    else state.rows.push(tool);
  }
  tool.name = event.toolName || tool.name;
  if (event.args != null) tool.args = event.args;
  if (event.type === 'tool_execution_start') tool.start = event;
  if (event.type === 'tool_execution_update') tool.update = event;
  if (event.type === 'tool_execution_end') { tool.end = event; tool.update = null; }
  return tool;
}

function rememberImages(blocks, event, label) {
  for (const block of blocks || []) {
    if (block.type !== 'image' || !Number.isInteger(block.image_index)) continue;
    state.images.push({ name: label, url: endpoint('/api/event-image', { id: state.selected, offset: event.offset, index: block.image_index }) });
  }
}

function addHistory(message, event) {
  if (message.role === 'toolResult' || message.role === 'tool') {
    if (message.toolCallId && state.results.has(message.toolCallId)) return;
    if (message.toolCallId) state.results.add(message.toolCallId);
  }
  state.messages.push({ message, event });
}

function ingest(event) {
  const message = event.message;
  if (event.type === 'message_start' && message?.role === 'assistant') {
    beginModel(event);
  } else if (event.type === 'message_update' && typeof event.delta === 'string') {
    const model = beginModel(event);
    const type = event.delta_type || 'text';
    const key = `${type}-${event.contentIndex || 0}`;
    const draft = model.drafts.get(key) || { type, text: '' };
    draft.text += event.delta;
    model.drafts.set(key, draft);
  } else if (event.type === 'message_end' && message) {
    if (message.role === 'assistant') {
      const model = beginModel(event);
      model.end = event.timestamp;
      model.message = message;
      model.event = event;
      model.finished = true;
      model.drafts.clear();
      state.model = null;
      for (const block of message.content || []) {
        if (block.type === 'toolCall' || block.type === 'tool_call') attachTool({ ...event, toolCallId: block.id, toolName: block.name, args: block.arguments }, model);
      }
      rememberImages(message.content, event, `模型步骤 ${model.index}`);
      if (message.errorMessage) state.errors.push({ key: `model-${event.offset}`, name: `模型步骤 ${model.index}`, text: jsonText(message.errorMessage) });
    } else if (message.role === 'user') {
      state.rows.push({ kind: 'user', key: `user-${event.offset}`, event, message });
      rememberImages(message.content, event, '用户输入');
    } else if ((message.role === 'toolResult' || message.role === 'tool') && message.toolCallId) {
      const tool = state.tools.get(message.toolCallId);
      if (!tool?.end) {
        const result = { ...event, content: message.content, toolCallId: message.toolCallId, toolName: message.toolName, isError: message.isError, type: 'tool_execution_end' };
        attachTool(result);
        rememberImages(result.content, event, result.toolName || '工具输出');
      }
    }
    addHistory(message, event);
  } else if (['tool_execution_start', 'tool_execution_update', 'tool_execution_end'].includes(event.type)) {
    attachTool(event);
    if (event.type === 'tool_execution_end') {
      rememberImages(event.content, event, event.toolName || '工具输出');
      addHistory({ role: 'toolResult', toolName: event.toolName, toolCallId: event.toolCallId, content: event.content || [] }, event);
      if (event.isError || event.error) state.errors.push({ key: `tool-${event.offset}`, name: event.toolName || '工具错误', text: jsonText(event.error || (event.content || []).filter(block => block.type === 'text').map(block => block.text).join('\n')) });
    }
  } else if (event.error || /error|failed/.test(event.type || '')) {
    const row = { kind: 'error', key: `error-${event.offset}`, event, name: event.type || '运行错误', text: jsonText(event.error || '执行发生错误，详情请查看诊断日志。') };
    state.errors.push(row);
    state.rows.push(row);
  }
}

let shownFolds = new Set();

function badge(text, variant) {
  return el('span', `badge${variant ? ` ${variant}` : ''}`, text);
}

function fold(title, key, content, { open = false, extra = [], css = '', failed = false } = {}) {
  const details = el('details', `fold${css ? ` ${css}` : ''}`);
  details.dataset.fold = key;
  if (failed) details.dataset.failed = 'true';
  const summary = el('summary');
  if (title instanceof Node) summary.append(title);
  else summary.textContent = title;
  summary.append(...extra);
  const body = el('div', 'fold-body');
  let supplied = false;
  const fill = () => {
    if (details.open && !supplied) {
      supplied = true;
      body.append(content());
    }
  };
  details.append(summary, body);
  details.open = shownFolds.has(key) || open;
  fill();
  details.addEventListener('toggle', fill);
  return details;
}

function pre(value) { return el('pre', 'code-block', jsonText(value)); }

function field(label, node) {
  const container = el('div', 'output-stack');
  container.append(el('div', 'body-label', label), node);
  return container;
}

function imageLink(event, block) {
  return endpoint('/api/event-image', { id: state.selected, offset: event.offset, index: block.image_index });
}

async function imageURL(path) {
  const target = new URL(path, location.href);
  if (target.origin !== location.origin || !target.pathname.startsWith('/api/')) throw new Error('无效的本地截图地址。');
  const key = `${target.pathname}${target.search}`;
  if (!state.imageUrls.has(key)) {
    const cache = state.imageUrls;
    const headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
    const promise = fetch(key, { headers, cache: 'no-store', signal: state.controller?.signal })
      .then(response => {
        if (!response.ok || !response.headers.get('content-type')?.startsWith('image/')) throw new Error('无法读取截图。');
        return response.blob();
      })
      .then(blob => {
        if (cache !== state.imageUrls) throw new DOMException('Run changed', 'AbortError');
        return URL.createObjectURL(blob);
      })
      .catch(error => { cache.delete(key); throw error; });
    cache.set(key, promise);
  }
  return state.imageUrls.get(key);
}

function releaseImages() {
  const old = state.imageUrls;
  state.imageUrls = new Map();
  for (const promise of old.values()) promise.then(url => URL.revokeObjectURL(url)).catch(() => {});
  if ($('image-dialog').open) $('image-dialog').close();
  $('preview-image').removeAttribute('src');
}

const imageObserver = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const image = entry.target;
    imageObserver.unobserve(image);
    imageURL(image.dataset.path).then(url => {
      if (image.isConnected) image.src = url;
    }).catch(error => {
      if (image.isConnected && error.name !== 'AbortError') image.parentElement.querySelector('.image-label').textContent = '截图加载失败，点击重试';
    });
  }
});

function imageThumb(file) {
  const title = file.name || '运行截图';
  const button = el('button', 'image-button');
  button.type = 'button';
  button.setAttribute('aria-label', `查看截图：${title}`);
  const image = el('img');
  image.alt = title;
  image.loading = 'lazy';
  image.dataset.path = file.url;
  button.append(image, el('span', 'image-label', title));
  imageObserver.observe(image);
  button.addEventListener('click', async () => {
    try {
      const url = await imageURL(file.url);
      if (!button.isConnected) return;
      $('image-title').textContent = title;
      $('preview-image').alt = title;
      $('preview-image').src = url;
      if (!$('image-dialog').open) $('image-dialog').showModal();
    } catch (error) {
      if (error.name !== 'AbortError') showNotice(error.message);
    }
  });
  return button;
}

function blocksView(blocks, event, { details = true, calls = true } = {}) {
  const wrapper = el('div', 'output-stack');
  for (const [index, block] of (blocks || []).entries()) {
    if (block.type === 'text') {
      if (block.text) wrapper.append(el('div', 'plain-block', block.text));
    } else if (block.type === 'image' && Number.isInteger(block.image_index)) {
      wrapper.append(imageThumb({ name: `截图 ${block.image_index + 1}`, url: imageLink(event, block) }));
    } else if (block.type === 'toolCall' || block.type === 'tool_call') {
      if (calls) wrapper.append(field(block.name || '工具调用', pre(block.arguments ?? {})));
    } else if (['thinking', 'reasoning'].includes(block.type)) {
      const text = block.thinking || block.reasoning || block.text;
      if (details && text) wrapper.append(fold('日志中的推理内容', `thinking-${event.offset}-${index}`, () => pre(text)));
    } else if (details && block.type) {
      wrapper.append(fold(`记录内容 · ${block.type}`, `content-${event.offset}-${index}`, () => pre(block)));
    }
  }
  return wrapper;
}

function modelInput(model) {
  const fragment = document.createDocumentFragment();
  const context = state.detail?.context || {};
  const history = state.messages.slice(0, model.inputCount);
  fragment.append(el('p', 'section-help', '以下按运行日志中的上下文和消息顺序重建。'));
  if (context.system_prompt) fragment.append(fold('系统提示', `${model.key}-system`, () => pre(context.system_prompt)));
  if (!history.some(record => record.message.role === 'user')) {
    const task = context.task || state.detail?.task;
    if (task) fragment.append(field('用户任务', pre(task)));
  }
  for (const { message, event } of history) {
    const entry = el('div', 'message-entry');
    entry.append(badge(message.toolName || roleText[message.role] || message.role), blocksView(message.content, event));
    fragment.append(entry);
  }
  if (!history.length && !context.system_prompt && !context.task && !state.detail?.task) {
    fragment.append(el('p', 'section-help', '这次运行没有记录输入上下文。'));
  }
  return fragment;
}

function toolCard(tool) {
  const output = tool.end || tool.update;
  const failed = Boolean(output?.isError || output?.error);
  const status = failed ? '失败' : tool.end ? '完成' : tool.start ? '调用中' : '待调用';
  const started = dateValue(tool.start?.timestamp);
  const finished = dateValue(tool.end?.timestamp);
  const duration = Number.isFinite(output?.elapsed_ms) ? output.elapsed_ms / 1000 : (started && finished ? (finished - started) / 1000 : null);
  const extras = [badge(status, failed ? 'error' : tool.end ? 'success' : 'waiting')];
  if (duration != null && duration >= 0) extras.push(el('span', 'tool-timing', formatDuration(duration)));
  return fold(el('code', 'tool-name', tool.name), tool.key, () => {
    const fragment = document.createDocumentFragment();
    if (tool.args != null) fragment.append(field('工具输入', pre(tool.args)));
    if (output?.content?.length) fragment.append(field('工具输出', blocksView(output.content, output)));
    if (output?.error) fragment.append(field('错误', pre(output.error)));
    if (output?.details) fragment.append(fold('附加数据', `${tool.key}-details`, () => pre(output.details)));
    if (!tool.end) fragment.append(el('p', 'section-help', '正在等待工具返回结果。'));
    if (tool.end && !output?.content?.length && !output?.error && !output?.details) fragment.append(el('p', 'section-help', '这次工具调用没有记录输出。'));
    return fragment;
  }, { extra: extras, css: 'tool-fold', failed });
}

function cardHeader(title, variant, message, timestamp, extras = []) {
  const box = el('header', 'card-head');
  box.append(badge(title, variant), ...extras, el('span', 'spacer'));
  if (message) box.append(el('span', 'card-time', message));
  if (timestamp != null) box.append(el('time', 'card-time', formatDate(timestamp, clockFormat)));
  return box;
}

function modelCard(model) {
  const card = el('article', 'timeline-card');
  card.dataset.kind = 'model';
  const { message } = model;
  const usage = message.usage || {};
  const tokens = usage.totalTokens ?? usage.total_tokens;
  const reason = message.stopReason;
  const extras = [el('h3', '', `第 ${model.index} 步`), badge(model.finished ? (stopText[reason] || reason || '已返回') : '生成中', model.finished ? '' : 'waiting')];
  if (tokens != null) extras.push(el('span', 'card-time', `${numberFormat.format(tokens)} tokens`));
  card.append(cardHeader('模型', 'model', message.model || '', model.end ?? model.start, extras));

  const body = el('div', 'card-body');
  body.append(fold('模型输入', `${model.key}-input`, () => modelInput(model)));
  const content = model.finished ? blocksView(message.content, model.event, { calls: false }) : blocksView([...model.drafts.values()], model.event, { calls: false });
  if (content.childElementCount) body.append(field('模型输出', content));
  else if (!model.finished) body.append(el('p', 'section-help', '正在等待模型输出…'));
  if (message.errorMessage) body.append(field('模型错误', pre(message.errorMessage)));
  if (Object.keys(usage).length) body.append(fold('Token 用量', `${model.key}-usage`, () => pre(usage)));
  if (model.tools.length) {
    const calls = el('div', 'output-stack');
    for (const tool of model.tools) calls.append(toolCard(tool));
    body.append(field('工具调用', calls));
  }
  card.append(body);
  return card;
}

function otherCard(row) {
  const card = el('article', 'timeline-card');
  card.dataset.kind = row.kind;
  const body = el('div', 'card-body');
  if (row.kind === 'tool') {
    card.append(cardHeader('独立工具调用', 'tool', '', row.end?.timestamp || row.start?.timestamp));
    body.append(toolCard(row));
  } else if (row.kind === 'user') {
    card.append(cardHeader('用户输入', 'tool', '', row.event.timestamp));
    body.append(blocksView(row.message.content, row.event));
  } else {
    card.append(cardHeader('运行错误', 'error', row.name, row.event?.timestamp));
    body.append(pre(row.text));
  }
  card.append(body);
  return card;
}

function timelinePanel() {
  const fragment = document.createDocumentFragment();
  if (!state.rows.length) {
    fragment.append(el('p', 'blank-panel', group(state.detail) === 'active' ? '任务已开始，正在等待轨迹事件…' : '这次运行没有可显示的轨迹事件。'));
    return fragment;
  }
  if (state.rows.length > state.visibleRows) {
    const more = el('button', 'button paging', `显示更早的步骤 · 还有 ${state.rows.length - state.visibleRows} 项`);
    more.type = 'button';
    more.addEventListener('click', () => { state.visibleRows += 80; state.following = false; render(); });
    fragment.append(more);
  }
  const timeline = el('div', 'timeline');
  for (const row of state.rows.slice(-state.visibleRows)) timeline.append(row.kind === 'model' ? modelCard(row) : otherCard(row));
  fragment.append(timeline);
  return fragment;
}

function detailCard(title, body) {
  const card = el('article', 'detail-card');
  const container = el('div', 'card-body');
  container.append(body);
  card.append(el('h3', '', title), container);
  return card;
}

function contextPanel(detail) {
  const fragment = document.createDocumentFragment();
  const context = detail.context || {};
  const task = context.task || detail.task || '这次运行没有保存原始任务。';
  fragment.append(detailCard('原始任务', pre(task)));
  if (context.system_prompt) fragment.append(detailCard('系统提示', pre(context.system_prompt)));
  else fragment.append(detailCard('系统提示', el('p', 'section-help', '这次运行没有保存系统提示，仍可在各模型步骤展开已记录的输入。')));
  if (context.provider || context.model || context.settings) {
    const config = { provider: context.provider, model: context.model, ...(context.settings || {}) };
    fragment.append(detailCard('模型配置', pre(config)));
  }
  if (detail.summary?.reply) fragment.append(detailCard('最终回复', pre(detail.summary.reply)));
  return fragment;
}

function screenshots(detail) {
  const unique = new Map();
  for (const image of [...(detail?.screenshots || []), ...state.images]) {
    if (image.url && !unique.has(image.url)) unique.set(image.url, image);
  }
  return [...unique.values()];
}

function screenshotPanel(detail) {
  const files = screenshots(detail);
  if (!files.length) return el('p', 'blank-panel', '这次运行没有截图。');
  const gallery = el('div', 'gallery');
  files.forEach(file => gallery.append(imageThumb(file)));
  return gallery;
}

function diagnosticsPanel(detail) {
  const fragment = document.createDocumentFragment();
  if (state.errors.length) {
    const errors = el('div', 'errors-list');
    for (const error of state.errors) errors.append(fold(error.name, `diagnostic-${error.key}`, () => pre(error.text), { css: 'tool-fold', failed: true }));
    fragment.append(detailCard('执行错误', errors));
  }
  if (detail.summary && Object.keys(detail.summary).length) fragment.append(detailCard('运行摘要', pre(detail.summary)));
  for (const log of detail.diagnostics || []) {
    fragment.append(detailCard(log.name, fold(log.truncated ? '查看日志末尾' : '查看内容', `log-${log.name}`, () => pre(log.text), { open: Boolean(log.text) && state.errors.length > 0 })));
  }
  if (!fragment.childElementCount) fragment.append(el('p', 'blank-panel', '这次运行没有可用的诊断记录。'));
  return fragment;
}

function scrollHost() {
  return matchMedia('(max-width: 720px)').matches ? document.scrollingElement : $('main-pane');
}

function paintPanel(detail) {
  const content = $('panel');
  const context = detail.context || {};
  let version;
  if (state.view === 'timeline') version = [state.revision, state.visibleRows, detail.active, context.system_prompt, detail.task];
  else if (state.view === 'screenshots') version = screenshots(detail);
  else if (state.view === 'context') version = [context, detail.task, detail.summary?.reply];
  else version = [state.errors.length, detail.summary, detail.diagnostics];
  const key = JSON.stringify([state.selected, state.view, version]);
  if (key === state.panelKey) return;
  const oldView = content.dataset.view;
  const oldRun = content.dataset.run;
  const viewport = scrollHost();
  const stickToBottom = state.following && oldView === 'timeline' && state.view === 'timeline'
    && oldRun === state.selected && content.firstChild && viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 110;
  const focus = content.contains(document.activeElement) && document.activeElement.closest('[data-fold]')?.dataset.fold;
  for (const item of content.querySelectorAll('details[data-fold]')) {
    if (item.open) shownFolds.add(item.dataset.fold);
    else shownFolds.delete(item.dataset.fold);
  }
  for (const image of content.querySelectorAll('img[data-path]')) imageObserver.unobserve(image);
  const renderer = { timeline: timelinePanel, context: contextPanel, screenshots: screenshotPanel, diagnostics: diagnosticsPanel }[state.view];
  content.replaceChildren(renderer(detail));
  content.dataset.view = state.view;
  content.dataset.run = state.selected;
  state.panelKey = key;
  if (focus) Array.from(content.querySelectorAll('details[data-fold]')).find(node => node.dataset.fold === focus)?.querySelector('summary')?.focus({ preventScroll: true });
  if (stickToBottom) viewport.scrollTop = viewport.scrollHeight;
}

function render() {
  renderList();
  const detail = state.detail || state.runs.find(run => run.id === state.selected);
  if (!detail) {
    $('run-view').hidden = true;
    $('empty-view').hidden = false;
    $('empty-title').textContent = state.loaded ? '没有任务记录' : '正在读取任务';
    $('empty-text').textContent = state.loaded ? '运行任务后，可以在这里查看实时进度和历史记录。' : '运行中的任务和历史任务会显示在这里。';
    return;
  }
  $('run-view').hidden = false;
  $('empty-view').hidden = true;
  $('run-title').textContent = titleOf(detail);
  $('run-id').textContent = detail.id;
  applyStatus($('run-status'), detail);
  const context = detail.context || {};
  const source = detail.source === 'api' ? '任务 API' : detail.source === 'cli' ? '命令行' : detail.source;
  const meta = [
    ['模型', detail.model || context.model], ['提供方', context.provider], ['入口', source],
    ['接口版本', detail.interface_version && [detail.interface_version, detail.interface_commit?.slice(0, 8)].filter(Boolean).join(' · ')],
    ['阶段', group(detail) === 'active' ? phaseText[detail.phase] : null],
    ['开始', detail.started_at ? formatDate(detail.started_at) : '—'],
  ];
  $('run-meta').replaceChildren(...meta.filter(([, value]) => value).map(([label, value]) => {
    const pair = el('div');
    pair.append(el('dt', '', label), el('dd', '', value));
    return pair;
  }));
  const summary = detail.summary || {};
  const verification = $('verification');
  const verified = detail.status === 'verified';
  verification.hidden = !verified && detail.status !== 'completed';
  verification.dataset.verified = String(verified);
  verification.textContent = verified ? '已比对保存的文本 · 已确认 PNG 截图文件存在' : 'Prime 正常结束 · 未自动校验任务结果';
  const failure = summary.error || detail.error;
  $('run-error').hidden = !failure;
  $('run-error').textContent = failure ? jsonText(failure) : '';
  const loggedTokens = state.steps.reduce((sum, step) => sum + Number(step.message.usage?.totalTokens ?? step.message.usage?.total_tokens ?? 0), 0);
  const errors = Math.max(Number(summary.tool_errors || 0), state.errors.length, Number(Boolean(failure)));
  const seconds = group(detail) === 'active' && dateValue(detail.started_at)
    ? (Date.now() - dateValue(detail.started_at).getTime()) / 1000 : (detail.elapsed_seconds ?? summary.elapsed_seconds);
  const metrics = [
    ['模型步骤', summary.model_steps ?? state.steps.length], ['工具调用', summary.tool_calls ?? state.tools.size],
    ['总 Token', summary.tokens ?? (loggedTokens || null)], ['执行耗时', formatDuration(seconds)], ['错误事件', errors],
  ];
  $('metrics').replaceChildren(...metrics.map(([label, value]) => {
    const metric = el('div', 'metric');
    if (label === '错误事件' && value) metric.dataset.tone = 'error';
    metric.append(el('dt', '', label), el('dd', '', typeof value === 'number' && Number.isFinite(value) ? numberFormat.format(value) : value ?? '—'));
    return metric;
  }));
  $('screenshot-count').textContent = screenshots(detail).length || '';
  $('error-count').textContent = errors || '';
  $('follow').hidden = state.view !== 'timeline';
  $('follow').setAttribute('aria-pressed', String(state.following));
  $('follow-label').textContent = state.following ? '跟随进度' : '已暂停跟随';
  paintPanel(detail);
}

function selectRun(id) {
  if (id === state.selected) return;
  for (const image of $('panel').querySelectorAll('img[data-path]')) imageObserver.unobserve(image);
  $('panel').replaceChildren();
  state.controller?.abort();
  state.controller = new AbortController();
  releaseImages();
  state.selected = id;
  state.detail = null;
  state.detailAt = 0;
  state.visibleRows = 80;
  state.panelKey = '';
  shownFolds = new Set();
  resetEvents();
  const url = new URL(location.href);
  if (id) url.searchParams.set('id', id);
  else url.searchParams.delete('id');
  history.replaceState(null, '', url);
  scrollHost().scrollTop = 0;
  render();
}

async function refreshRuns() {
  const result = await getJSON('/api/runs');
  state.runs = Array.isArray(result.runs) ? result.runs : [];
  state.loaded = true;
  state.listAt = performance.now();
  if (!state.selected) {
    const requested = state.runs.find(run => run.id === state.requestedId);
    const first = requested || state.runs.find(run => group(run) === 'active') || state.runs[0];
    if (first) selectRun(first.id);
  }
}

async function refreshSelected(force) {
  const id = state.selected;
  if (!id) return;
  const signal = state.controller.signal;
  const snapshot = state.runs.find(run => run.id === id);
  const active = group(snapshot || state.detail) === 'active';
  const detailChanged = force || !state.detail || snapshot?.updated_at !== state.detail.updated_at || (active && performance.now() - state.detailAt > 1800);
  if (detailChanged) {
    const detail = await getJSON(endpoint('/api/run', { id }), signal);
    if (signal.aborted) return;
    state.detail = detail;
    state.detailAt = performance.now();
  }
  if (!detailChanged && !active && group(state.detail) !== 'active' && !state.more) return;
  for (let page = 0; page < 4; page += 1) {
    const cursor = state.cursor;
    const result = await getJSON(endpoint('/api/events', { id, cursor }), signal);
    if (signal.aborted) return;
    if (result.reset || result.cursor < cursor) resetEvents();
    state.cursor = Number.isSafeInteger(result.cursor) ? result.cursor : cursor;
    const events = result.events || [];
    if (events.length) {
      events.forEach(ingest);
      state.revision += 1;
    }
    state.more = Boolean(result.has_more) && (state.cursor !== cursor || events.length > 0);
    if (!state.more) break;
  }
}

let inFlight = false;
let pending = false;

async function poll(force = false) {
  if (state.authBlocked) return;
  if (inFlight) {
    pending ||= force;
    return;
  }
  window.clearTimeout(state.poll);
  inFlight = true;
  $('refresh').disabled = true;
  try {
    if (force || !state.loaded || performance.now() - state.listAt > 1700) await refreshRuns();
    await refreshSelected(force);
    setConnection('connected', '本地服务已连接');
    showNotice('');
  } catch (error) {
    if (error.name === 'AbortError') return;
    if (error.auth) {
      state.authBlocked = true;
      setConnection('auth', '等待令牌');
      $('auth-error').textContent = state.token ? '令牌未通过验证。' : '';
      if (!$('auth-dialog').open) $('auth-dialog').showModal();
      $('auth-token').focus();
    } else {
      setConnection('offline', '连接异常');
      showNotice(error instanceof TypeError ? '无法连接本地日志服务，检查任务 API 是否仍在运行。' : error.message);
    }
  } finally {
    inFlight = false;
    $('refresh').disabled = false;
    render();
    if (!state.authBlocked) {
      const forceNext = pending;
      pending = false;
      const delay = forceNext ? 0 : state.more || group(state.detail) === 'active' ? 900 : 1800;
      state.poll = window.setTimeout(() => poll(forceNext), delay);
    }
  }
}

$('run-list').addEventListener('click', event => {
  const button = event.target.closest('button[data-run]');
  if (button) { selectRun(button.dataset.run); poll(true); }
});
$('run-search').addEventListener('input', renderList);
$('run-filters').addEventListener('click', event => {
  const button = event.target.closest('button[data-filter]');
  if (!button) return;
  state.filter = button.dataset.filter;
  for (const item of $('run-filters').querySelectorAll('button')) item.setAttribute('aria-pressed', String(item === button));
  renderList();
});
$('view-tabs').addEventListener('click', event => {
  const button = event.target.closest('button[data-view]');
  if (!button || state.view === button.dataset.view) return;
  state.view = button.dataset.view;
  for (const item of $('view-tabs').querySelectorAll('button')) item.setAttribute('aria-pressed', String(item === button));
  render();
});
$('follow').addEventListener('click', () => {
  state.following = !state.following;
  render();
  if (state.following) scrollHost().scrollTop = scrollHost().scrollHeight;
});
$('refresh').addEventListener('click', () => {
  if (state.authBlocked) $('auth-dialog').showModal();
  else poll(true);
});
$('auth-form').addEventListener('submit', event => {
  event.preventDefault();
  state.token = $('auth-token').value.trim();
  if (!state.token) return;
  $('auth-token').value = '';
  $('auth-error').textContent = '';
  $('auth-dialog').close();
  state.authBlocked = false;
  poll(true);
});
$('close-image').addEventListener('click', () => $('image-dialog').close());
$('image-dialog').addEventListener('close', () => $('preview-image').removeAttribute('src'));

render();
poll(true);
