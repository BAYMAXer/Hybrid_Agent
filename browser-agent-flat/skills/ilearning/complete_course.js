/* iLearning 课程自动完成（脚本型 Skill，由 osworld_agent/skills/ilearning 三个文件接入）。
 * script 是完整的 async (page) => {...}，用 Playwright page 垫片执行。写死的 Qwen 答题请求由框架转发到决策模型。 */
globalThis.__skillScripts = globalThis.__skillScripts || {};
globalThis.__skillScripts['ilearning'] = {
  meta: {
    name: 'iLearning 课程自动完成',
    description: '在当前 iLearning 课程页只做「课程页内就能作答」的测验/小考/问卷，并消费视频、文档、文字章节，验证目录完成标记。需要点「开始考试/进入考试」跳到独立答题页的正式考试一律不参加（只记录、留给人工）。仅当用户明确要求「学完/刷完/刷课/完成这门课/完成本课/上完/完成整门课/全部章节」时选用；「报名」「进入学习页」「查看课程」等部分要求不适用本技能，按普通网页任务执行。',
    trigger: {
      // 收窄：课程/学习/培训这类宽词不再触发（否则「报名+进学习页」会被自动刷完整门课，
      // 语义远超用户要求）。只有明确的整课完成意图才匹配。
      taskKeywords: /(?:学完|刷完|刷课|完成这门课|完成本课|上完|完成整门课|完成全部课程|完成所有章节|自动完成这门课|把这门课学完|挂完)/i,
      urlPattern: /ilearning|elearning/i,
    },
    schema: { type: 'object', additionalProperties: false },
  },
  script: async (page) => {

  const courseUrl = page.url();
  const log = [];
  const say = (m) => { log.push(m); console.log(m); };

  // 职责边界：只做课程页里能直接作答的测验/小考/问卷。
  // 需要点「开始考试/继续考试/进入考试」跳到独立答题页的正式考试一律不参加——
  // 考试次数有限、可能有监考，提交不可逆，交给我们做风险远大于收益。
  const EXAM_ENTRY = /开始考试|继续考试|进入考试|重新考试/;
  const EXAM_PAGE_URL = /(?:^|\/)(?:exams?|iexam|assessment)(?:[-/?#]|$)/i;

  // ---------------- 页面内 JS 片段（对应 ilearning/scripts/*.js） ----------------

  const CATALOG_JS = `
(() => {
  const norm = (s) => (s ?? '').replace(/\\s+/g, ' ').trim();
  const treeNodes = [...document.querySelectorAll('.catalog-tree-list .tree-node')];
  if (treeNodes.length > 0) {
    const base = treeNodes.map((node, index) => {
      const content = node.querySelector(':scope > .tree-node-content') || node.querySelector('.tree-node-content');
      const textEl = content ? (content.querySelector('.text') || content.querySelector('p')) : null;
      const title = norm(textEl?.textContent || content?.textContent || '').slice(0, 200);
      const completed = Boolean(content && content.querySelector('.anticon-check-circle, [aria-label="check-circle"], [aria-label*="check" i], [class*="complete" i], [class*="done" i], [class*="success" i], [class*="finish" i], [class*="viewed" i], [data-status="done"], [data-status="completed"], [data-completed="true"]'));
      const use = content?.querySelector('.header-icon use') || content?.querySelector('use');
      const iconHref = norm(use?.getAttribute('href') || use?.getAttribute('xlink:href'));
      let kind = 'unknown';
      if (/video|play|film|tv|media/i.test(iconHref)) kind = 'video';
      else if (/ppt|slide|doc|pdf|file|book|read|article|word/i.test(iconHref)) kind = 'document';
      else if (/quiz|exam|test|question|homework|survey/i.test(iconHref)) kind = 'quiz';
      if (kind === 'unknown') {
        const t = title;
        if (/考试|测验|测试|练习|考核|exam|quiz|test/i.test(t)) kind = 'quiz';
        else if (/课件|文档|讲义|资料|pdf|ppt|材料|课程材料/i.test(t)) kind = 'document';
        else if (/视频|video/i.test(t)) kind = 'video';
      }
      let level = 1;
      let p = node.parentElement;
      while (p && p !== document.body) {
        if (p.classList && p.classList.contains('tree-node')) level++;
        p = p.parentElement;
      }
      const childrenEl = node.querySelector(':scope > .tree-node-children');
      const hasChildren = Boolean(childrenEl && childrenEl.querySelector('.tree-node'));
      const expanded = Boolean(childrenEl && childrenEl.classList.contains('is-expanded'));
      return { index, title, href: undefined, level, completed, hasChildren, expanded, kind };
    });
    const items = base.map((b, index) => {
      let parentIndex = -1;
      for (let i = index - 1; i >= 0; i--) {
        if (base[i].hasChildren && base[i].level < b.level) { parentIndex = i; break; }
      }
      return {
        index: b.index, title: b.title, href: b.href, level: b.level,
        completed: b.completed, confidence: b.completed ? 'high' : 'none',
        evidence: b.completed ? ['anticon-check-circle green check'] : [],
        hasChildren: b.hasChildren, expanded: b.expanded, parentIndex, kind: b.kind
      };
    });
    return { url: location.href, rootDescription: 'iLearning .catalog-tree-list', total: items.length,
             completedCount: items.filter((x) => x.completed).length, items };
  }
  return { url: location.href, total: 0, completedCount: 0, items: [] };
})()`;

  const INSPECTOR_JS = `
(() => {
  const norm = (s) => (s ?? '').replace(/\\s+/g, ' ').trim();
  const contentArea = document.querySelector('.contentArea') || document.querySelector('.learn-content-main') ||
    document.querySelector('.center-content') || document.body;
  const body = norm(contentArea.innerText).slice(0, 20000);
  const signals = [];
  const selectors = ['[aria-label*="complete" i]', '[aria-label*="done" i]', '[aria-label*="check" i]',
    '[data-status]', '[data-completed]', '[class*="complete" i]', '[class*="success" i]',
    'svg[aria-label]', 'svg title', '[role="img"]'];
  for (const el of Array.from(contentArea.querySelectorAll(selectors.join(','))).slice(0, 100)) {
    const aria = norm(el.getAttribute('aria-label'));
    const state = norm(el.getAttribute('data-status') ?? el.getAttribute('data-completed'));
    const cls = norm(el.getAttribute('class'));
    const text = norm(el.textContent).slice(0, 200);
    const value = [aria, state, cls, text].filter(Boolean).join(' | ');
    const source = el.closest('svg') ? 'svg' : aria ? 'aria' : 'dom';
    const explicit = /complete(?:d)?|done|passed|success|finished|viewed/i.test(aria + ' ' + state + ' ' + cls);
    if (value) signals.push({ source, value, explicit });
    const style = getComputedStyle(el);
    if (/check|tick|done|complete|success/i.test(value)) {
      signals.push({ source: 'style', value: value + ' color:' + style.color + ' background:' + style.backgroundColor, explicit: false });
    }
  }
  const hasVideo = Boolean(contentArea.querySelector('video'));
  const hasDoc = Boolean(contentArea.querySelector('iframe[src*="pdf" i], embed[type="application/pdf"], [class*="ppt" i], [class*="slide" i], [class*="pdf" i], [class*="document" i], [class*="office"]'));
  const quizInputs = [...contentArea.querySelectorAll('input[type="radio"], input[type="checkbox"]')]
    .filter((el) => !el.closest('[class*="vjs-"], [class*="player"], [class*="setting"], [class*="track-setting"], video, [role="switch"], [class*="switch"]'));
  const quizText = /单选题|多选题|判断题|选择题|提交答案|下一题|答题卡|得分|题目|单选|多选|选项|knowledge check|assessment question|\\bquestion\\b|answer|option|submit/i.test(body);
  const quizContainer = contentArea.querySelector('[class*="quiz" i], [class*="question" i], [class*="homework" i], [class*="exam" i], [class*="test" i]');
  const quiz = Boolean(quizContainer) || quizText || quizInputs.length > 0;
  // 课程页内的小测是 .choice-type / 单选框；正式考试页面结构完全不同（.vnext / 答题卡），
  // 判定不能只看「正文出现考试二字」，否则课程介绍里的「考试」也会误判。
  const hasChoice = Boolean(contentArea.querySelector('.choice-type')) || quizInputs.length > 0;
  const examEntry = [...contentArea.querySelectorAll('button, a, [role="button"], .btn, [class*="btn"]')]
    .some((el) => /开始考试|继续考试|进入考试|重新考试/.test(norm(el.textContent || '')));
  const examText = /正式考试|认证考试|闭卷考试|监考|proctored|考试时长|交卷/i.test(body);
  const exam = examEntry || (examText && !hasChoice);
  const pageBody = norm(document.body.innerText).slice(0, 20000);
  const login = /sign in|log in|username|password/i.test(pageBody) && Boolean(document.querySelector('input[type="password"]'));
  const captcha = /captcha|verify you are human|recaptcha|验证码/i.test(pageBody) || Boolean(document.querySelector('iframe[src*="captcha" i]'));
  const article = body.length > 150;
  return { body, signals, hasVideo, hasDoc, quiz, exam, examEntry, hasChoice, login, captcha, article };
})()`;

  const QUIZ_EXTRACT = `
(() => {
  const area = document.querySelector('.contentArea') || document.body;
  const norm = (s) => (s ?? '').replace(/\\s+/g, ' ').trim();
  const containers = [...area.querySelectorAll('.choice-type')].map((el) => el.parentElement);
  return containers.map((q, i) => {
    const typeEl = q.querySelector('.subject-type');
    const typeText = norm(typeEl ? typeEl.textContent : '');
    const type = (typeText.includes('多选') || q.querySelector('input[type="checkbox"]')) ? 'multiple' : 'single';
    const stemEl = q.querySelector('.subject-title');
    const stem = norm(stemEl ? stemEl.textContent : '');
    const options = [...q.querySelectorAll('.choice-option')].map((opt, j) => {
      const labelEl = opt.querySelector('.option-label');
      return { label: String.fromCharCode(65 + j), text: norm(labelEl ? labelEl.textContent : '') };
    });
    return { index: i, type, stem, options };
  }).filter((q) => q.stem && q.options.length > 0);
})()`;

  const QUIZ_ANSWER = `
(answers) => {
  const containers = [...document.querySelectorAll('.choice-type')].map((el) => el.parentElement);
  const results = [];
  for (const ans of answers || []) {
    const q = containers[ans.index];
    if (!q) { results.push({ index: ans.index, ok: false, reason: 'missing' }); continue; }
    const opts = [...q.querySelectorAll('.choice-option')];
    let clicked = 0;
    for (const choice of ans.choices || []) {
      const idx = choice.charCodeAt(0) - 65;
      const opt = opts[idx];
      if (!opt) continue;
      const label = opt.querySelector('.option-label');
      const input = opt.querySelector('input[type="radio"], input[type="checkbox"]');
      const target = label || input;
      if (target) { target.click(); clicked++; }
    }
    results.push({ index: ans.index, ok: clicked > 0, clicked });
  }
  return results;
}`;

  // 正式考试入口探测（硬闸）：课程页里出现「开始考试/继续考试/进入考试/重新考试」，
  // 就是要跳去独立答题页，一律不点。目录树里的同名文案要排除（有的章节标题就叫「考试」），
  // 播放器控件也排除（里面有「继续」字样）。
  const EXAM_ENTRY_JS = `(() => {
  const norm = (s) => (s ?? '').replace(/\\s+/g, ' ').trim();
  const catalog = document.querySelector('.catalog-tree-list');
  const els = [...document.querySelectorAll('button, a, [role="button"], .btn, [class*="btn"]')];
  for (const el of els) {
    if (catalog && catalog.contains(el)) continue;
    if (el.closest('video, [class*="player"], [class*="vjs"]')) continue;
    const t = norm(el.textContent || '');
    if (/开始考试|继续考试|进入考试|重新考试/.test(t)) return { found: true, text: t.slice(0, 40) };
  }
  return { found: false };
})()`;

  // 按可见文字真实点击：垫片的 locator.click() 是 el.click()，如果选中的是外层容器
  // （[class*="btn"] 常常先命中包裹层）就不会触发任何处理。这里直接在页面里找**文字最短、
  // 层级最深**的候选元素，派发完整指针序列（pointerdown→mousedown→pointerup→mouseup→click），
  // 再把点到的元素信息带回来，方便诊断"到底点到了什么"。
  const CLICK_BY_TEXT_JS = `
(pattern) => {
  const re = new RegExp(pattern);
  const norm = (s) => (s ?? '').replace(/\\s+/g, ' ').trim();
  const sel = 'button, a, [role="button"], [role="link"], input[type="button"], input[type="submit"], [class*="btn"], [class*="button"]';
  const all = [...document.querySelectorAll(sel)];
  const cand = [];
  for (const el of all) {
    const own = norm(el.textContent || el.value || '');
    if (!re.test(own)) continue;
    const rc = el.getBoundingClientRect();
    if (!(rc.width > 0 && rc.height > 0)) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) === 0) continue;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
    cand.push({ el, rc, len: own.length });
  }
  if (!cand.length) return { ok: false, reason: 'not-found' };
  // 文字越短越像"按钮本体"（容器会把整块内容都算进 textContent）
  cand.sort((a, b) => a.len - b.len);
  const pick = cand[0];
  const el = pick.el, rc = pick.rc;
  el.scrollIntoView({ block: 'center', inline: 'center' });
  const x = rc.left + rc.width / 2, y = rc.top + rc.height / 2;
  const base = { bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y, button: 0, buttons: 1 };
  for (const type of ['pointerover', 'pointerenter', 'pointerdown', 'mousedown', 'pointerup', 'mouseup']) {
    try { el.dispatchEvent(new (type.startsWith('pointer') ? PointerEvent : MouseEvent)(type, base)); } catch (e) {}
  }
  try { el.dispatchEvent(new MouseEvent('click', { ...base, buttons: 0 })); } catch (e) {}
  if (el.tagName !== 'A' && typeof el.click === 'function') { try { el.click(); } catch (e) {} }
  return { ok: true, tag: el.tagName, cls: String(el.className || '').slice(0, 60), text: norm(el.textContent || '').slice(0, 24),
    w: Math.round(rc.width), h: Math.round(rc.height), candidates: cand.length };
}`;

  // 点击后平台常弹一个 toast（部门不匹配 / 不在开放范围 / 需要选班级），抓到能直接解释"为什么没反应"。
  const TOAST_JS = `
(() => {
  const sels = ['[role="alert"]', '.ant-message-notice-content', '.ant-notification-notice', '[class*="toast"]', '[class*="message-tip"]', '[class*="tip-content"]'];
  for (const s of sels) {
    for (const el of document.querySelectorAll(s)) {
      const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
      if (t && el.getBoundingClientRect().width > 0) return t.slice(0, 180);
    }
  }
  return '';
})()`;


  // ---------------- 课件块扫描（iLearning 小节 = 多个纵向课件块） ----------------
  // 一个小节常含多个 li.courseware-wrapper：富文本 + 文档/PPT（翻页预览）+ 一个或多个视频，
  // 全部消费完小节才算通过；后面的块要滚动到视口才懒加载渲染（图文模式下 video-graphic 不出现）。
  const BLOCKS_JS = `
(() => {
  const norm = (s) => (s ?? '').replace(/\\s+/g, ' ').trim();
  const root = document.querySelector('#innerContent.learn-content-main-overflow')
    || document.querySelector('.learn-content-main-overflow')
    || document.querySelector('.contentArea');
  if (!root) return { blocks: [] };
  const lis = [...root.querySelectorAll('li.courseware-wrapper')];
  const blocks = lis.map((li, idx) => {
    const title = norm(li.querySelector('.content-displayName')?.textContent || '');
    const text = norm(li.textContent || '').slice(0, 500);
    const hasQuiz = !!li.querySelector('.choice-type') || /单选题|多选题|判断题|提交答案/.test(text);
    const hasVideo = !!li.querySelector('video');
    const hasDoc = !!li.querySelector('.preview-document, .document-content');
    const hasText = !!li.querySelector('.content-style-html, .course-graphic-inner, .course-edm-inner');
    const type = hasQuiz ? 'quiz' : hasVideo ? 'video' : hasDoc ? 'document' : hasText ? 'text' : 'unknown';
    return { id: li.id || ('idx-' + idx), index: idx, title, type };
  });
  return { total: blocks.length, blocks };
})()`;

  const SCROLL_BLOCK_JS = `
  (index) => {
  const root = document.querySelector('#innerContent.learn-content-main-overflow')
    || document.querySelector('.learn-content-main-overflow');
  if (!root) return false;
  const lis = [...root.querySelectorAll('li.courseware-wrapper')];
  const li = lis[index];
  if (!li) return false;
  li.scrollIntoView({ block: 'center' });
  return true;
}`;

  // ---------------- Qwen 答题服务 ----------------
  // 与决策模型（model-client.js defaults().decision）同一套调用方式：
  // apigw 网关 exact 路径（不拼 /chat/completions 后缀）+ 网关鉴权头，无 Bearer。
  // 关闭 thinking，避免输出 <think> 噪声（下方仍保留剥离逻辑作双保险）。
  const QWEN = {
    endpoint: 'https://apigw-dgg-b0.huawei.com/api/GUIagent/Qwen27Bnew',
    // 模型名大小写必须精确（qwen3.6-27b 会被网关 404 拒绝）。
    model: 'Qwen3.6-27B',
    headers: {
      'X-HW-APPKEY': 'QgPFBtBtU88m2dzBSfZglg==',
      'X-HW-ID': 'S00000000000000000000000000002638',
      'Content-Type': 'application/json',
    },
  };

  // ---------------- 运行参数（对应 types.py RunOptions） ----------------
  const MAX_TEXT_SCROLLS = 30;
  const MAX_DOC_PAGES = 200;
  const VIDEO_TIMEOUT_MS = 4 * 60 * 60 * 1000;
  const PLAYBACK_RATE = 16;
  const SEEK_MARGIN = 8;
  const MAX_PASSES = 500;

  const sleep = (ms) => page.waitForTimeout(ms);
  const key = (x) => `${x.index}::${x.title}`;

  // ---------------- 目录（对应 catalog.py） ----------------
  async function waitForCatalog(timeoutMs = 30000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const c = await page.locator('.catalog-tree-list .tree-node, [role="treeitem"], [class*="chapter-item"]').count();
      if (c > 0) return true;
      await sleep(500);
    }
    return false;
  }
  async function extractCatalog() { return await page.evaluate(CATALOG_JS); }

  // ---------------- 内容判定（对应 inspector.py + completion.py） ----------------
  async function inspectPage() {
    const raw = await page.evaluate(INSPECTOR_JS);
    let stopReason = null;
    // 课程页内可作答的选择题（.choice-type / 单选框）优先按 quiz 处理，绝不当考试跳过。
    const formalExam = Boolean(raw.exam) && !raw.hasChoice;
    if (raw.login) stopReason = 'login';
    else if (raw.captcha) stopReason = 'captcha';
    else if (formalExam) stopReason = 'exam';
    else if (raw.quiz) stopReason = 'quiz';
    let kind = 'unknown';
    if (formalExam) kind = 'exam';
    else if (raw.quiz) kind = 'quiz';
    else if (raw.hasVideo) kind = 'video';
    else if (raw.hasDoc) kind = 'document';
    else if (raw.article) kind = 'text';
    if (kind === 'unknown' && !stopReason) stopReason = 'unknown';

    const DONE = /(?:^|[\s_-])(completed?|done|passed|success|finished|viewed)(?:$|[\s_-])/i;
    const CHECK = /(?:checked?|tick|done|completed?|success)/i;
    const GREEN = /(?:rgb\(\s*(?:0|[1-9]\d?|1[01]\d|12[0-8])\s*,\s*(?:9\d|1\d\d|2[0-5]\d)\s*,\s*(?:0|[1-9]\d?|1\d\d)\s*\)|green)/i;
    let explicit = false, semanticCheck = false, greenCheck = false;
    for (const sig of raw.signals || []) {
      const value = (sig.value || '').trim();
      const src = sig.source || '';
      if (sig.explicit && DONE.test(value)) explicit = true;
      if (['svg', 'aria', 'dom'].includes(src) && CHECK.test(value)) semanticCheck = true;
      if (src === 'style' && GREEN.test(value) && CHECK.test(value)) greenCheck = true;
    }
    const complete = explicit || greenCheck || (semanticCheck && (raw.signals || []).some((s) => s.explicit));
    return { kind, stopReason, completion: { complete } };
  }

  // ---------------- 内容消费（对应 consume.py） ----------------
  // iLearning 一个小节常含多个视频：多个 <video> 元素，或单个 <video> 播完自动换源（播放列表）。
  // 只播到第一段 ended 就返回会让小节永远拿不到绿勾，还会触发无意义的 1x 整段重播。
  // ended 后再观察一段时间：src / 时长变化或播放位置回落都视为切到下一段，继续播；
  // 观察窗内静止不前，这个元素才算播完。
  const PLAYLIST_SETTLE_MS = 8000;   // ended 后等待自动换源的最长观察窗
  const MAX_PLAYLIST_SEGMENTS = 60;  // 单元素分段上限（防异常换源死循环）

  async function videoProbe(v, rate) {
    try {
      return await v.evaluate((el, r) => {
        const x = el;
        if (x.playbackRate !== r) x.playbackRate = r;
        return { ended: x.ended, cur: x.currentTime, dur: x.duration, paused: x.paused, src: String(x.currentSrc || x.src || '') };
      }, rate);
    } catch (e) { return null; }
  }

  async function playOneVideo(v, rate, margin) {
    await v.scrollIntoViewIfNeeded();
    let segments = 1;
    const startSegment = async () => {
      try {
        await v.evaluate((el, o) => {
          const x = el;
          if (o.margin > 0 && Number.isFinite(x.duration) && x.duration > o.margin + 5) {
            x.currentTime = Math.max(0, x.duration - o.margin);
          } else if (o.margin === 0) {
            x.currentTime = 0;  // 1x 重播：从头开始（否则视频已 ended，重播不会真的播放）
          }
          x.playbackRate = o.rate;
          x.play();
        }, { rate, margin });
      } catch (e) {}
    };
    const resumeSegment = async () => {
      try { await v.evaluate((el, r) => { const x = el; if (x.playbackRate !== r) x.playbackRate = r; x.play().catch(() => {}); }, rate); } catch (e) {}
    };
    await startSegment();
    const deadline = Date.now() + VIDEO_TIMEOUT_MS;
    while (Date.now() < deadline) {
      const state = await videoProbe(v, rate);
      if (!state) { await sleep(2000); continue; }
      const dur = state.dur || 0, cur = state.cur || 0;
      const finished = state.ended || (dur > 0 && state.paused && cur >= dur - 1.5);
      if (!finished) {
        if (state.paused) await resumeSegment();
        await sleep(3000);
        continue;
      }
      if (segments >= MAX_PLAYLIST_SEGMENTS) { say(`[playlist] 分段达上限（${segments}），按播完处理`); return segments; }
      // 本段播完 ≠ 小节播完：观察是否自动换源到下一段视频
      let advanced = false;
      const settleEnd = Date.now() + PLAYLIST_SETTLE_MS;
      while (Date.now() < settleEnd) {
        await sleep(1000);
        const probe = await videoProbe(v, rate);
        if (!probe) continue;
        const nextDur = probe.dur || 0, nextCur = probe.cur || 0;
        const srcChanged = !!probe.src && !!state.src && probe.src !== state.src;
        const durationChanged = Math.abs(nextDur - dur) > 1;
        const positionReset = !probe.ended && !probe.paused && (nextCur < 2 || nextCur + 5 < cur);
        if (srcChanged || durationChanged || positionReset) {
          advanced = true;
          segments++;
          say(`[playlist] 检测到第 ${segments} 段视频，继续播放`);
          await startSegment();
          break;
        }
      }
      if (!advanced) return segments;
    }
    throw new Error('Video playback timed out');
  }

  // 视频消费。blockIndex 指定时只播该课件块内的视频（多视频小节按块各播各的，
  // 避免全页扫描把已消费的块再播一遍）；无 blockIndex 时全页（旧页面兼容）。
  async function consumeVideo(rate, margin, blockIndex) {
    const scope = blockIndex !== undefined
      ? page.locator('li.courseware-wrapper').nth(blockIndex)
      : page.locator('body');
    const videos = scope.locator('video');
    const count = await videos.count();
    if (count === 0) throw new Error('No video found');
    let segments = 0;
    for (let i = 0; i < count; i++) segments += await playOneVideo(videos.nth(i), rate, margin);
    say(`[video] 块${blockIndex !== undefined ? '#' + blockIndex + ' ' : ''}${count} 个视频元素 / 共播 ${segments} 段`);
    return { elements: count, segments };
  }

  async function consumeVideoIfAny(rate, margin) {
    try {
      const count = await page.locator('video').count();
      if (count > 0) return await consumeVideo(rate, margin);
    } catch (_) {}
    return null;
  }

  // 文档/PPT 课件块消费：限定在指定课件块内翻页/滚动，不误碰其他块的控件。
  // blockIndex 为空时保持全页兼容（老课程页面）。
  async function consumeDocument(blockIndex) {
    const scope = blockIndex !== undefined
      ? page.locator('li.courseware-wrapper').nth(blockIndex)
      : page.locator('body');
    const scrollers = scope.locator('.document-content');
    if ((await scrollers.count()) > 0) {
      const n = await scrollers.count();
      for (let i = 0; i < n; i++) {
        const el = scrollers.nth(i);
        const dims = await el.evaluate((e) => ({ sh: e.scrollHeight, ch: e.clientHeight }));
        const sh = dims.sh || 0, ch = Math.max(1, dims.ch || 600);
        for (let top = 0, steps = 0; top < sh && steps < MAX_DOC_PAGES; top += ch, steps++) {
          await el.evaluate((e, t) => { e.scrollTop = t; }, top);
          await sleep(250);
        }
        await el.evaluate((e) => { e.scrollTop = e.scrollHeight; });
        await sleep(800);
      }
      return;
    }
    const pager = scope.locator('.ep-icon-caret-right');
    if ((await pager.count()) > 0) {
      for (let i = 0; i < MAX_DOC_PAGES; i++) {
        const nxt = pager.first;
        const cls = (await nxt.getAttribute('class')) || '';
        if (cls.includes('disabled')) break;
        try { await nxt.clickWithForce(); } catch (e) {}
        await sleep(800);
      }
      return;
    }
    for (let i = 0; i < MAX_DOC_PAGES; i++) {
      const nxt = scope.locator('button, a, [class*="next"], [aria-label*="next" i], [aria-label*="下一页"]')
        .filter({ hasText: /next|下一页|下一张|继续/i }).first;
      if ((await nxt.count()) === 0) return;
      if (!(await nxt.isVisible())) return;
      if (await nxt.isDisabled()) return;
      await nxt.click();
      await sleep(700);
    }
  }

  async function consumeText() {
    for (let i = 0; i < MAX_TEXT_SCROLLS; i++) {
      const r = await page.evaluate(() => {
        // 优先已知容器，否则找 scrollHeight > clientHeight 且内容最多的元素
        let el = null;
        for (const sel of ['.contentArea', '.learn-content-main', '.center-content', '.content', '.document-content', '.learn-content']) {
          const e = document.querySelector(sel);
          if (e && e.scrollHeight > e.clientHeight + 8) { el = e; break; }
        }
        if (!el) {
          let bestDelta = 0;
          for (const e of document.querySelectorAll('div,section,main,article')) {
            if (e.scrollHeight > e.clientHeight + 8) {
              const d = e.scrollHeight - e.clientHeight;
              if (d > bestDelta) { bestDelta = d; el = e; }
            }
          }
        }
        if (el) {
          const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 4;
          if (atBottom) return { atBottom: true, mode: 'el', tag: el.tagName, cls: String(el.className || '').slice(0, 60) };
          el.scrollTop += Math.max(400, Math.floor(el.clientHeight * 0.8));
          return { atBottom: false, mode: 'el', tag: el.tagName, cls: String(el.className || '').slice(0, 60) };
        }
        if (document.documentElement.scrollHeight > innerHeight + 8) {
          const atBottom = innerHeight + scrollY >= document.documentElement.scrollHeight - 4;
          if (atBottom) return { atBottom: true, mode: 'window' };
          window.scrollBy({ top: Math.max(400, Math.floor(innerHeight * 0.8)), behavior: 'instant' });
          return { atBottom: false, mode: 'window' };
        }
        return { atBottom: true, mode: 'none' };
      });
      if (r.atBottom) {
        // 到底后再停留 3 秒：有些课程要求停在底部几秒才计入完成
        await sleep(3000);
        return;
      }
      await sleep(400);
    }
    // 滚动到底判定存在误判（懒加载回弹、嵌套滚动容器）。跑满次数上限走到这里，说明既没到底
    // 也没报错，直接按已浏览处理：学习指引/框架类章节报错会让整章标记失败。
    say('[text] 滚动次数达上限，按已浏览处理');
  }

  // ---------------- Qwen 批量答题（对应 qwen.py） ----------------
  async function answerQuestions(questions) {
    const answers = [];
    const BATCH = 6;
    for (let i = 0; i < questions.length; i += BATCH) {
      const batch = questions.slice(i, i + BATCH);
      let ok = false;
      for (let attempt = 0; attempt < 3 && !ok; attempt++) {
        try {
          const resp = await fetch(QWEN.endpoint, {
            method: 'POST',
            headers: QWEN.headers,
            body: JSON.stringify({
              model: QWEN.model,
              messages: [
                { role: 'system', content: '你是课程测验答题助手。对每一道题给出最可能正确的答案。单选题 choices 只含一个选项字母；多选题 choices 含多个选项字母。必须只输出一个 JSON 对象，形如 {"answers":[{"index":0,"choices":["A"]},{"index":1,"choices":["B","D"]}]}，不要输出任何其他文字或解释。' },
                { role: 'user', content: JSON.stringify(batch) },
              ],
              temperature: 0,
              stream: false,
              chat_template_kwargs: { enable_thinking: false },
            }),
          });
          const data = await resp.json();
          let content = (data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content) || '';
          say(`[qwen-raw] ${String(content).slice(0, 400)}`);
          const idx = content.lastIndexOf('</think>');
          if (idx >= 0) content = content.slice(idx + 8).trim();
          const m = content.match(/\{[\s\S]*\}/);
          if (m) {
            const obj = JSON.parse(m[0]);
            if (Array.isArray(obj.answers)) { answers.push(...obj.answers); ok = true; say(`[qwen-parsed] ${obj.answers.length} 条答案`); }
            else say('[qwen-parse] answers 不是数组: ' + String(content).slice(0, 300));
          } else {
            say('[qwen-parse] 未匹配到 JSON: ' + String(content).slice(0, 300));
          }
        } catch (e) {
          say('[qwen-error] ' + (e?.message || e));
          await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
        }
      }
      if (!ok) throw new Error('Qwen answer service unavailable');
    }
    return answers;
  }

  async function consumeQuiz() {
    const questions = await page.evaluate(QUIZ_EXTRACT);
    if (!Array.isArray(questions) || questions.length === 0) throw new Error('No quiz questions found');
    const answers = await answerQuestions(questions);
    say(`[quiz] ${questions.length} 题，已生成 ${answers.length} 条答案`);
    say(`[quiz-answers] ${JSON.stringify(answers).slice(0, 600)}`);
    const clickResult = await page.evaluate(`(${QUIZ_ANSWER})(${JSON.stringify(answers)})`);
    say(`[quiz-click] ${JSON.stringify(clickResult).slice(0, 600)}`);
    const submits = page.locator('button[class*="submit"], [class*="submit-btn"]');
    const submitCount = await submits.count();
    say(`[quiz-submit] 提交按钮数量=${submitCount}`);
    for (let i = 0; i < submitCount; i++) {
      const btn = submits.nth(i);
      await btn.scrollIntoViewIfNeeded();
      try { await btn.click(); say(`[quiz-submit] 已点击第 ${i + 1} 个提交`); } catch (e) { say(`[quiz-submit] 第 ${i + 1} 个提交失败: ${e?.message || e}`); }
      await sleep(2500);
    }
    if (submitCount > 0) {
      const after = await inspectPage();
      say(`[quiz-after] complete=${after.completion.complete} kind=${after.kind} stopReason=${after.stopReason || 'none'}`);
    } else {
      say('[quiz-submit] 未找到提交按钮');
    }
  }

  async function consumeSurvey() {
    const starGroups = page.locator('ul.kltCourse-rate');
    const starCount = await starGroups.count();
    say(`[survey] 星星组=${starCount}`);
    for (let i = 0; i < starCount; i++) {
      const fifth = starGroups.nth(i).locator('div[role="radio"]').nth(4);
      if ((await fifth.count()) > 0) {
        await fifth.scrollIntoViewIfNeeded();
        try { await fifth.click(); } catch (e) {}
        await sleep(150);
      }
    }
    const radioNames = await page.evaluate('() => [...new Set(Array.from(document.querySelectorAll(\'input[type="radio"]\')).map((r) => r.name))]');
    say(`[survey] 单选名数量=${radioNames.length}`);
    for (const name of radioNames) {
      if (!name) continue;
      const target = page.locator(`input[type="radio"][name="${name}"][value="3"]`).first;
      if ((await target.count()) === 0) continue;
      const label = target.locator('xpath=ancestor::label[1]');
      if ((await label.count()) > 0) {
        await label.scrollIntoViewIfNeeded();
        try { await label.click(); } catch (e) {}
        await sleep(120);
      }
    }
    const taCount = await page.evaluate('() => document.querySelectorAll("textarea").length');
    say(`[survey] 文本框数量=${taCount}`);
    await page.evaluate('() => { for (const ta of document.querySelectorAll("textarea")) { if (!ta.value.trim()) { ta.value = "很好"; ta.dispatchEvent(new Event("input", { bubbles: true })); ta.dispatchEvent(new Event("change", { bubbles: true })); } } }');
    await sleep(500);
    const submit = page.locator('button[class*="submit-btn"], button[class*="bottom-btn"], button[class*="kltCourse-btn"]').first;
    const submitCount = await submit.count();
    say(`[survey] 提交按钮数量=${submitCount}`);
    if (submitCount > 0) {
      let disabled = true;
      try { disabled = await submit.isDisabled(); } catch (e) {}
      if (!disabled) {
        await submit.scrollIntoViewIfNeeded();
        try { await submit.clickWithForce(); } catch (e) {}
        await sleep(2500);
      }
    }
  }

  // 正式考试不参加：这里故意不再有「点开始考试 → 答题 → 交卷」的实现。
  // 需要跳转的考试由 openAndConsume 的硬闸识别后直接返回 stopReason='exam'。

  // ---------------- 章节打开与消费（对应 course.py） ----------------
  async function openItem(item) {
    if (item.href) {
      await page.goto(item.href, { waitUntil: 'domcontentloaded' });
      await sleep(1500);
      return;
    }
    const treeContent = page.locator('.tree-node-content').nth(item.index);
    if ((await treeContent.count()) > 0 && (await treeContent.isVisible())) {
      await treeContent.scrollIntoViewIfNeeded();
      await treeContent.click();
      await sleep(2000);
      return;
    }
    if (item.parentIndex >= 0) {
      const parent = page.locator('.tree-node-content').nth(item.parentIndex);
      if ((await parent.count()) > 0 && (await parent.isVisible())) {
        await parent.scrollIntoViewIfNeeded();
        await parent.click();
        await sleep(2000);
        return;
      }
    }
    const loc = page.locator('.tree-node-content, li, a, [role="treeitem"], [class*="chapter"], [class*="lesson"]').filter({ hasText: item.title }).first;
    await loc.scrollIntoViewIfNeeded();
    await loc.click();
    await sleep(1500);
  }

  async function openAndConsume(item, margin, rate = PLAYBACK_RATE) {
    const catalog = await extractCatalog();
    const cur = catalog.items.find((x) => key(x) === key(item)) || item;
    const ancestors = [];
    let idx = cur.parentIndex;
    while (idx >= 0) {
      const parent = catalog.items.find((x) => x.index === idx);
      if (!parent) break;
      ancestors.unshift(parent);
      idx = parent.parentIndex;
    }
    for (const p of ancestors) {
      if (!p.expanded) {
        const content = page.locator('.tree-node-content').nth(p.index);
        try { if ((await content.count()) > 0 && (await content.isVisible())) { await content.click(); await sleep(800); } } catch (e) {}
      }
    }
    await openItem(cur);
    await sleep(1200);
    // 硬闸 1：点开章节后被带到独立考试地址 → 立刻退回课程页，不读题、不答题。
    if (EXAM_PAGE_URL.test(page.url()) && !EXAM_PAGE_URL.test(courseUrl)) {
      say(`[skip-exam] ${cur.title} — 已跳转到考试页面，退出不参加`);
      try { await page.goto(courseUrl, { waitUntil: 'domcontentloaded' }); } catch (e) {}
      return { stopReason: 'exam' };
    }
    // 硬闸 2：页面上有「开始考试/继续考试/进入考试/重新考试」入口 → 需要跳转的正式考试，不点。
    const examEntry = await page.evaluate(EXAM_ENTRY_JS);
    if (examEntry && examEntry.found) {
      say(`[skip-exam] ${cur.title} — 需要点「${examEntry.text}」跳转的正式考试，不参加`);
      return { stopReason: 'exam' };
    }
    // 双保险：页面脚本扫不到的（如按钮在嵌套容器深处）用定位器再找一次。
    try {
      const entryBtn = page.locator('.contentArea .btn, .contentArea button, .contentArea a, .learn-content-main button, .center-content button').filter({ hasText: EXAM_ENTRY });
      if ((await entryBtn.count()) > 0 && (await entryBtn.first.isVisible())) {
        say(`[skip-exam] ${cur.title} — 检测到考试入口按钮，不参加`);
        return { stopReason: 'exam' };
      }
    } catch (e) {}
    const inspection = await inspectPage();
    say(`[inspect] kind=${inspection.kind} complete=${inspection.completion.complete} stopReason=${inspection.stopReason || 'none'}`);
    const sr = inspection.stopReason;
    // exam 也直接返回：绝不走到任何点按钮/答题的分支。
    if (sr && sr !== 'quiz') return { stopReason: sr };

    // ⚠ 假阳性免疫：页内完成徽章（如顶层「100% 完成」胶囊）不代表当前小节真通过。
    // 目录绿勾（catalog completed）才是唯一可信源；inspect 的 complete 仅作提示。
    // 必须先扫描课件块并逐块消费，再回到目录验证。
    const blockScan = await page.evaluate(BLOCKS_JS);
    let videoStats = null;
    const mergeStats = (stats) => { if (!stats) return; videoStats = videoStats ? { elements: videoStats.elements + stats.elements, segments: videoStats.segments + stats.segments } : stats; };
    if (blockScan && blockScan.total > 0) {
      say(`[blocks] 本节 ${blockScan.total} 个课件块：${blockScan.blocks.map((b) => (b.title || b.type).slice(0, 24)).join(' | ')}`);
      for (const block of blockScan.blocks) {
        // 滚动到该块：懒加载渲染 + 平台视口可见性计时
        await page.evaluate(`(${SCROLL_BLOCK_JS})(${block.index})`);
        await sleep(700);
        // 滚动后块内 DOM 可能刚渲染，重新按 li 索引核对类型（视频块可能此刻才出现 <video>）
        const rescanned = await page.evaluate(BLOCKS_JS);
        const fresh = (rescanned.blocks || [])[block.index] || block;
        // 双保险：类型按「当前 li 里真的有 <video>」修正——切章节不换页，残留 DOM 会骗过扫描
        const inBlockVideos = await page.locator('li.courseware-wrapper').nth(block.index).locator('video').count();
        const type = inBlockVideos > 0 ? 'video' : fresh.type;
        if (type === 'quiz') { await consumeQuiz(); continue; }
        if (type === 'video') {
          // 播放前做一次干净度检查：ended 元素是上一小节残留（currentTime 已在片尾）→ 不播
          const dirty = await page.evaluate(`(() => {
            const root = document.querySelector('#innerContent') || document.querySelector('.learn-content-main-overflow') || document.body;
            const lis = [...root.querySelectorAll('li.courseware-wrapper')];
            const li = lis[${block.index}];
            if (!li) return false;
            const vs = [...li.querySelectorAll('video')];
            return vs.some((x) => x.ended && (!Number.isFinite(x.duration) || x.duration === 0 || x.currentTime >= x.duration - 2));
          })()`);
          if (dirty) { say(`[blocks] 视频块 #${block.index} 是上一小节残留（已 ended），跳过`); continue; }
          try { mergeStats(await consumeVideo(rate, margin, block.index)); }
          catch (e) { say(`[blocks] 视频块 #${block.index} 播放失败：${e?.message || e}`); }
          continue;
        }
        if (type === 'document') { await consumeDocument(block.index); continue; }
        if (type === 'text') {
          await sleep(600);  // 文字块停留即可见性计时
          continue;
        }
        say(`[blocks] 跳过未知类型块 #${block.index}（${type}）`);
      }
      // 所有块消费完，整体滚一遍收尾（触发整节可见性计时兜底；不再全页重播视频）
      await consumeText();
      return { videoStats };
    }

    // —— 旧页面兼容：无课件块结构时按整页类型消费 ——
    let videoStatsLegacy = null;
    switch (inspection.kind) {
      case 'video': videoStatsLegacy = await consumeVideo(rate, margin); await consumeText(); break;
      case 'document': await consumeDocument(); await consumeText(); break;
      case 'text':
        await consumeText();
        // 滚动后可能触发懒加载视频，重新检测并播放（用当前 rate，1x 重播时也能从头播放）
        videoStatsLegacy = await consumeVideoIfAny(rate, 0);
        break;
      case 'exam':
        // 已由硬闸 1/2 拦截；走到这里只可能是判定变化，仍然不点任何按钮。
        return { stopReason: 'exam' };
      case 'quiz': {
        const hasChoice = (await page.locator('.choice-type').count()) > 0;
        if (hasChoice) await consumeQuiz();
        else await consumeSurvey();
        break;
      }
      default: throw new Error('Unsupported content kind: ' + inspection.kind);
    }
    return { videoStats: videoStatsLegacy };
  }

  // 学习页目录树常驻（切章节不换页），优先原地重抽目录验证；抽不到再回课程页兜底。
  // 每章都整页回课程页重载要 4~8 秒，几十章课程纯导航开销就是好几分钟。
  async function verifyChapter(id, allowReload = true) {
    let after = null;
    try {
      const catalog = await extractCatalog();
      after = catalog.items.find((x) => key(x) === id) || null;
    } catch (e) {}
    if (after) return after;
    if (!allowReload) return null;
    await page.goto(courseUrl, { waitUntil: 'domcontentloaded' });
    await waitForCatalog();
    const reloaded = await extractCatalog();
    return reloaded.items.find((x) => key(x) === id);
  }

  // ---------------- 报名 / 进入学习页 ----------------
  // 三种页面形态都要能吃下：
  //  ① 未报名：详情页只有「报名学习」，点完可能弹确认框、可能在新标签打开报名页、
  //     也可能原地把按钮变成「进入学习」；
  //  ② 已报名：只有「查看课程 / 进入学习 / 继续学习」；
  //  ③ 已经站在学习页：直接有 .catalog-tree-list。
  const ENTER_TEXT = /查看课程|进入学习|继续学习|开始学习|去学习|进入课程|立即学习/;
  const DIALOG_TEXT = /确定|确认|同意|继续|提交|确认报名|立即报名|我已阅读/;

  async function findVisible(re, timeoutMs, root = page) {
    const end = Date.now() + timeoutMs;
    while (Date.now() < end) {
      const loc = root.locator('button, a, [role="button"], [class*="btn"], [class*="button"]').filter({ hasText: re }).first;
      try { if ((await loc.count()) > 0 && (await loc.isVisible())) return loc; } catch (_) {}
      await sleep(500);
    }
    return null;
  }


  async function catalogTabVisible() {
    if ((await page.locator('.catalog-tree-list .tree-node').count()) > 0) return true;
    // 详情页形态把目录放在「课程目录」标签页里，点一下再看
    const tab = page.locator('[role="tab"], .ant-tabs-tab, [class*="tab"]').filter({ hasText: /课程目录|目录/ }).first;
    try {
      if ((await tab.count()) > 0 && (await tab.isVisible())) {
        const before = await page.locator('.catalog-tree-list .tree-node').count();
        await tab.click();
        await sleep(1500);
        const after = (await page.locator('.catalog-tree-list .tree-node').count()) > before;
        if (after) say('[enroll] 已切到「课程目录」标签页');
      }
    } catch (e) {}
    return (await page.locator('.catalog-tree-list .tree-node').count()) > 0;
  }

  // 在页面里按文字真实点击，返回点到的元素信息（诊断用）。找不到返回 null。
  async function clickTextInPage(pattern, timeoutMs = 5000) {
    const end = Date.now() + timeoutMs;
    let last = null;
    while (Date.now() < end) {
      last = await page.evaluate(`(${CLICK_BY_TEXT_JS})(${JSON.stringify(pattern)})`);
      if (last && last.ok) return last;
      await sleep(400);
    }
    return last;
  }

  async function readToast() {
    try { return String((await page.evaluate(TOAST_JS)) || ''); } catch (e) { return ''; }
  }

  async function ensureEnrolled() {
    const enter = await findVisible(ENTER_TEXT, 4000);
    if (enter) {
      try { await enter.scrollIntoViewIfNeeded(); await enter.click(); say('[enroll] 已点击「查看课程/进入学习」（课程已报名）'); }
      catch (e) { say('[enroll] 进入按钮点击失败: ' + (e?.message || e)); }
      await sleep(2500);
      return true;
    }
    const enroll = await findVisible(/报名学习|立即报名|去报名|^报名$/, 2500);
    if (!enroll) { say('[enroll] 页面没有报名入口，可能已报名或需要选班级'); return false; }
    const before = page.url();
    // 先用"页面内按文字点击"（能选中按钮本体、带完整指针序列），不行再退回垫片 click。
    const popupPromise = page.waitForEvent('popup').then((p) => p).catch(() => null);
    const hit = await clickTextInPage('报名学习|立即报名|去报名');
    let popup = null;
    if (hit && hit.ok) {
      say(`[enroll] 已点击「${hit.text}」 <${hit.tag} class="${hit.cls}" ${hit.w}x${hit.h} 候选${hit.candidates}>`);
    } else {
      say(`[enroll] 页面内没找到可点的报名按钮（${hit?.reason || 'unknown'}），改用定位器点击`);
      try { await enroll.scrollIntoViewIfNeeded(); await enroll.click(); } catch (e) { say('[enroll] 定位器点击失败: ' + (e?.message || e)); }
    }
    const toast = await readToast();
    if (toast) say(`[enroll] 点击后平台提示：${toast}`);
    popup = await Promise.race([popupPromise, sleep(2500).then(() => null)]);
    if (popup) say('[enroll] 报名入口在新标签打开，跟进确认');
    if (popup) {
      // 报名确认页在新标签：在里面确认一次，再回主页面按 enter 文本兜底
      try { await popup.waitForLoadState('domcontentloaded'); } catch (e) {}
      await sleep(2000);
      const okBtn = await findVisible(DIALOG_TEXT, 3000, popup);
      if (okBtn) { try { await okBtn.click(); say('[enroll] 新标签里已确认报名'); } catch (e) {} await sleep(2500); }
      else say('[enroll] 新标签里没找到确认按钮');
      try { await popup.close(); } catch (e) {}
    } else {
      await sleep(1500);
      const confirm = await findVisible(DIALOG_TEXT, 3000);
      if (confirm) { try { await confirm.click(); say('[enroll] 已确认报名'); } catch (e) {} await sleep(2500); }
      else say('[enroll] 没有出现确认弹窗');
    }
    // 报名成功的三种表现：出现进入按钮、URL 变了、目录直接出现
    const view = await findVisible(ENTER_TEXT, 8000);
    if (view) {
      try { await view.scrollIntoViewIfNeeded(); await view.click(); say('[enroll] 报名后已点击进入学习页'); }
      catch (e) { say('[enroll] 进入学习页点击失败: ' + (e?.message || e)); }
      await sleep(3000);
      return true;
    }
    if ((await catalogTabVisible())) { say('[enroll] 报名后目录已出现'); return true; }
    say(`[enroll] 报名后既没有进入按钮也没有目录（url=${page.url() === before ? '未变' : '已变'}），可能需要选班级或签署协议`);
    return false;
  }

  // ---------------- 主流程（对应 course.py run_course） ----------------
  // 课程详情页有三种路径族：application-description / application-view / application-learn。
  // 前两种是详情页（要报名或点进入），学习页是第三种；点按钮若被 target=_blank 带走，
  // 垫片只盯当前标签看不到目录，所以备一条等价 URL 兜底。
  const learnUrl = courseUrl
    .replace('/application-description/', '/application-learn/')
    .replace('/application-view/', '/application-learn/');
  await page.goto(courseUrl, { waitUntil: 'domcontentloaded' });
  // 目录已在（直接落在学习页）就不用找入口；详情页才需要点「查看课程」或走报名流程。
  if (!(await waitForCatalog(8000))) {
    await ensureEnrolled();
    if (!(await catalogTabVisible()) && !(await waitForCatalog(20000))) {
      // 垫片没有 reload：换等价学习页 URL 再试一次（同时兼容报名后同页刷新出目录的情况）
      if (learnUrl !== courseUrl) {
        try { await page.goto(learnUrl, { waitUntil: 'domcontentloaded' }); await sleep(1500); } catch (_) {}
        // 这一族 URL 不一定是合法学习页：确认不是「页面不存在」，否则回课程页别乱跑
        const missing = await page.evaluate(`(() => /页面不存在|not\\s*found|404/i.test((document.body && document.body.innerText || '').slice(0, 4000)) ? 1 : 0)()`);
        if (missing) {
          say('[enroll] 学习页 URL 不存在（页面不存在），回到课程详情页');
          try { await page.goto(courseUrl, { waitUntil: 'domcontentloaded' }); await sleep(1000); } catch (_) {}
          await ensureEnrolled();
        }
        await waitForCatalog(15000);
      } else {
        say('[enroll] 详情页 URL 没有可映射的学习页形态，改用页面内入口重试');
        try { await page.goto(courseUrl, { waitUntil: 'domcontentloaded' }); await sleep(1000); } catch (_) {}
        await ensureEnrolled();
        await waitForCatalog(15000);
      }
    }
  }
  if (!(await waitForCatalog(5000)) && !(await catalogTabVisible())) {
    // 这里给的是可执行的原因，别再落到「目录未加载」这种无从下手的提示上。
    throw new Error('报名后仍未进入学习页（可能需要选择班级、签署协议或审核通过），请先在页面上手动完成报名再重试');
  }
  const initial = await extractCatalog();
  const totalLeaves = initial.items.filter((x) => !x.hasChildren).length;
  const processed = new Set();
  const failed = new Set();
  // 正式考试单独一类：不算失败、不重试、不参与「必须有绿勾」的判定，最后汇总给用户人工处理。
  const exams = new Set();
  let stoppedReason = null;

  say(`[start] 共 ${totalLeaves} 章`);

  for (let pass = 0; pass < MAX_PASSES; pass++) {
    const catalog = await extractCatalog();
    const leaves = catalog.items.filter((x) => !x.hasChildren);
    const target = leaves.find((x) => !x.completed && !processed.has(key(x)) && !failed.has(key(x)) && !exams.has(key(x)));
    if (!target) break;
    const id = key(target);
    try {
      const first = await openAndConsume(target, SEEK_MARGIN);
      if (first.stopReason) {
        if (first.stopReason === 'login' || first.stopReason === 'captcha') { stoppedReason = first.stopReason; break; }
        if (first.stopReason === 'exam') {
          exams.add(id);
          say(`[skip-exam] ${target.title} — 正式考试，交给你人工参加`);
          try { await page.goto(courseUrl, { waitUntil: 'domcontentloaded' }); await waitForCatalog(); } catch (e) {}
          continue;
        }
        failed.add(id);
        say(`[skip] ${target.title} — ${first.stopReason}`);
        await page.goto(courseUrl, { waitUntil: 'domcontentloaded' });
        await waitForCatalog();
        continue;
      }
      let after = await verifyChapter(id);
      // 绿勾常滞后于播放完成几秒：先原地复验一次，避免误判成快进无效
      if (after && !after.completed) {
        await sleep(4000);
        after = await verifyChapter(id, false) || after;
      }
      // 1x 重播判定看「本遍实际消费过视频」（videoStats），不依赖目录图标的 kind 识别——
      // 图标识别成 unknown 的视频章节此前永远不会重播。播放列表修复后 1x 遍也会逐段播完全部视频。
      const consumedVideo = !!(first.videoStats && first.videoStats.segments > 0) || target.kind === 'video';
      if (!after || (!after.completed && consumedVideo && SEEK_MARGIN > 0)) {
        say(`[retry-full] ${target.title} — 快进未生效，降 1x 重播（含全部视频段）`);
        await openAndConsume(target, 0, 1);
        after = await verifyChapter(id);
      }
      if (after && after.completed) { processed.add(id); say(`[ok] ${target.title}`); }
      else { failed.add(id); say(`[unverified] ${target.title} — 刷新后无完成标记`); }
    } catch (e) {
      failed.add(id);
      say(`[error] ${target.title}: ${e.message}`);
      try { await page.goto(courseUrl, { waitUntil: 'domcontentloaded' }); await waitForCatalog(); } catch (e2) {}
    }
  }

  // 结束时把页面稳定回课程页并稍等落库，避免留给 agent 一个 about:blank / 空白页，
  // 也给平台一点把最后的完成状态同步进目录的时间。
  try { await page.goto(courseUrl, { waitUntil: 'domcontentloaded' }); await waitForCatalog(); } catch (e) {}
  await sleep(1500);

  const final = await extractCatalog();
  const finalLeaves = final.items.filter((x) => !x.hasChildren);
  const completedAfter = finalLeaves.filter((x) => x.completed).length;
  const remaining = finalLeaves.filter((x) => !x.completed).map((x) => x.title);
  const examsPending = [...exams].map((x) => x.split('::')[1]);
  say(`[summary] 完成 ${completedAfter}/${totalLeaves} 章`
    + (examsPending.length ? `，跳过 ${examsPending.length} 个正式考试（需人工）` : '')
    + (stoppedReason ? `（停止：${stoppedReason}）` : ''));
  if (examsPending.length) say(`[exams] 未参加的正式考试: ${examsPending.join(' | ')}`);
  if (remaining.length) say(`[remaining] 仍未通过: ${remaining.join(' | ')}`);

  return {
    // 考试不在本技能职责内：其余章节全清、只剩考试，就算这门课做完了，
    // 否则上层会在「考试永远不通过」上反复重派技能。
    ok: completedAfter + examsPending.length >= totalLeaves,
    completedAfter,
    total: totalLeaves,
    remaining,
    examsPending,
    processed: [...processed].map((x) => x.split('::')[1]),
    failed: [...failed].map((x) => x.split('::')[1]),
    stoppedReason,
    log,
  }

  }
};
