'use strict';

const $ = id => document.getElementById(id);
const API = '/api/evolution';
const state = {
  data: null, token: '', authBlocked: false, operation: false, refreshing: null,
  datasetId: '', preview: null, parentId: '', versionId: '', versionDetail: null,
  trainingId: '', jobId: '', evidence: new Map(), jobs: new Map(), jobRequests: new Map(),
  pendingBuild: '', poll: null,
};
const kindNames = { train: '训练', build: '候选生成', evaluate: '评测' };
const jobStatuses = {
  queued: ['active', '等待运行'], running: ['active', '运行中'],
  completed: ['finished', '已完成'], failed: ['failed', '运行失败'],
  interrupted: ['warning', '已中断'],
};
const splitNames = { train: '训练', validation: '验证', val: '验证', test: '测试' };
const failureNames = { infrastructure: '环境故障', task_execution: '执行异常' };
const evidenceLimit = 20;
const numberFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 });
const percentFormat = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 });
const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' });

function el(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value != null) element.textContent = String(value);
  return element;
}

function valueText(value) {
  return value == null || value === '' ? '—' : String(value);
}

function numberText(value) {
  return typeof value === 'number' && Number.isFinite(value) ? numberFormat.format(value) : valueText(value);
}

function dateText(value) {
  const date = new Date(value);
  return value && Number.isFinite(date.getTime()) ? dateFormat.format(date) : '时间未知';
}

function notice(message = '', tone = 'error') {
  $('notice').textContent = message;
  $('notice').dataset.tone = tone;
  $('notice').hidden = !message;
}

function connection(status, label) {
  $('connection').dataset.state = status;
  $('connection-label').textContent = label;
}

function showAuth() {
  state.authBlocked = true;
  connection('auth', '等待令牌');
  renderControls();
  $('auth-error').textContent = state.token ? '令牌未通过验证。' : '';
  if (!$('auth-dialog').open) $('auth-dialog').showModal();
  $('auth-token').focus();
}

async function request(path = '', options = {}) {
  const headers = new Headers(options.headers);
  if (state.token) headers.set('Authorization', 'Bearer ' + state.token);
  const response = await fetch(API + path, { ...options, headers, cache: 'no-store' });
  if (response.status === 401) {
    showAuth();
    const error = new Error('需要有效的本地 API 令牌。');
    error.auth = true;
    throw error;
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.error || '演进服务返回 HTTP ' + response.status + '。');
  }
  return response;
}

async function get(path, id) {
  const query = id ? '?' + new URLSearchParams({ id }) : '';
  return (await request(path + query)).json();
}

async function post(path, data) {
  return (await request(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  })).json();
}

function reportError(error) {
  if (!error.auth) notice(error.message || '无法连接到演进服务。');
}

function activeJob(job) {
  return job && (job.status === 'queued' || job.status === 'running');
}

function selectedDataset() {
  return state.data?.datasets.find(dataset => dataset.id === state.datasetId);
}

function selectedVersion() {
  return state.data?.versions.find(version => version.id === state.versionId);
}

function selectedJob() {
  return state.data?.jobs.find(job => job.id === state.jobId);
}

function selectedTraining() {
  return state.data?.jobs.find(job => job.id === state.trainingId);
}

function taskCounts(dataset) {
  if (!dataset?.manifest) {
    const train = dataset?.train_count || 0;
    const validation = dataset?.validation_count || 0;
    return { total: train + validation, train, validation };
  }
  const tasks = dataset?.manifest?.tasks || [];
  return {
    total: tasks.length,
    train: tasks.filter(task => task.split === 'train').length,
    validation: tasks.filter(task => ['validation', 'val'].includes(task.split)).length,
  };
}

function datasetText(dataset) {
  const counts = taskCounts(dataset);
  return '共 ' + counts.total + ' 条 · 训练 ' + counts.train + ' 条 · 验证 ' + counts.validation + ' 条';
}

function setOptions(id, entries, selected, empty) {
  const select = $(id);
  const signature = JSON.stringify([entries, empty]);
  if (select.dataset.options !== signature) {
    const options = entries.length ? entries : [['', empty]];
    select.replaceChildren(...options.map(([value, text]) => {
      const option = el('option', '', text);
      option.value = value;
      return option;
    }));
    select.dataset.options = signature;
  }
  select.value = selected;
}

function statusBadge(target, tone, label) {
  target.dataset.state = tone;
  target.replaceChildren(el('span', 'dot'), document.createTextNode(label));
  target.hidden = false;
  return target;
}

function outcome(passed) {
  return passed === true ? statusBadge(el('span', 'status-badge'), 'finished', '通过')
    : passed === false ? statusBadge(el('span', 'status-badge'), 'failed', '未通过')
    : el('span', 'field-note', '未评分');
}

function taskOutcome(row) {
  if (row.failure_type === 'infrastructure') return statusBadge(el('span', 'status-badge'), 'warning', '评分不可用');
  return outcome(row.score == null ? null : row.passed);
}

function table(label, headings, rows) {
  const node = el('table', 'record-table');
  node.setAttribute('aria-label', label);
  const headingsRow = node.createTHead().insertRow();
  for (const heading of headings) {
    const column = el('th', '', heading);
    column.scope = 'col';
    headingsRow.append(column);
  }
  const body = node.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = valueText(value);
    }
  }
  return node;
}

function taskTable(label, headings, rows, rowValues) {
  const pageSize = 50;
  if (rows.length <= pageSize) return table(label, headings, rows.map(rowValues));
  const container = el('div', 'paged-table');
  const controls = el('div', 'action-row');
  const back = el('button', 'button compact', '上一页');
  const next = el('button', 'button compact', '下一页');
  const position = el('span', 'field-note');
  let offset = 0;
  back.type = next.type = 'button';
  controls.append(back, next, position);
  const body = el('div');
  container.append(controls, body);
  const render = () => {
    const end = Math.min(offset + pageSize, rows.length);
    body.replaceChildren(table(label, headings, rows.slice(offset, end).map(rowValues)));
    back.disabled = offset === 0;
    next.disabled = end === rows.length;
    position.textContent = (offset + 1) + '–' + end + ' / ' + rows.length;
  };
  back.addEventListener('click', () => { offset -= pageSize; render(); });
  next.addEventListener('click', () => { offset += pageSize; render(); });
  render();
  return container;
}

function logLink(runId) {
  if (!runId) return el('span', 'field-note', '—');
  const link = el('a', 'nowrap', '查看日志');
  link.href = '/logs?' + new URLSearchParams({ id: runId });
  link.target = '_blank';
  link.rel = 'noopener';
  return link;
}

function showPreview() {
  const dataset = state.preview;
  $('preview').hidden = !dataset;
  if (!dataset) return;
  $('preview-title').textContent = dataset.name;
  $('preview-info').textContent = datasetText(dataset);
  const tasks = dataset.manifest?.tasks || [];
  $('preview-tasks').replaceChildren(taskTable('导入预览', ['任务 ID', '分组', '场景', '任务', '校验'], tasks, task => {
    const scene = state.data?.scenes?.[task.scene];
    return [
      el('code', 'data-id', task.id || task.task_id), splitNames[task.split] || task.split,
      typeof scene === 'string' ? scene : scene?.label || task.scene,
      el('div', 'task-text', task.prompt || task.task || task.instruction || task.title || '—'),
      resultChecks(task.checks, '查看校验'),
    ];
  }));
}

function evidenceKey(jobId, taskId) {
  return jobId + '\n' + taskId;
}

function renderEvidence() {
  const target = $('evidence');
  const job = state.jobs.get(state.trainingId);
  const key = state.trainingId + ':' + jobRevision(job);
  if (target.dataset.rendered === key) return;
  target.dataset.rendered = key;
  const eligible = job?.results?.filter(row => row.split === 'train' && row.run_id && row.failure_type !== 'infrastructure');
  if (!eligible?.length) {
    const message = state.trainingId
      ? (job ? '本次训练没有可选的运行证据。' : '正在读取训练结果…')
      : '先使用所选父版本运行训练任务。';
    target.replaceChildren(el('p', 'blank-panel', message));
    return;
  }
  target.replaceChildren(taskTable('可选训练证据', ['选用', '任务 ID', '分数', '结果', '日志'], eligible, row => {
    const key = evidenceKey(job.id, row.task_id);
    const input = el('input');
    input.type = 'checkbox';
    input.checked = state.evidence.has(key);
    input.setAttribute('aria-label', '选用任务 ' + row.task_id);
    input.addEventListener('change', () => {
      notice();
      if (input.checked && state.evidence.size >= evidenceLimit) {
        input.checked = false;
        notice('每个候选版本最多使用 20 条训练记录。');
        return;
      }
      if (input.checked) state.evidence.set(key, { job_id: job.id, task_id: row.task_id });
      else state.evidence.delete(key);
      renderControls();
    });
    return [input, el('code', 'data-id', row.task_id), numberText(row.score), taskOutcome(row), logLink(row.run_id)];
  }));
}

function latestEvaluation(versionId) {
  return state.data?.jobs.find(job => job.kind === 'evaluate'
    && (job.parameters?.candidate_id || job.parameters?.version_id) === versionId);
}

function versionState(version) {
  if (version.id === state.data?.active?.id) return ['finished', '当前生效'];
  if (version.activated) return ['finished', '可回滚'];
  if (version.can_activate) return ['finished', '可启用'];
  const evaluation = latestEvaluation(version.id);
  if (activeJob(evaluation)) return ['active', '评测中'];
  if (evaluation?.status === 'completed' && evaluation.result?.eligible === false) return ['failed', '未通过评测'];
  if (evaluation?.status === 'failed') return ['failed', '评测执行失败'];
  if (evaluation?.status === 'interrupted') return ['warning', '评测已中断'];
  return ['warning', '待评测'];
}

function meta(items) {
  const list = el('dl', 'run-meta');
  for (const [label, content] of items) {
    const item = el('div');
    item.append(el('dt', '', label), el('dd', '', valueText(content)));
    list.append(item);
  }
  return list;
}

function diffView(diff) {
  const block = el('div', 'version-diff');
  const pre = el('pre', 'code-block');
  pre.tabIndex = 0;
  pre.setAttribute('aria-label', '候选版本改动');
  const fragment = document.createDocumentFragment();
  for (const line of diff.split('\n')) {
    const tone = /^(diff |index |--- |\+\+\+ |@@)/.test(line) ? 'diff-meta'
      : line.startsWith('+') ? 'diff-added' : line.startsWith('-') ? 'diff-removed' : '';
    fragment.append(el('span', tone, line + '\n'));
  }
  pre.append(fragment);
  block.append(el('h3', '', '相对父版本的改动'), pre);
  return block;
}

function renderVersion() {
  const target = $('version-details');
  const version = selectedVersion();
  $('version-status').hidden = !version;
  $('evaluation-controls').hidden = !version?.parent_id;
  $('activation-controls').hidden = !version || version.id === state.data?.active?.id;
  if (version) statusBadge($('version-status'), ...versionState(version));

  const detail = state.versionDetail;
  const signature = JSON.stringify([version?.id, version?.commit, version?.summary, version?.parent_id, detail?.diff]);
  if (target.dataset.rendered === signature) return;
  target.dataset.rendered = signature;
  if (!version) {
    target.replaceChildren(el('p', 'blank-panel', '导入样本集后可查看接口基线。'));
    return;
  }
  const description = el('p', 'field-note', version.summary);
  const data = meta([['提交', version.commit], ['父版本', version.parent_id]]);
  target.replaceChildren(description, data);
  if (version.parent_id) {
    if (typeof detail?.diff === 'string' && detail.diff.trim()) target.append(diffView(detail.diff));
    else target.append(el('p', 'blank-panel', detail ? '此版本没有可审阅的改动。' : '正在读取版本改动…'));
  }
}

function resultChecks(checks, label = '查看检查') {
  if (!checks || !Object.keys(checks).length) return el('span', 'field-note', '—');
  const details = el('details', 'checks-cell');
  details.append(el('summary', '', label), el('pre', 'code-block', JSON.stringify(checks, null, 2)));
  return details;
}

function renderResults(results) {
  const headings = ['接口版本', '任务 ID', '分数', '结果', '失败类型', '用时', '工具调用', 'Tokens', '检查', '日志'];
  return taskTable('逐任务结果', headings, results, row => [
    el('code', 'data-id', valueText(row.version_id)), el('code', 'data-id', valueText(row.task_id)),
    numberText(row.score), taskOutcome(row), failureNames[row.failure_type] || row.failure_type,
    row.elapsed_seconds == null ? '—' : numberText(row.elapsed_seconds) + ' 秒',
    numberText(row.tool_calls), numberText(row.tokens), resultChecks(row.checks), logLink(row.run_id),
  ]);
}

function jobSection(title, content) {
  const section = el('section', 'job-section');
  const body = el('div', 'table-wrap');
  body.append(content);
  section.append(el('h3', '', title), body);
  return section;
}

function showJobResult(target, job) {
  const result = job.result;
  if (result?.summary?.length) {
    const rows = result.summary.map(row => [
      el('code', 'data-id', row.version_id), numberText(row.total), numberText(row.scored),
      numberText(row.passed), numberText(row.mean_score),
      typeof row.pass_rate === 'number' ? percentFormat.format(row.pass_rate) : '—',
      numberText(row.elapsed_seconds), numberText(row.tool_calls), numberText(row.tokens),
    ]);
    target.append(jobSection('版本汇总', table('版本汇总',
      ['版本', '任务数', '已评分', '通过', '平均分', '通过率', '总用时（秒）', '工具调用', 'Tokens'], rows)));
  }
  if (job.kind === 'evaluate' && result) {
    if (typeof result.eligible === 'boolean') {
      const badge = el('span', 'status-badge job-verdict');
      target.append(statusBadge(badge, result.eligible ? 'finished' : 'failed',
        result.eligible ? '达到启用条件' : '未达到启用条件'));
    }
    if (result.compatibility?.length) {
      const rows = result.compatibility.map(check => [check.case, outcome(check.passed), check.error]);
      target.append(jobSection('兼容性检查', table('兼容性检查', ['检查项', '结果', '说明'], rows)));
    }
    if (result.regressions?.length) {
      target.append(el('p', 'field-note', '出现退化的验证任务 · ' + result.regressions.join('、')));
    }
    if (result.incomplete?.length) {
      target.append(el('p', 'field-note', '评分不完整的验证任务 · ' + result.incomplete.join('、')));
    }
  }
  if (job.kind === 'build' && result?.version_id) {
    const link = el('a', '', '审阅候选版本 ' + result.version_id);
    link.href = '#review';
    link.addEventListener('click', () => selectVersion(result.version_id));
    target.append(link);
  }
  if (job.results?.length) target.append(jobSection('逐任务结果', renderResults(job.results)));
}

function renderJob() {
  const summary = selectedJob();
  const job = state.jobs.get(state.jobId) || summary;
  const target = $('job-detail');
  $('job-status').hidden = !job;
  if (job) statusBadge($('job-status'), ...(jobStatuses[job.status] || ['warning', '状态未知']));
  const signature = JSON.stringify(job || null);
  if (target.dataset.rendered === signature) return;
  target.dataset.rendered = signature;
  if (!job) {
    target.replaceChildren(el('p', 'blank-panel', '训练、候选生成与评测的进度和结果会显示在这里。'));
    return;
  }
  const progressRow = el('div', 'job-progress');
  const progress = el('progress');
  progress.max = Math.max(job.total || 0, 1);
  progress.value = job.done || 0;
  progress.setAttribute('aria-label', '运行完成进度');
  progressRow.append(progress, el('span', 'field-note mono', (job.done || 0) + ' / ' + (job.total || 0)));
  target.replaceChildren(progressRow);
  if (job.message) {
    const style = job.status === 'failed' ? 'run-error job-error' : 'field-note';
    target.append(el('p', style, job.message));
  }
  showJobResult(target, job);
}

function renderControls() {
  const dataset = selectedDataset();
  const version = selectedVersion();
  const active = state.data?.active;
  const counts = taskCounts(dataset);
  const busy = state.data?.jobs.some(activeJob);
  const writable = Boolean(state.data?.writable) && !state.authBlocked;
  const usable = writable && !state.operation;
  const canRun = usable && !busy;
  const diffReady = typeof state.versionDetail?.diff === 'string' && Boolean(state.versionDetail.diff.trim());
  const review = $('review-acknowledgement');

  $('refresh').disabled = state.operation;
  $('template').disabled = !state.data || state.authBlocked || state.operation;
  $('import').disabled = !usable || !$('workbook').files.length;
  $('save-dataset').disabled = !usable || !state.preview;
  $('train').disabled = !canRun || !state.parentId || !counts.train;
  $('build').disabled = !canRun || !state.parentId || !state.evidence.size;
  review.disabled = !diffReady;
  $('evaluate').disabled = !canRun || !version?.parent_id || !counts.validation || !diffReady || !review.checked;
  $('activate').disabled = !canRun || !version?.can_activate || version.id === active?.id;

  $('train-hint').textContent = busy ? '等待当前演进任务结束'
    : !dataset ? '请先选择样本集' : !counts.train ? '请选择含训练任务的样本集' : '';
  $('build-hint').textContent = state.evidence.size ? '已选 ' + state.evidence.size + ' 条训练记录' : '请选择至少一条训练记录';
  $('evaluate-hint').textContent = version?.parent_id && !counts.validation ? '请选择含验证任务的样本集。' : '';
  $('activate').textContent = version?.activated ? '回滚至所选版本' : '启用所选版本';
  $('activate-hint').textContent = busy ? '等待当前演进任务结束' : version?.can_activate ? '' : '通过兼容性与验证集评测后可启用。';
}

function jobLabel(job) {
  const dataset = state.data.datasets.find(item => item.id === job.parameters?.dataset_id);
  return [kindNames[job.kind], job.parameters?.version_id, dataset?.name, dateText(job.created_at),
    jobStatuses[job.status]?.[1] || '状态未知'].filter(Boolean).join(' · ');
}

function changeVersion(id) {
  if (state.versionId === id) return;
  state.versionId = id;
  state.versionDetail = null;
  $('review-acknowledgement').checked = false;
}

function renderSummary() {
  const data = state.data;
  if (!data) return;
  const active = data.active;
  $('active-version').textContent = active?.id || '—';
  $('active-summary').textContent = active?.summary || '尚未初始化';
  $('mode-notice').hidden = data.writable;
  $('mode-notice').textContent = '当前服务为只读模式。可以查看历史运行、版本与模板。';

  if (!selectedDataset()) state.datasetId = data.datasets[0]?.id || '';
  const datasets = data.datasets.map(dataset => [dataset.id, dataset.name + ' · ' + dataset.id]);
  setOptions('dataset', datasets, state.datasetId, '暂无已保存的样本集');
  $('dataset-info').textContent = state.datasetId ? datasetText(selectedDataset()) : '';

  const versions = data.versions.map(version => [version.id, version.id + ' · ' + versionState(version)[1]]);
  if (!data.versions.some(version => version.id === state.parentId)) state.parentId = active?.id || '';
  setOptions('parent-version', versions, state.parentId, '暂无接口版本');
  const training = data.jobs.filter(job => job.kind === 'train' && job.status === 'completed'
    && job.parameters?.version_id === state.parentId);
  if (!training.some(job => job.id === state.trainingId)) state.trainingId = training[0]?.id || '';
  setOptions('training-job', training.map(job => [job.id, jobLabel(job)]), state.trainingId, '所选父版本暂无训练运行');

  if (!selectedVersion()) changeVersion(active?.id || data.versions[0]?.id || '');
  setOptions('version', versions, state.versionId, '暂无接口版本');

  if (!selectedJob()) state.jobId = (data.jobs.find(activeJob) || data.jobs[0])?.id || '';
  setOptions('job', data.jobs.map(job => [job.id, jobLabel(job)]), state.jobId, '暂无演进运行');

  renderEvidence();
  renderVersion();
  renderJob();
  renderControls();
}

async function loadVersion() {
  const id = state.versionId;
  if (!id || state.versionDetail?.id === id) return;
  const detail = await get('/version', id);
  if (state.versionId !== id) return;
  state.versionDetail = detail;
  renderVersion();
  renderControls();
}

function jobRevision(job) {
  return job ? JSON.stringify([job.id, job.status, job.done, job.total, job.message, job.result]) : '';
}

async function loadJob(summary) {
  if (!summary) return;
  const id = summary.id;
  const revision = jobRevision(summary);
  const cached = state.jobs.get(id);
  if (cached?.results && jobRevision(cached) === revision) return;
  if (!state.jobRequests.has(id)) {
    const request = get('/job', id).finally(() => state.jobRequests.delete(id));
    state.jobRequests.set(id, request);
  }
  const detail = await state.jobRequests.get(id);
  state.jobs.set(id, detail);
  if (state.pendingBuild === id && !activeJob(detail)) {
    state.pendingBuild = '';
    const versionId = detail.result?.version_id;
    if (versionId && state.data.versions.some(version => version.id === versionId)) changeVersion(versionId);
    renderSummary();
    await loadVersion();
  }
  if (state.jobId === id) renderJob();
  if (state.trainingId === id) renderEvidence();
}

async function refresh() {
  if (state.authBlocked) return;
  if (state.refreshing) return state.refreshing;
  state.refreshing = (async () => {
    const previousActive = state.data?.active?.id;
    let data;
    try {
      data = await get('');
      if ($('connection').dataset.state === 'offline') notice();
      connection('connected', '本机已连接');
    } catch (error) {
      if (!error.auth) connection('offline', '连接失败');
      throw error;
    }
    if (previousActive !== data.active?.id && state.parentId === previousActive) {
      state.parentId = data.active?.id || '';
      state.evidence.clear();
    }
    state.data = data;
    renderSummary();
    await Promise.all([loadVersion(), loadJob(selectedTraining()), loadJob(selectedJob())]);
  })().finally(() => { state.refreshing = null; });
  return state.refreshing;
}

async function selectVersion(id) {
  changeVersion(id);
  renderSummary();
  try { await loadVersion(); } catch (error) { reportError(error); }
}

async function perform(action) {
  if (state.operation) return;
  state.operation = true;
  notice();
  renderControls();
  try {
    await action();
  } catch (error) {
    reportError(error);
  } finally {
    state.operation = false;
    renderControls();
  }
}

function submitJob(kind) {
  const input = { kind, version_id: kind === 'evaluate' ? state.versionId : state.parentId };
  if (kind === 'build') {
    input.model = $('model').value.trim();
    input.evidence = Array.from(state.evidence.values());
  } else {
    input.dataset_id = state.datasetId;
    if (kind === 'evaluate') input.reviewed = $('review-acknowledgement').checked;
  }
  return perform(async () => {
    if (state.refreshing) await state.refreshing;
    const job = await post('/jobs', input);
    if (kind === 'build') state.pendingBuild = job.id;
    state.data.jobs.unshift(job);
    state.jobs.set(job.id, job);
    state.jobId = job.id;
    renderSummary();
    $('history').scrollIntoView({ block: 'start' });
    $('job').focus({ preventScroll: true });
    await refresh();
  });
}

function queuePoll() {
  clearTimeout(state.poll);
  const busy = state.data?.jobs.some(activeJob);
  state.poll = setTimeout(async () => {
    if (!document.hidden && !state.operation) {
      try { await refresh(); } catch (error) { reportError(error); }
    }
    queuePoll();
  }, busy ? 1600 : 6000);
}

$('refresh').addEventListener('click', () => {
  if (state.authBlocked) showAuth();
  else refresh().catch(reportError);
});
$('dataset').addEventListener('change', () => {
  state.datasetId = $('dataset').value;
  renderSummary();
});
$('parent-version').addEventListener('change', () => {
  state.parentId = $('parent-version').value;
  state.evidence.clear();
  renderSummary();
  loadJob(selectedTraining()).catch(reportError);
});
$('training-job').addEventListener('change', () => {
  state.trainingId = $('training-job').value;
  renderEvidence();
  loadJob(selectedTraining()).catch(reportError);
});
$('version').addEventListener('change', () => selectVersion($('version').value));
$('job').addEventListener('change', () => {
  state.jobId = $('job').value;
  renderJob();
  loadJob(selectedJob()).catch(reportError);
});
$('review-acknowledgement').addEventListener('change', renderControls);
$('workbook').addEventListener('change', () => {
  state.preview = null;
  showPreview();
  renderControls();
});

$('template').addEventListener('click', () => perform(async () => {
  const response = await request('/template');
  const url = URL.createObjectURL(await response.blob());
  const link = el('a');
  link.href = url;
  link.download = 'S4-演进样本模板.xlsx';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}));

$('import-form').addEventListener('submit', event => {
  event.preventDefault();
  const file = $('workbook').files[0];
  if (!file || $('import').disabled) return;
  perform(async () => {
    const response = await request('/import', {
      method: 'POST', body: file,
      headers: {
        'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'X-Filename': encodeURIComponent(file.name),
      },
    });
    const { dataset } = await response.json();
    if ($('workbook').files[0] !== file) return;
    state.preview = dataset;
    showPreview();
    await refresh();
  });
});

$('save-dataset').addEventListener('click', () => perform(async () => {
  if (state.refreshing) await state.refreshing;
  const dataset = await post('/datasets', { preview_id: state.preview.id });
  state.preview = null;
  state.datasetId = dataset.id;
  $('workbook').value = '';
  showPreview();
  await refresh();
  notice('已保存样本集 ' + dataset.name + '。', 'success');
}));

$('train').addEventListener('click', () => submitJob('train'));
$('build').addEventListener('click', () => submitJob('build'));
$('evaluate').addEventListener('click', () => submitJob('evaluate'));
$('activate').addEventListener('click', () => {
  const version = selectedVersion();
  $('activate-title').textContent = version.activated ? '回滚接口版本' : '启用接口版本';
  $('activate-description').textContent = '将当前生效版本从 ' + state.data.active.id + ' 切换至 ' + version.id + '。';
  $('confirm-activate').textContent = version.activated ? '确认回滚' : '确认启用';
  $('activate-dialog').returnValue = version.id;
  $('activate-dialog').showModal();
});
$('cancel-activate').addEventListener('click', () => $('activate-dialog').close());
$('confirm-activate').addEventListener('click', () => {
  const versionId = $('activate-dialog').returnValue;
  $('activate-dialog').close();
  perform(async () => {
    if (state.refreshing) await state.refreshing;
    const version = await post('/activate', { version_id: versionId });
    await refresh();
    notice('当前生效版本已切换至 ' + version.id + '。', 'success');
  });
});

$('auth-form').addEventListener('submit', event => {
  event.preventDefault();
  state.token = $('auth-token').value.trim();
  $('auth-token').value = '';
  $('auth-dialog').close();
  state.authBlocked = false;
  refresh().catch(reportError);
});

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !state.operation) refresh().catch(reportError);
});

refresh().catch(reportError).finally(queuePoll);
