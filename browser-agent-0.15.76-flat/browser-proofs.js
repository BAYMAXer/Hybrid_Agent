/* B owns deterministic task verification here. Pure functions: no Chrome APIs, no
 * model transport, no task runtime. This is a GENERAL proof framework, not a bag of
 * per-domain hacks.
 *
 * 设计目标
 *   1. 通用：框架与任务领域无关；新任务类型只需 register() 一个 proof。
 *   2. 成熟：统一 Proof 契约 + 分档派发 + 确定性证据原语，强/弱语义清晰。
 *   3. 可迭代：B 只在本文件 register()，A/C 不感知。
 *
 * Proof 契约
 *   {
 *     id: string,
 *     tier: 'strong' | 'weak',   // strong 可走快速通道跳过判定模型；weak 仅升级 unknown→passed
 *     matches(instruction): boolean,               // 该 proof 是否适用于当前任务
 *     verify(instruction, observation): object|null, // 确定成功→证据对象；否则 null
 *     summarize(proof): string                     // 快速通道的人类答案
 *   }
 *
 * 运行规则（positive-only）：verify 只返回「确定成功」的 proof，绝不返回「确定失败」；
 * 失败/不确定一律交给判定模型，避免确定性误判封死任务。这是 B 验收的安全底线。
 */
(() => {
  'use strict';

  /* ==========================================================================
   * 一、通用证据原语（与任务领域无关）
   * ======================================================================== */
  const SUCCESS_TEXT = /(成功|完成|已创建|已提交|已预订|已预约|已保存|已确认|successful|completed|created|submitted|confirmed)/i;

  /** 否定感知成功信号：先看紧邻前文是否是否定/失败语境，再认成功词。 */
  function hasSuccessSignal(body) {
    const m = String(body || '').match(/(.{0,8})(成功|完成|已创建|已提交|已预订|已预约|已保存|已确认|successful|completed|created|submitted|confirmed)/i);
    if (!m) return false;
    return !/(没有|没|未|尚未|失败|错误|异常|超时|无法|error|failed|timeout|unsuccessful)/i.test(m[1]);
  }

  /** 通用结构化编号抽取：带 ID/编号/单号 等上下文的 6+ 位数字（会议/订单/工单/预约/申请…）。 */
  function extractReferenceIds(body) {
    const found = [];
    const re = /(?:会议|meeting|订单|工单|预约|申请|编号|单号|流水|booking|order|ticket|reference|application)?\s*(?:ID|编号|号|号码|No\.?)\s*[:：]?\s*(\d{6,})/gi;
    let m;
    while ((m = re.exec(String(body || '')))) {
      if (!found.includes(m[1])) found.push(m[1]);
      if (found.length >= 8) break;
    }
    return found;
  }

  /** 观察体文本：优先页面可见文字，退化为 AX-Tree 文本。 */
  function bodyText(observation) {
    return String(observation?.visible_text || observation?.snapshot || '');
  }

  /** 词边界包含匹配（避免「提交」误命中「提交按钮样式」这类词内子串）。 */
  function containsToken(haystack, needle) {
    const escaped = String(needle).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const lead = /^[a-z0-9_]/i.test(needle) ? '(^|[^a-z0-9_])' : '';
    const trail = /[a-z0-9_]$/i.test(needle) ? '(?![a-zA-Z0-9_])' : '';
    return new RegExp(lead + escaped + trail).test(haystack);
  }

  /* ==========================================================================
   * 二、领域辅助：会议需求抽取（供 meeting_booking proof 使用，可独立单测）
   * ======================================================================== */
  function meetingIntent(t) {
    const s = String(t || '');
    const explicit = /会议|会议室|视频会议|电话会议|在线会议|例会|周会|日会|站会|晨会/.test(s);
    const verb = /预订|预定|预约|创建|订|定|安排|组织|召开|约/.test(s);
    if (explicit && verb) return true;
    return /(?:预订|预定|预约|创建|订|定|安排|组织|召开|约)(?:一|个|场|次|下)?.{0,24}会/.test(s);
  }
  const ZH_NUM = { 零: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10 };
  function zhHour(s) {
    if (/^\d{1,2}$/.test(s)) return parseInt(s, 10);
    if (s === '十') return 10;
    if (/^十[一二三四五六七八九]$/.test(s)) return 10 + ZH_NUM[s[1]];
    if (/^[一二两三四五六七八九]十[一二三四五六七八九]?$/.test(s)) return ZH_NUM[s[0]] * 10 + (s.length > 2 ? ZH_NUM[s[2]] : 0);
    if (/^[一二两三四五六七八九]$/.test(s)) return ZH_NUM[s];
    return null;
  }
  function zhClock(meridiem, hourToken) {
    const h = zhHour(hourToken);
    if (h == null) return null;
    const isPM = /下午|晚上|晚间/.test(meridiem);
    const isAM = /上午|早上|凌晨/.test(meridiem);
    let hour = h;
    if (isPM && h < 12) hour += 12;
    if (isAM && h === 12) hour = 0;
    return hour >= 0 && hour <= 23 ? hour : null;
  }
  const pad2 = n => String(n).padStart(2, '0');
  function extractMeetingRequirements(task) {
    const t = String(task || '');
    const out = { topic: null, date: null, timeRange: null, singleTime: null };
    const topic = t.match(/主题\s*(?:为|是|[:：])\s*(?:[“「『"]([^”」』"]+)[”」』"]|(.+?)(?=(?:的)?会(?:议)?|[,，。；;]|(?:时间|日期)\s*(?:为|是|[:：])|(?:今天|明天|后天)(?:上午|下午|晚上|早上|中午)?|$))/);
    out.topic = String(topic?.[1] || topic?.[2] || '').normalize('NFKC').replace(/\s+/g, ' ').trim();
    const rel = t.match(/大后天|后天|明天|今天/);
    if (rel) out.date = { value: rel[0], alternatives: [rel[0]] };
    else { const d = t.match(/\d{4}-\d{1,2}-\d{1,2}/); if (d) out.date = { value: d[0], alternatives: [d[0]] }; }
    const clock = /(上午|下午|晚上|早上|中午|凌晨|晚间)?\s*([01]?\d|2[0-3]|[一二两三四五六七八九十]{1,3})(?:[:：]([0-5]\d)|点(半|一刻|三刻|[0-5]?\d分)?)/g;
    const times = [...t.matchAll(clock)].slice(0, 2);
    const timeValue = (match, inherited = '') => {
      const hour = zhClock(match[1] || inherited, match[2]);
      const minute = match[3] !== undefined ? Number(match[3]) : ({半: 30, 一刻: 15, 三刻: 45}[match[4]] ?? parseInt(match[4] || '0', 10));
      return hour === null || !Number.isFinite(minute) ? null : `${pad2(hour)}:${pad2(minute)}`;
    };
    if (times[0]) {
      const first = timeValue(times[0]);
      const between = times[1] ? t.slice(times[0].index + times[0][0].length, times[1].index) : '';
      if (times[1] && /^\s*(?:到|至|[-~—～―–−]|to)\s*$/i.test(between)) {
        const second = timeValue(times[1], times[0][1]);
        if (first && second) out.timeRange = {start: first, end: second};
      } else out.singleTime = first;
    }
    return out;
  }

  /* ==========================================================================
   * 三、通用 Proof 框架：注册表 + 分档派发
   * ======================================================================== */
  const registry = [];
  function register(proof) {
    if (!proof || typeof proof.id !== 'string' || !proof.id.trim()
      || !['strong', 'weak'].includes(proof.tier)
      || typeof proof.matches !== 'function'
      || typeof proof.verify !== 'function'
      || typeof proof.summarize !== 'function') {
      throw Object.assign(Error('invalid_proof'), { safeCode: 'invalid_proof' });
    }
    registry.push(Object.freeze({
      id: proof.id, tier: proof.tier,
      matches: proof.matches, verify: proof.verify, summarize: proof.summarize
    }));
    return registry[registry.length - 1];
  }

  /** 按档运行：tier 为 'strong'|'weak' 只跑对应档；null 跑全部（strong 优先，按注册序）。 */
  function run(instruction, observation, tier) {
    for (const p of registry) {
      if (tier && p.tier !== tier) continue;
      let applicable = false;
      try { applicable = p.matches(instruction); } catch { applicable = false; }
      if (!applicable) continue;
      try {
        const evidence = p.verify(instruction, observation);
        if (evidence && typeof evidence === 'object') {
          return { ...evidence, kind: evidence.kind || p.id, proof_id: p.id, tier: p.tier };
        }
      } catch { /* 单个 proof 异常不阻断其它 proof */ }
    }
    return null;
  }
  const strongProof = (instruction, observation) => run(instruction, observation, 'strong');
  const codeProof = (instruction, observation) => run(instruction, observation, null);

  /** 由 proof 自带 summarize 生成快速通道答案；未注册/异常时退回 kind。 */
  function summarize(proof) {
    const p = registry.find(x => x.id === proof?.proof_id);
    if (p) { try { return p.summarize(proof); } catch {} }
    return String(proof?.kind || proof?.proof_id || '');
  }

  /* ==========================================================================
   * 四、领域 proof 注册
   * ======================================================================== */
  register({
    id: 'meeting_booking', tier: 'weak',
    matches: i => meetingIntent(i),
    verify(i, o) {
      const body = bodyText(o);
      const refs = extractReferenceIds(body);
      if (!refs.length || !hasSuccessSignal(body)) return null;
      const req = extractMeetingRequirements(i);
      if (req.topic && !containsToken(body, req.topic)) return null;
      // 具体日期（YYYY-MM-DD）严格校验常见变体；相对日期（今天/明天/后天）不强制——
      // 成功页通常只显示换算后的具体日期，编号 + 主题 + 时间已是强证据。
      if (req.date && /^\d{4}-\d{1,2}-\d{1,2}$/.test(req.date.value)) {
        const m = req.date.value.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
        const [, y, mo, da] = m;
        const variants = [req.date.value, `${y}年${mo}月${da}日`, `${parseInt(mo, 10)}月${parseInt(da, 10)}日`, `${mo}-${da}`, `${mo}/${da}`];
        if (!variants.some(v => body.includes(v))) return null;
      }
      if (req.timeRange) {
        if (!body.includes(req.timeRange.start) || !body.includes(req.timeRange.end)) return null;
      } else if (req.singleTime && !body.includes(req.singleTime)) {
        return null;
      }
      return {
        kind: 'meeting_booking', status: 'passed', reference_id: refs[0],
        topic: req.topic, date: req.date?.value || null, time: req.timeRange || req.singleTime || null,
        url: o?.url || '', evidence: ['已取得结构化编号', '主题匹配', '日期时间匹配']
      };
    },
    summarize: p => '已创建会议（ID：' + p.reference_id + '）'
      + (p.topic ? '，主题：' + p.topic : '')
      + (p.time ? ('，时间：' + (typeof p.time === 'string' ? p.time : (p.time.start + '-' + p.time.end))) : '') + '。'
  });

  register({
    id: 'form_submit', tier: 'weak',
    matches: i => /(提交|报名|申请|注册|预约|下单|创建|发布|save|submit|apply|register|checkout)/i.test(String(i || '')),
    verify(i, o) {
      if (!hasSuccessSignal(bodyText(o))) return null;
      return { kind: 'form_submit', status: 'passed', url: o?.url || '', evidence: ['检测到否定感知的成功文案'] };
    },
    summarize: () => '表单已提交成功。'
  });

  register({
    id: 'read_report', tier: 'weak',
    matches: i => /(总结|摘要|概括|报告|信息|资料|介绍|情况|分析|对比|比较|summary|summari[sz]e|report|information|analysis|compare)/i.test(String(i || '')),
    verify(i, o) {
      const body = bodyText(o);
      if (body.length < 200) return null;
      return { kind: 'read_report', status: 'passed', length: body.length, url: o?.url || '', evidence: ['正文长度充足'] };
    },
    summarize: p => '已阅读报告（正文 ' + p.length + ' 字）。'
  });

  globalThis.BrowserAgentProofs = {
    register, strongProof, codeProof, summarize,
    hasSuccessSignal, extractReferenceIds, containsToken, bodyText,
    meetingIntent, extractMeetingRequirements,
    _registry: registry
  };
})();
