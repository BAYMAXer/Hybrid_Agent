/* Browser evidence adapters preserve the colleague classic-worker architecture. */
(() => {
'use strict';
const localEffect = (() => {
// Narrow browser equivalents of code_agent/judge_evidence.py::effect_review.
// These receipts establish a local action effect, never a subtask or task result.
const object = value => value && typeof value === 'object' && !Array.isArray(value);
const nodesOf = observation => Array.isArray(observation?.nodes) ? observation.nodes.filter(object) : [];
const interactiveRoles = new Set(['button', 'link', 'checkbox', 'radio', 'switch', 'textbox', 'searchbox', 'combobox',
  'listbox', 'option', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'tab', 'slider', 'spinbutton', 'treeitem']);
const inputRoles = new Set(['textbox', 'searchbox', 'combobox']);
const result = (status, code, reason, evidence = []) => ({method: 'code', source: 'code', code, status, reason, evidence});
const unknown = (code = 'EFFECT_UNPROVEN', reason = '尚无确定性局部动作效果证据。') => result('unknown', code, reason);

function state(node, key) {
  const direct = node?.[key], nested = node?.states?.[key];
  if (direct !== undefined && nested !== undefined && direct !== nested) return undefined;
  const value = direct ?? nested;
  return typeof value === 'boolean' ? value : undefined;
}

function pending(observation) {
  const tab = Array.isArray(observation?.tabs) ? observation.tabs.find(item => object(item) &&
    (item.id ?? item.tab_id) === observation.tab_id) : null;
  return observation?.ready === false || observation?.ready === 'loading' || observation?.tab_status === 'loading' ||
    observation?.tab?.status === 'loading' || tab?.status === 'loading' || tab?.tab_status === 'loading' ||
    observation?.page_readiness?.loading === true || observation?.page_readiness?.status === 'loading' ||
    Array.isArray(observation?.downloads) && observation.downloads.some(item => object(item) && item.state === 'in_progress');
}

function url(value, base) {
  if (typeof value !== 'string' || !value) return null;
  try {
    const parsed = base ? new URL(value, base) : new URL(value);
    return ['http:', 'https:'].includes(parsed.protocol) && !parsed.username && !parsed.password ? parsed.href : null;
  } catch { return null; }
}

function sameDocument(before, after) {
  if (!url(before?.url) || url(before.url) !== url(after?.url)) return false;
  return ['document_token', 'document_id', 'page_id', 'tab_id'].every(key =>
    before[key] === undefined || after[key] === undefined || before[key] === after[key]);
}

function rect(node) {
  const box = node?.rect;
  return object(box) && ['x', 'y', 'width', 'height'].every(key => Number.isFinite(box[key])) &&
    box.width > 0 && box.height > 0 ? box : null;
}

function target(before, action) {
  const allNodes = nodesOf(before), nodes = allNodes.filter(node => interactiveRoles.has(node.role));
  let matches;
  if (action.ref !== undefined) {
    // An observed clickable label/div can have a generic accessibility role.
    // Its exact, single-observation ref still identifies a unique target; only
    // the narrow effect checks below may establish what actually changed.
    matches = allNodes.filter(node => node.ref === action.ref);
  } else if (action.x !== undefined || action.y !== undefined) {
    if (![action.x, action.y].every(Number.isFinite)) return null;
    matches = nodes.filter(node => {
      const box = rect(node);
      return box && node.in_viewport !== false && action.x >= box.x && action.y >= box.y &&
        action.x < box.x + box.width && action.y < box.y + box.height;
    }).sort((left, right) => rect(left).width * rect(left).height - rect(right).width * rect(right).height);
    if (!matches.length) return null;
    const smallest = rect(matches[0]), area = smallest.width * smallest.height;
    // Nested interactive boxes can describe the same control. Crossing boxes or
    // equally small candidates leave the actual GUI target ambiguous.
    if (matches.slice(1).some(node => {
      const other = rect(node);
      return other.width * other.height === area || smallest.x < other.x || smallest.y < other.y ||
        smallest.x + smallest.width > other.x + other.width || smallest.y + smallest.height > other.y + other.height;
    })) return null;
    matches = matches.slice(0, 1);
  } else if (action.type === 'type' && !action.target) {
    matches = nodes.filter(node => inputRoles.has(node.role) && state(node, 'focused') === true);
  } else return null;
  if (matches.length !== 1) return null;
  const match = matches[0];
  return match.hidden === true || state(match, 'disabled') === true || match.sensitive === true ? null : match;
}

function matchingPair(before, after, chosen) {
  if (!chosen || !sameDocument(before, after) || typeof chosen.role !== 'string' || typeof chosen.name !== 'string') return null;
  const oldNodes = nodesOf(before), newNodes = nodesOf(after);
  // The observer caps semantic nodes. Missing candidates cannot establish a
  // unique semantic identity when it explicitly reports omitted controls.
  if (before.node_count > oldNodes.length || after.node_count > newNodes.length) return null;
  const matches = node => node.role === chosen.role && node.name === chosen.name;
  const old = oldNodes.filter(matches), current = newNodes.filter(matches);
  return old.length === 1 && current.length === 1 && current[0].hidden !== true && current[0].sensitive !== true ?
    [old[0], current[0]] : null;
}

function codeActionEffect(before, after, action, execution) {
  action = object(action) ? action : {};
  execution = object(execution) ? execution : {};
  if (execution.executed === false || execution.dispatched === false || ['failed', 'error', 'rejected'].includes(execution.status)) {
    return result('failed', 'EXECUTION_FAILED', '动作未成功派发或执行器明确报告失败。');
  }
  if (pending(after) || ['pending', 'in_progress'].includes(execution.status)) {
    return result('pending', 'EFFECT_PENDING', '页面、下载或执行器仍在处理中，等待实际结果。');
  }
  if (execution.executed === 'unknown' || ['unknown', 'uncertain'].includes(execution.status) ||
      !(execution.executed === true || execution.status === 'executed')) {
    return unknown('DISPATCH_UNCONFIRMED', '执行器尚未确认动作已执行，不能由页面变化推定派发成功。');
  }
  if (!object(before) || !object(after)) return unknown('OBSERVATION_MISSING', '缺少动作前后观察，无法核对局部效果。');
  if (action.observation_id !== undefined && action.observation_id !== before.observation_id ||
      execution.type !== undefined && execution.type !== action.type) {
    return unknown('ACTION_BINDING_MISMATCH', '动作与前置观察或执行回执的绑定不一致。');
  }

  if (action.type === 'navigate') {
    const requested = url(action.url), actual = url(after.url);
    return requested && requested === actual ? result('passed', 'NAVIGATION_MATCHED',
      '实际页面已打开精确目标地址；页面业务结果另行核查。', [actual]) :
      unknown('NAVIGATION_UNCONFIRMED', '尚未观察到精确目标地址，不能推定导航结果。');
  }
  if (action.type === 'scroll') {
    if (!sameDocument(before, after)) return unknown('SCROLL_CONTEXT_CHANGED', '滚动前后页面身份不同，无法归因实际位移。');
    const axes = [['x', action.delta_x], ['y', action.delta_y]].filter(([, delta]) => Number.isFinite(delta) && delta !== 0);
    if (!axes.length) return unknown('SCROLL_UNCONFIRMED', '缺少明确滚动方向。');
    const evidence = [];
    let moved = true;
    for (const [axis, requested] of axes) {
      const old = before.viewport?.[`scroll_${axis}`], current = after.viewport?.[`scroll_${axis}`];
      if (!Number.isFinite(old) || !Number.isFinite(current) || (current - old) * requested <= 0) {
        moved = false; break;
      }
      evidence.push(`scroll_${axis}: ${old} -> ${current}`);
    }
    if (moved) return result('passed', 'SCROLL_MOVED', '页面在请求方向发生实际滚动；目标内容另行核查。', evidence);
    // 内部容器滚动（虚拟列表等）不改变 window 滚动位移：可视节点集合/其矩形
    // 发生实质变化同样证明滚动已生效。否则会在 ITSC 这类内滚页面上被误判为
    // 「未测得位移」，进而把任务拖进重复滚动直至熔断。
    const visible = o => nodesOf(o).filter(node => node.in_viewport !== false && rect(node)).map(node => `${node.role}:${String(node.name||'').slice(0,40)}@${Math.round(rect(node).y)}`);
    const beforeVisible = visible(before), afterVisible = visible(after);
    const changedCount = afterVisible.filter(v => !beforeVisible.includes(v)).length;
    if (changedCount >= 3 || (beforeVisible.length && changedCount / Math.max(1, afterVisible.length) > 0.3))
      return result('passed', 'SCROLL_MOVED_INNER', '内部滚动容器内容已更新（可视元素集合变化）；目标内容另行核查。', [`visible_set_changed: ${changedCount}`]);
    return unknown('SCROLL_UNCONFIRMED', '未测得请求方向的实际滚动位移，需要结合当前页面核查。');
  }

  const chosen = target(before, action);
  if (!chosen) return unknown('TARGET_AMBIGUOUS', '动作前观察未能唯一确定交互目标。');
  if (['click', 'double_click'].includes(action.type) && chosen.role === 'link') {
    const destination = url(chosen.href, before.url), actual = url(after.url);
    if (destination && destination === actual && destination !== url(before.url)) return result('passed', 'LINK_NAVIGATED',
      '点击后已打开目标链接的精确地址；页面内容另行核查。', [actual]);
  }
  const pair = matchingPair(before, after, chosen);
  if (!pair) {
    const afterNodes = nodesOf(after);
    const notTruncated = after.node_count === undefined || after.node_count <= afterNodes.length;
    if (['click', 'double_click'].includes(action.type) && sameDocument(before, after) && notTruncated &&
        !afterNodes.some(node => node.role === chosen.role && node.name === chosen.name)) {
      return result('passed', 'TARGET_DISMISSED', '点击后目标已从页面消失（对话框或弹层关闭）；子任务要求另行核查。',
        [`${chosen.name}: 已消失`]);
    }
    return unknown('TARGET_IDENTITY_UNCONFIRMED', '前后观察没有同页且唯一匹配的目标身份。');
  }
  const [old, current] = pair;
  if (['click', 'double_click'].includes(action.type) && old.role === 'checkbox') {
    const previous = state(old, 'checked'), checked = state(current, 'checked');
    if (typeof previous === 'boolean' && typeof checked === 'boolean' && previous !== checked) {
      return result('passed', 'CHECKBOX_CHANGED', '目标复选框实际勾选状态已改变；子任务要求另行核查。',
        [`${old.name}: checked=${previous} -> ${checked}`]);
    }
  }
  if (action.type === 'select' && ['combobox', 'listbox'].includes(old.role) && typeof action.value === 'string' &&
      typeof old.value === 'string' && old.value !== action.value && current.value === action.value) {
    return result('passed', 'SELECTION_CHANGED', '目标下拉框的实际选中值已变为指定值；不代表表单已提交。',
      [`${old.name}: value=${action.value.slice(0, 160)}`]);
  }
  if (action.type === 'type' && inputRoles.has(old.role) && typeof action.text === 'string' && action.text && !action.submit_key &&
      typeof old.value === 'string' && typeof current.value === 'string' && old.value !== '[REDACTED]' && current.value !== '[REDACTED]' &&
      current.value !== old.value && (current.value === action.text || action.clear !== true && current.value === old.value + action.text)) {
    return result('passed', 'INPUT_CHANGED', '目标输入框实际值包含本次精确输入；提交和子任务完成另行核查。',
      [`${old.name}: value=${current.value.slice(0, 160)}`]);
  }
  return unknown();
}

return codeActionEffect;})();
const predicates = (() => {
// Browser predicates from execution_queue.normalize_verification and
// step_verifier.code_review. Model claims never override a failed predicate.
const object = value => value && typeof value === 'object' && !Array.isArray(value);
const text = value => String(value || '').trim().replace(/\s+/g, ' ').toLowerCase();
const stateNames = new Set(['checked', 'selected', 'expanded', 'disabled', 'focused']);
const checkedRoles = new Set(['checkbox','radio','switch','menuitemcheckbox','menuitemradio']);
// 地址验收与导航守卫（agent-policy.matchesNavigation）保持同一套语义：
// 同源 + 同路径 + query 为目标子集 + hash 路由按段比对（目标为应用根路由 #/ 时，进入任意子路由都算到达）。
// 旧实现用 href 严格相等，SPA 一旦带上默认子路由就永远判不过；反过来只比域名又会把
// 「同站的其它页面」误判成已到达（本次 01dc6ab8 就是被 w3.huawei.com/next/indexa.html 骗过）。
function hashParts(value){
  const raw=String(value||'').replace(/^#/,''),qi=raw.indexOf('?');
  const path=(qi<0?raw:raw.slice(0,qi)).replace(/\/$/,'')||'/';
  return {path,params:new URLSearchParams(qi<0?'':raw.slice(qi+1))};
}
function sameTarget(expected,actual){
  if(expected.origin!==actual.origin)return false;
  if(expected.pathname.replace(/\/$/,'')!==actual.pathname.replace(/\/$/,''))return false;
  if(![...expected.searchParams].every(([key,value])=>actual.searchParams.getAll(key).includes(value)))return false;
  if(!expected.hash)return true;
  const left=hashParts(expected.hash),right=hashParts(actual.hash);
  if(left.path==='/')return true;
  return left.path===right.path&&[...left.params].every(([key,value])=>right.params.getAll(key).includes(value));
}
function observedState(node,key){
  if(key==='selected'&&checkedRoles.has(node.role)){
    // Planners often call a radio choice "selected". The browser's checked
    // property is its actual selection state, never the mere visible label.
    if(typeof node.checked!=='boolean'||typeof node.selected==='boolean'&&node.selected!==node.checked)return undefined;
    return node.checked;
  }
  return node[key];
}

function normalizeVerification(value) {
  if (value === undefined || value === null) return [{kind: 'visual'}];
  if (!Array.isArray(value) || value.length < 1 || value.length > 8) throw new Error('PLAN_FORMAT: verification 需要 1–8 个验收条件');
  return value.map(item => {
    if (!object(item)) throw new Error('PLAN_FORMAT: 验收条件必须是对象');
    const field = {url_equals: 'url', url_host: 'host', text_present: 'text', element_state: 'name', download_complete: 'criterion_id'}[item.kind];
    if (item.kind === 'visual') return {kind: 'visual'};
    if (!field) throw new Error('PLAN_FORMAT: 浏览器支持 visual、url_equals、url_host、text_present、element_state、download_complete；本地文件或桌面条件不可用');
    const operand = item[field] ?? (item.kind !== 'element_state' ? item.value : undefined);
    if (typeof operand !== 'string' || !operand.trim() || operand.length > 1000 ||
        (item.value !== undefined && (item.kind === 'element_state' || typeof item.value !== 'string' || item.value.trim() !== operand.trim()))) {
      throw new Error(`PLAN_FORMAT: ${item.kind} 需要明确且不冲突的 ${field}`);
    }
    const clean = {kind: item.kind, [field]: operand.trim()};
    if (item.kind === 'url_equals') {
      let url; try { url = new URL(clean.url); } catch { /* invalid */ }
      if (!url || !['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('PLAN_FORMAT: url_equals 需要有效 HTTP(S) 地址');
    }
    if (item.kind === 'url_host' && /[/:\s]/.test(clean.host)) throw new Error('PLAN_FORMAT: url_host 只填写域名');
    if (item.kind === 'element_state') {
      if (!object(item.states) || !Object.keys(item.states).length || Object.entries(item.states).some(([name, value]) => !stateNames.has(name) || typeof value !== 'boolean')) throw new Error('PLAN_FORMAT: element_state.states 需要明确布尔状态');
      clean.states = {...item.states};
      if (item.role !== undefined) {
        if (typeof item.role !== 'string' || item.role.length > 80) throw new Error('PLAN_FORMAT: element_state.role 无效');
        clean.role = item.role;
      }
    }
    return clean;
  });
}

// 规划模型两种写法都会出现：{kind:'url_equals',url:'…'} 和 {kind:'url_equals',value:'…'}。
// 只有规范化后的字段会被核验读到，所以这里统一兜一层；否则 value 写法的 url_equals
// 永远「结构化证据不足」，只能交给判定模型，而判定模型一给 failed 整条任务就卡在
// 「步骤未验收」（241ebe2f：7 个步骤 0 验收，下载明明已经完成）。
const PREDICATE_FIELD = {url_equals: 'url', url_host: 'host', text_present: 'text', element_state: 'name', download_complete: 'criterion_id'};
function canonicalPredicate(predicate) {
  if (!object(predicate)) return predicate;
  const field = PREDICATE_FIELD[predicate.kind];
  if (!field || predicate[field] !== undefined) return predicate;
  // element_state 的 value 不当作 name：拿文字当「选中目标」会把存在当选中。
  if (predicate.kind === 'element_state' || typeof predicate.value !== 'string') return predicate;
  return {...predicate, [field]: predicate.value};
}
function codeReview(step, observation) {
  const nodes = (observation?.nodes || []).filter(object);
  const checks = (step.verification || [{kind: 'visual'}]).map(raw => {
    const predicate = canonicalPredicate(raw);
    let status = 'unknown', reason = '需要独立语义核查', evidence = [];
    // 下载完成条件只由 chrome.downloads 回执判定（BrowserAgentDownloads），
    // 页面证据既不能证明也不能否证；这里固定留 unknown，交给下载核验路径。
    if (predicate.kind === 'download_complete') return {kind: 'download_complete', status: 'unknown', reason: '下载完成条件只由浏览器下载回执判定，页面证据不参与。', evidence: []};
    if (['url_equals', 'url_host'].includes(predicate.kind) && observation?.url) {
      try {
        const actual = new URL(observation.url);
        if (predicate.kind === 'url_host') {
          const matches = actual.hostname.toLowerCase() === predicate.host.toLowerCase();
          status = matches ? 'passed' : 'unknown'; reason = matches ? '核对当前页面实际地址' : '当前页面地址与预期不符，交由独立语义核查'; evidence = matches ? [observation.url] : [];
        } else {
          const expected = new URL(predicate.url);
          const matches = sameTarget(expected, actual);
          if (matches) {
            status = 'passed'; reason = '核对当前页面实际地址'; evidence = [observation.url];
          } else if (expected.origin === actual.origin && expected.pathname.replace(/\/$/, '') !== actual.pathname.replace(/\/$/, '')) {
            // 同站不同页面：这是确定性证据，不能交给语义核验去「猜」已到达。
            status = 'failed'; reason = `当前页面路径与目标地址不同（现在是 ${actual.pathname}${actual.hash}），尚未到达子目标要求的页面`;
          } else {
            const hashDiffers = expected.origin === actual.origin && Boolean(expected.hash) && hashParts(expected.hash).path !== '/' && hashParts(expected.hash).path !== hashParts(actual.hash).path;
            status = hashDiffers ? 'failed' : 'unknown';
            reason = hashDiffers ? `当前页面路由与目标地址不同（现在是 ${actual.pathname}${actual.hash}），尚未到达子目标要求的页面` : '当前页面地址与预期不符，交由独立语义核查';
          }
        }
      } catch { /* missing/invalid observation remains unknown */ }
    } else if (predicate.kind === 'text_present') {
      const needle = text(predicate.text);
      const hits = nodes.filter(node => node.hidden !== true && text(node.name).includes(needle));
      const goal = `${step.goal} ${step.expected_evidence}`;
      const selection = /勾选|选中|选择|下拉|复选|\b(?:select|selected|choose|check|checked|uncheck|tick)\b/i.test(goal);
      if (selection) {
        reason = '选择目标必须核对实际 checked/selected 状态，文字存在不证明选中';
        const controls = hits.filter(node => checkedRoles.has(node.role)||node.role==='option');
        if (controls.length === 1) {
          const field = controls[0].role === 'option' ? 'selected' : 'checked';
          const wanted = !/取消|不勾选|\b(?:uncheck|unchecked|untick|unselected)\b/i.test(goal);
          if (typeof controls[0][field] === 'boolean') {
            status = controls[0][field] === wanted ? 'passed' : 'failed';
            evidence = [`${controls[0].name}: ${field}=${controls[0][field]}`];
          }
        }
      } else if (hits.length) {
        status = 'passed'; reason = '当前页面结构包含目标文字'; evidence = hits.slice(0, 3).map(node => node.name);
      } else if (String(observation?.text || '').split('\n').some(line => text(line).includes(needle))) {
        status = 'passed'; reason = '当前页面正文包含目标文字'; evidence = [predicate.text];
      }
    } else if (predicate.kind === 'element_state') {
      const hits = nodes.filter(node => node.name === predicate.name && (!predicate.role || predicate.role === node.role));
      if (hits.length === 1 && Object.keys(predicate.states).every(key => typeof observedState(hits[0],key) === 'boolean')) {
        status = Object.entries(predicate.states).every(([key, value]) => observedState(hits[0],key) === value) ? 'passed' : 'failed';
        reason = '核对唯一匹配控件的实际状态';
        evidence = [JSON.stringify(Object.fromEntries(Object.keys(predicate.states).map(key => [key, observedState(hits[0],key)])))];
      }
    } else if (predicate.kind === 'visual') {
      const downloads = (observation?.downloads || []).filter(d => d.state === 'complete');
      if (downloads.length) {
        status = 'passed';
        reason = '检测到浏览器下载完成回执，视觉验收条件（下载完成）已满足';
        evidence = downloads.map(d => `download: ${d.filename || d.download_id}`);
      }
    }
    return {kind: predicate.kind, status, reason, evidence};
  });
  const status = checks.some(check => check.status === 'failed') ? 'failed' : checks.length && checks.every(check => check.status === 'passed') ? 'passed' : 'unknown';
  return {method: 'code', status, confidence: null, checks, evidence: checks.flatMap(check => check.evidence),
    reason: {passed: '全部结构化验收条件已由当前页面证据核实。', failed: '当前页面证据与明确验收条件不符。', unknown: '结构化证据不足，交由独立语义核查。'}[status]};
}

return {normalizeVerification,codeReview};})();
const StructuredMemory = (() => {
// The runner owns memory and queue progress. Decision summaries are intentions;
// only runner-confirmed outcomes and accepted plan steps become known facts.
const LIMITS = Object.freeze({events: 3, failures: 3, actions: 20, facts: 8, planSteps: 32});
// unconfirmed is used only after independent subtask acceptance; it permits
// moving to that accepted goal's successor without inventing a local success.
const CONTROL = Object.freeze({success: 'CONTINUE', failure: 'RECOVER', pending: 'WAIT', unconfirmed: 'CONTINUE'});
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const boundedText = (value, limit = 500) => {
  if (typeof value !== 'string') return '';
  return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
};
const append = (list, value, limit) => [...list, value].slice(-limit);
const ACTION_FIELDS = Object.freeze({
  click: ['ref', 'target', 'x', 'y'], double_click: ['ref', 'target', 'x', 'y'], hover: ['ref', 'target', 'x', 'y'],
  type: ['ref', 'target', 'x', 'y', 'text', 'clear'], press: ['key'], scroll: ['delta_x', 'delta_y', 'x', 'y'],
  select: ['ref', 'value'], navigate: ['url'], new_tab: ['url'], back: [], forward: [], reload: [], wait: ['ms'],
  switch_tab: ['tab_id'], close_tab: ['tab_id'], finish: ['summary'],
});

function compactAction(value) {
  if (!object(value) || typeof value.type !== 'string') return null;
  const action = {type: boundedText(value.type, 40)};
  const fields = Object.hasOwn(ACTION_FIELDS, value.type) ? ACTION_FIELDS[value.type] : [];
  for (const key of fields) {
    if (typeof value[key] === 'string') action[key] = boundedText(value[key], key === 'url' ? 600 : 300);
    else if (typeof value[key] === 'boolean' || typeof value[key] === 'number' && Number.isFinite(value[key])) action[key] = value[key];
  }
  if (typeof value.text === 'string' && value.type === 'type' && value.text.length > 300) {
    action.text_truncated = true;
    action.text_length = value.text.length;
  }
  return action;
}

function compactOutcome(record, diagnostic = false) {
  const value = object(record) ? record : {};
  const signal = diagnostic ? 'failure' : Object.hasOwn(CONTROL, value.signal) ? value.signal : 'pending';
  const outcome = {
    kind: diagnostic ? 'diagnostic' : 'action_outcome',
    step: Number.isInteger(value.step) && value.step >= 0 ? value.step : null,
    subtask_id: boundedText(value.subtask_id, 100),
    action: compactAction(value.action),
    summary: boundedText(value.summary, 300),
    expected_effect: boundedText(value.expected_effect, 500),
    executed: diagnostic ? false : typeof value.executed === 'boolean' ? value.executed : 'unknown',
    signal,
    reason: boundedText(value.reason || value.validation_error || value.error?.message || value.error, 600),
  };
  if (typeof value.observation_id === 'string') outcome.observation_id = boundedText(value.observation_id, 120);
  if (typeof value.effect_status === 'string') outcome.effect_status = boundedText(value.effect_status, 40);
  if (diagnostic && typeof value.stage === 'string') outcome.stage = boundedText(value.stage, 60);
  return outcome;
}

class StructuredMemory {
  constructor(taskText) {
    this.task_state = {goal: boundedText(taskText, 6000), current_subgoal: '', current_subtask_id: '', completed: [], pending: []};
    this.recent_events = [];
    this.known_facts = {confirmed_outcomes: [], accepted_subtasks: []};
    this.failure_memory = [];
    this.action_history = [];
    this.latest_outcome = null;
    this.control = {expected_effect: '', observed_effect: '', action_status: '', control_state: 'CONTINUE'};
  }

  // Never infer completion from an action result, index, summary, or model patch.
  // The caller supplies the system-owned plan after independent acceptance.
  syncPlan(plan) {
    if (!object(plan) || !Array.isArray(plan.steps)) return;
    const steps = plan.steps.filter(object).slice(0, LIMITS.planSteps);
    const describe = step => ({id: boundedText(step.id, 100), goal: boundedText(step.goal, 300)});
    const completed = steps.filter(step => step.status === 'completed');
    this.task_state.completed = completed.map(describe);
    this.task_state.pending = steps.filter(step => step.status !== 'completed').map(describe);
    const current = Number.isInteger(plan.current_index) ? steps[plan.current_index] : steps.find(step => step.status === 'running');
    this.task_state.current_subgoal = current?.status !== 'completed' ? boundedText(current?.goal, 600) : '';
    this.task_state.current_subtask_id = current?.status !== 'completed' ? boundedText(current?.id, 100) : '';
    this.known_facts.accepted_subtasks = completed.map(step => ({...describe(step),
      ...(typeof step.review?.reason === 'string' ? {reason: boundedText(step.review.reason, 300)} : {}),
      ...(typeof step.observation_id === 'string' ? {observation_id: boundedText(step.observation_id, 120)} : {}),
    }));
  }

  recordOutcome(record) {
    const outcome = compactOutcome(record);
    this.action_history = append(this.action_history, outcome, LIMITS.actions);
    this._record(outcome);
    if (outcome.signal === 'success') {
      // Store the review result, never promote the decision summary or expected
      // effect to an observed fact. An accepted finish may have executed:false.
      const fact = {step: outcome.step, subtask_id: outcome.subtask_id, reason: outcome.reason,
        ...(outcome.observation_id ? {observation_id: outcome.observation_id} : {})};
      this.known_facts.confirmed_outcomes = append(this.known_facts.confirmed_outcomes, fact, LIMITS.facts);
    }
  }

  recordDiagnostic(record) {
    // Validation failures reach the next decision without claiming dispatch.
    this._record(compactOutcome(record, true));
  }

  _record(outcome) {
    this.latest_outcome = outcome;
    this.recent_events = append(this.recent_events, outcome, LIMITS.events);
    if (outcome.signal === 'failure') this.failure_memory = append(this.failure_memory, outcome, LIMITS.failures);
    this.control = {expected_effect: outcome.expected_effect, observed_effect: outcome.reason,
      action_status: outcome.signal, control_state: CONTROL[outcome.signal]};
  }

  snapshot(plan) {
    if (plan !== undefined) this.syncPlan(plan);
    return structuredClone({task_state: this.task_state, recent_events: this.recent_events, known_facts: this.known_facts,
      failure_memory: this.failure_memory, action_history: this.action_history, latest_outcome: this.latest_outcome, control: this.control});
  }
}

return StructuredMemory;})();
const StepProgress = (() => {
const FRAMEWORK={explorationAllowance:2,noProgressLimit:4,repeatLimit:3};
const controls = observation => {
  const values = new Map();
  for (const node of observation?.nodes || []) {
    if (!['textbox', 'searchbox', 'combobox', 'spinbutton', 'checkbox', 'radio'].includes(node.role)) continue;
    const key = JSON.stringify([node.role, node.name]);
    values.set(key, values.has(key) ? null : {value: node.value, checked: node.checked, selected: node.selected});
  }
  return values;
};
function evidenceKey(observation) {
  return JSON.stringify({url: observation?.url, text: observation?.text,
    nodes: (observation?.nodes || []).map(({ref, rect, ...node}) => node), downloads: observation?.downloads});
}
class StepProgress {
  constructor() { this.step = null; }
  fresh(value) {
    const key = JSON.stringify(value);
    if (this.seen.has(key)) return false;
    this.seen.add(key); return true;
  }
  observe(step, before, after, action, review) {
    if (this.step !== step.id) {
      this.step = step.id; this.idle = 0; this.explorations = 0; this.seen = new Set(); this.repeat = 0; this.lastAction = '';
      this.fresh(['url', before.url]);
      for (const [key, value] of controls(before)) this.fresh(['control', key, value]);
      for (const item of before.downloads || []) if (item.state === 'complete') this.fresh(['download', item.id]);
    }
    if (after.downloads?.some(item => item.state === 'in_progress')) return {status: 'waiting', idle_decisions: this.idle};
    let progress = false;
    const old = controls(before);
    for (const [key, value] of controls(after)) {
      if (value && old.get(key) && JSON.stringify(value) !== JSON.stringify(old.get(key)) &&
          (action.type !== 'type' || String(value.value || '').includes(action.text)) && this.fresh(['control', key, value])) progress = true;
    }
    for (const item of after.downloads || []) if (item.state === 'complete' && this.fresh(['download', item.id])) progress = true;
    const novel = after.url !== before.url && this.fresh(['url', after.url]);
    const changed = evidenceKey(before) !== evidenceKey(after);
    if ((novel || changed && (action.type === 'scroll' || review.status === 'passed')) &&
        this.explorations < FRAMEWORK.explorationAllowance && this.fresh(['explore', evidenceKey(after)])) {
      this.explorations++; progress = true;
    }
    this.idle = progress ? 0 : this.idle + 1;
    const target = before.nodes?.find(node => node.ref === action.ref);
    const {observation_id, ref, ...fields} = action;
    const key = JSON.stringify([fields, target?.role, target?.name, before.url]);
    this.repeat = progress ? 0 : key === this.lastAction ? this.repeat + 1 : 1;
    this.lastAction = key;
    return {status: this.idle >= FRAMEWORK.noProgressLimit || this.repeat >= FRAMEWORK.repeatLimit ? 'stalled' : 'watching', idle_decisions: this.idle,
      reason: progress ? '观察到新的页面证据，仍需核查当前子任务。' : '当前子任务没有新的可核实进展。'};
  }
}

return StepProgress;})();
globalThis.BrowserAgentEvidence={localEffect,...predicates,StructuredMemory,StepProgress};
})();
