/* 站点流程知识（Site Playbooks）：按目标站点 + 任务关键词注入「下一步该点哪里」的提示。
 * 只提供提示文本，不改变动作权限；不依赖 Chrome API，可在 SW 与测试环境复用。 */
(() => {
  'use strict';

  const W3_HOST = /(^|\.)w3\.huawei\.com$/i;
  function meetingScenario(instruction) {
    const text = String(instruction || '').replace(/(?:不要|无需|不需要|不必|禁止|不)(?:再)?(?:导出|下载)/g, '');
    // 导出任务也可能提到「不要创建会议」，先匹配明确的转写导出意图。
    if (/导出|下载/i.test(text) && /AI\s*听|语音转文字|转写|转录/i.test(text)) return 'export';
    const request = text.replace(/(?:已(?:经)?|不要|无需|不需要|不必|禁止|不)(?:再)?(?:创建|新建|预[订定]|预约)/g, '');
    if (/会议|emeeting/i.test(request) && /创建|新建|预[订定]|预约/i.test(request)) return 'create';
    return null;
  }
  const isMeetingPage = url => W3_HOST.test(hostOf(url)) && /\/emeeting(?:\/|$)/i.test(url);

  const PLAYBOOKS = [
    {
      id: 'itsc-search',
      host: /(^|\.)itsc-soft-lb\.sd\.huawei\.com$/i,
      when: /下载|文档|方案|查找|搜索/i,
      hints: [
        '进入方案中心时若弹出勾选框/选择层（服务协议、偏好设置、「下次不再提示」之类），不要勾选也不要停留，直接点「首页」回到方案中心首页，从首页开始检索。',
        '搜索直接在方案中心首页的搜索框里做：输入文档名关键词并提交；不要在列表页、详情页或弹层里另找搜索入口。',
        '搜索出结果后不要点标题下方的「下载」按钮——那是单个附件，常常不完整；先点标题进入方案详情页，再点详情页里的「下载全部」，这样拿到的才是完整文件。',
        '详情页里没有「下载全部」时，先在详情页核对标题与版本是不是目标文档（同名多版本很常见），再回结果列表换一条匹配项；不要退回去点行内「下载」按钮，也不要点「预览」当下载。',
        '搜索结果默认按相关度排序，目标文档几乎总在第一屏：连续滚动 2~3 屏仍未见目标就停止滚动，改为缩短关键词（如只输入文档名去掉「Z项目」前缀）重新搜索；结果被类型/时间筛选过时先点「重置」清掉旧筛选，不要在已过滤的列表里反复滚动。',
        '「基于文档搜索」结果为 0 时，优先缩短关键词重搜（去掉「Z项目」等前缀），不要切到「基于内容搜索」——内容搜索会返回上百条弱相关结果，目标文档反而被淹没，不要在长列表里逐屏滚动找。',
        '搜索结果顶部若有 AI 智能搜索/推荐弹窗遮挡列表，先点弹窗右上角关闭（X）再操作列表；同一关闭按钮点过后弹窗又复现时不要反复点，直接滚动或用搜索框重新搜索。',
      ],
    },
    {
      id: 'w3-meeting-create',
      host: W3_HOST,
      scenario: 'create',
      hints: [
        '创建会议流程：用户要求从 W3 进入时，先在 W3 门户点击「会议预订/会议预定」。进入会议应用后默认直接选择「创建视频会议」，不要点击「预定会议室/预订会议室」；只有本次任务明确要求预定会议室时，才进入会议室预订流程。入口无响应先重新观察，不反复点击；直达导航只能使用用户提供或页面已观察到的网址。门户首页同排可能有多个相似链接：点完「会议预订」后先看地址栏是否真的进入 emeeting（正确入口一般指向 https://w3.huawei.com/emeeting/#/ ），若停在其他业务页（如「政策文件直通车」）说明点错了链接，回门户重新选择并核对 ref 对应的链接文字与 href，不要在新页面上继续找表单。',
        '已在创建视频会议表单时直接继续，主题及时间全部以本次任务为准；相对日期用框架 current_date、current_time 和用户时区换算，已有本次目标日期时继续使用。开始日期、开始时间、结束日期、结束时间是四个独立检查项，不得假设自动联动。修改开始日期并移开焦点后，立即重新观察开始日期和结束日期；结束日期未同步到任务目标时主动修改，不能跳过。同日会议的结束日期须与开始日期一致，跨日会议按任务分别填写；必要的主题或时间信息缺失时先询问。',
        '日期/时间填写前先读取目标输入框的完整当前值；已与任务目标完全相等时保留原值，不重复输入。需要修改时先清空整框，再输入一次完整目标值，不在原值后追加；日期格式 YYYY-MM-DD，时间格式 HH:mm（24 小时制），示例仅说明格式，不是固定目标值。特别注意结束时间框：例如目标为 15:00，原值已是 15:00 就不要再输入；15:0015:00 是重复拼接的错误值，必须清空整个错误值后重新填写，不能仅因包含 15:00 就判定正确。DOM 模式用 browser_type 指定最新目标 ref，clear:true、submit:false，整值替换；视觉模式先点击真实目标输入框并确认焦点，再用 browser_press_key 发送 Control+A、Backspace，确认整框已清空后才用 browser_insert_text 输入一次且 submit:false，不能仅凭 browser_visual_type 或 browser_insert_text 的 clear:true 认为已清空。输入后立即回读一次，移开焦点后再回读一次，完整值必须与目标完全相等；若拼接、清空失败或失焦后旧值回填，先清空并整值替换，未修复不继续，也不按回车提交表单。',
        '地点默认留空，仅任务明确指定地点时填写指定地点。与会人默认留空，仅当任务要求添加与会人且提供其具体工号时，才按给定工号定位并添加；只有姓名、部门或泛称而没有具体工号时不填，不猜测或查找工号。不要因地点、与会人这些可选项为空而停下来补问。',
        '提交前移开输入焦点并重新观察，逐项回读主题、开始日期、开始时间、结束日期、结束时间，核对每个输入框的完整值与任务目标完全相等，不能只检查是否包含目标字符串；格式须正确且完整结束日期时间晚于开始日期时间。任一项未读到、结束日期未同步、值被页面回填或结束时间出现 15:0015:00 这类拼接时，先修正并重新核对，不能跳过或点击创建。五项均核对无误且无必填校验错误后，直接点击「创建」一次，不额外填写未要求的可选项。已经提交但结果不明时先查询结果，不再次创建。若点「创建」后报「不能预约过去时间」而四个框的文本看起来都对，说明日期/时间没有真正写进组件（受控组件把旧值覆盖回去了），继续点只会得到同一句报错：改用 browser_type 重新整值输入并回车，或从日期/时间面板里实际选中目标值，回读确认后再提交。',
        '创建完成须核对本次生成的会议记录、主题以及开始日期、开始时间、结束日期、结束时间；仅到管理页或点击成功不能判定完成。若出现登录/认证页面，暂停并请用户登录，不在认证页继续操作。',
      ],
    },
    {
      id: 'w3-meeting-transcript-export',
      host: W3_HOST,
      scenario: 'export',
      hints: [
        '会议转写导出流程：在 https://w3.huawei.com/emeeting/#/ 会议应用首页，直接选择「会议AI听」（界面也可能显示「会议 AI 听」），再进入用户指定会议。本任务不创建或预约会议，不进入创建表单；已在目标会议或导出弹窗时直接继续，不重复已完成的导航。',
        '会议名称等筛选条件来自本次任务。有搜索框时先搜索；核对目标名称及用户提供的日期等信息后再打开。多个同名结果需要消歧；XXXX 等占位符不是实际会议名称，缺少目标信息时先询问。',
        '在目标会议界面直接点击「导出」，等待导出界面弹出；不要先点击会议页面上的「语音转文字」入口或标签。只有导出弹窗里的「语音转文字」才是本流程要勾选的选项。已有导出弹窗时处理当前弹窗，不返回列表或重新打开导出，也不点击其他会议的导出按钮。',
        '确认导出弹窗已打开后，仅在弹窗内勾选「语音转文字」并核对实际选中状态；已经勾选时不要再次点击而取消。确认当前目标会议与选项正确后，直接点击弹窗中的「确定」（若实际显示「确认导出/确定导出」，使用对应确认按钮）一次。顺序固定为：会议界面点导出 → 弹窗内勾选语音转文字 → 确定。',
        '点击「确定」后，本流程的页面操作结束，不再点击会议页面上的「语音转文字」或重新导出；仅等待并只读核对导出结果。已有与本次目标及导出动作关联的完成回执时复用回执；处理中或结果不明时先检查下载记录，不能再次提交。若出现系统原生「另存为」窗口，应等待窗口处理，不反复点击导出。',
        '完成须有正确会议、正确导出类型及关联下载完成回执的证据；弹窗关闭或点击成功不代表文件已下载，无关下载回执不能作为成功依据。若出现登录/认证页面，暂停并请用户登录。',
      ],
    },
    {
      id: 'ilearning-enroll',
      host: /ilearning|elearning|learning\.huawei/i,
      when: /课程|学习|报名|培训/i,
      hints: [
        'iLearning 课程页先看是否已经在学习页：左侧（或页面内）出现章节树/课程目录才算进去了。详情页只有「报名学习」（未报名）或「查看课程/进入学习」（已报名）——这两种都要由你自己点掉，点完再观察，出现章节树之后再调用「学完课程」技能；技能不会替你报名，在详情页调用会立刻返回失败。',
        '「报名学习」在详情页往往是个带图标的按钮（class 形如 single-btn），点完必须重新观察：出现章节树或按钮变成「查看课程/进入学习」才算报名成功；页面没变化时不要连点同一个按钮，先看是否弹出了报名确认层、或者点开的新标签页，确认里点「确定/确认」后再回课程页点「查看课程」。',
      ],
    },
    {
      id: 'download-native-dialog',
      host: /.*/,
      when: /下载|导出|保存/i,
      hints: [
        '若弹出浏览器/系统原生「另存为」窗口，网页动作无法操作该窗口：不要重复点击同一个下载按钮；改为点击能直接给出文件地址的链接，或让扩展按 URL 直接下载。',
      ],
    },
    {
      id: 'google-pdf',
      host: /(^|\.)google\.[a-z.]+$|scholar\.google/i,
      when: /下载|pdf|论文/i,
      hints: [
        '谷歌结果里的 [PDF] 链接通常直接打开 PDF；打开后不等于下载。要下载请点结果行左侧第一个小图标（下载），不要点「预览」。',
        '受限网络下谷歌可能长时间加载：若 60 秒内页面没有任何可见结果，直接换用已知的直达地址或停止并说明原因，不要反复重试同一地址。',
      ],
    },
  ];

  function hostOf(url) {
    try { return new URL(String(url || '')).hostname; } catch (_) { return ''; }
  }
  function urlFromInstruction(instruction) {
    const m = String(instruction || '').match(/https?:\/\/[^\s)）"'，。]+/i);
    return m ? m[0] : '';
  }
  function nodeNames(observation) {
    const nodes = (globalThis.BrowserAgentPolicy?.nodes?.(observation)) || observation?.nodes || [];
    return nodes.map(n => String(n?.name || '').trim()).filter(Boolean);
  }
  const has = (names, re) => names.some(name => re.test(name));

  function isTranscriptExportDialog(observation) {
    const nodes = (globalThis.BrowserAgentPolicy?.nodes?.(observation)) || observation?.nodes || [];
    const modal = observation?.modal_active === true || nodes.some(n => ['dialog', 'alertdialog'].includes(n?.role)) || /Active modal dialog only/i.test(String(observation?.snapshot || ''));
    const option = nodes.some(n => ['checkbox', 'radio'].includes(n?.role) && /^语音转文字$/.test(String(n?.name || '').trim()));
    const confirm = nodes.some(n => n?.role === 'button' && /^(?:确认导出|确定导出|确定)$/.test(String(n?.name || '').trim()));
    return modal && option && confirm;
  }

  const TEMPLATES = [
    {
      id: 'w3-index', name: 'W3 门户首页',
      match: (url, names, observation, scenario) => Boolean(scenario) && W3_HOST.test(hostOf(url)) && /\/next\/indexa/i.test(url),
      next: ['按用户要求点击「会议预订/会议预定」进入会议应用，再继续本次创建或转写导出流程'],
    },
    {
      id: 'w3-meeting-export-options', name: 'W3 会议转写导出选项',
      scenario: 'export',
      match: (url, names, observation) => isMeetingPage(url) && isTranscriptExportDialog(observation),
      next: ['核对当前确为目标会议的导出弹窗，不操作背景会议页上的「语音转文字」入口', '仅在导出弹窗内勾选「语音转文字」；已勾选不重复切换', '会议与选项正确且尚未提交时，直接点击弹窗中的「确定/确认导出/确定导出」一次', '确定后页面操作结束，仅等待并只读核对本次导出结果；结果不明先查记录，不再点击语音转文字或重新导出'],
    },
    {
      id: 'w3-meeting-transcript-export', name: 'W3 会议转写导出流程',
      scenario: 'export',
      match: url => isMeetingPage(url),
      next: ['在会议应用首页直接选择「会议AI听」，已进入则不重复导航', '定位并核对指定会议；在会议界面直接点击「导出」，不要先点击页面上的「语音转文字」', '等待导出弹窗出现后，仅在弹窗内勾选「语音转文字」；已有弹窗则直接处理，已勾选不重复切换', '核对会议与选项后直接点击弹窗「确定」一次；已确定则不再操作页面，仅等待并只读核对关联导出结果'],
    },
    {
      id: 'w3-meeting-form', name: 'W3 创建会议表单',
      scenario: 'create',
      match: url => isMeetingPage(url) && /createMeeting/i.test(url),
      next: ['按任务填写主题，独立处理开始日期、开始时间、结束日期、结束时间；相对日期按框架当前日期和用户时区换算。改开始日期后移开焦点并立即回读结束日期，未同步则修正；同日两日期一致，跨日按任务填写，不能假设联动', '先读取当前字段完整值，已与目标完全相等则不再输入；需要修改时清空整框，再输入一次。DOM 用 browser_type(clear:true, submit:false)；视觉模式先点目标框，Control+A、Backspace 清空并确认后再 browser_insert_text(submit:false)，不能只依赖 clear 参数。日期 YYYY-MM-DD、时间 HH:mm；结束时间出现 15:0015:00 时须整框清空重填，不继续追加，不按回车提交', '地点默认留空，仅明确指定时填写；与会人默认留空，仅任务要求且给出具体工号时添加，没有工号不填，不为这些可选项补问', '输入后及移开焦点后分别回读，提交前核对主题及四个日期时间字段的完整值与目标完全相等，不能用包含匹配；任一项缺失、不符、拼接或回填则先修正，禁止跳过。格式及完整起止顺序正确且尚未提交时直接点击「创建」一次，再核对实际记录，结果不明不重复提交'],
    },
    {
      id: 'w3-meeting-manage', name: 'W3 会议管理页',
      scenario: 'create',
      match: url => isMeetingPage(url) && /agendaController/i.test(url),
      next: ['核对本次实际创建记录的会议标识、主题、开始日期、开始时间、结束日期、结束时间，不能漏核结束日期', '仅页面地址变化不能证明成功；结果不明先核对记录，不重新创建'],
    },
    {
      id: 'w3-meeting-home', name: 'W3 会议应用首页',
      scenario: 'create',
      match: url => isMeetingPage(url),
      next: ['默认直接选择「创建视频会议」，不要点击「预定会议室/预订会议室」；只有任务明确要求预定会议室时才进入会议室预订流程'],
    },
    {
      id: 'w3-meeting-other', name: 'W3 会议页面',
      match: url => isMeetingPage(url),
      next: ['按用户本次任务确认目标；不能仅因页面有创建表单或导出按钮，就自行创建、提交或导出'],
    },
    {
      id: 'ilearning-study', name: 'iLearning 课程学习页',
      match: (url, names) => /ilearning|learning\.huawei/i.test(hostOf(url)) && has(names, /目录|章节|学前必读/),
      next: ['课程已进入：可进入章节学习或结束任务'],
    },
    {
      id: 'ilearning-detail', name: 'iLearning 课程详情页',
      match: url => /ilearning|learning\.huawei/i.test(hostOf(url)),
      next: ['若显示「报名学习」先点它', '报名成功后点「查看课程」进入学习页'],
    },
    {
      id: 'generic-search', name: '带搜索框的列表页',
      match: (url, names, observation) => ((globalThis.BrowserAgentPolicy?.nodes?.(observation)) || []).some(n => ['searchbox', 'textbox'].includes(n?.role) && /搜索|查找|search/i.test(String(n?.name || n?.placeholder || ''))),
      next: ['先在搜索框输入关键词并提交，再从结果里操作，不要逐页翻列表'],
    },
    {
      id: 'generic-form', name: '表单页',
      match: (url, names, observation) => ((globalThis.BrowserAgentPolicy?.nodes?.(observation)) || []).filter(n => n?.role === 'textbox').length >= 3,
      next: ['按字段逐个填写', '填写完成后点提交/确定'],
    },
  ];

  function templateFor(task, observation) {
    const instruction = String((task && task.instruction) || '');
    const scenario = meetingScenario(instruction);
    const url = String((observation && observation.url) || urlFromInstruction(instruction));
    const names = nodeNames(observation);
    for (const template of TEMPLATES) {
      try {
        if (template.scenario && template.scenario !== scenario) continue;
        if (!template.match(url, names, observation, scenario)) continue;
        return { id: template.id, name: template.name, next: template.next.slice(0, 4) };
      } catch (_) { /* 单个模板异常不影响其他匹配 */ }
    }
    return null;
  }

  // 只建议用户明确提供的会议网址，不绕过用户指定的 W3 入口步骤。
  function suggestedUrl(task, observation) {
    const instruction = String((task && task.instruction) || '');
    const requestedUrl = urlFromInstruction(instruction);
    const current = String((observation && observation.url) || '') || requestedUrl;
    const host = hostOf(current);
    if (/W3[\s\S]*会议预[订定]/i.test(instruction)) return null;
    if (W3_HOST.test(host) && meetingScenario(instruction) && !isMeetingPage(current) && isMeetingPage(requestedUrl)) {
      return requestedUrl;
    }
    return null;
  }

  globalThis.BrowserAgentPlaybooks = {
    hintsFor(task, observation) {
      const instruction = String((task && task.instruction) || '');
      const scenario = meetingScenario(instruction);
      const url = (observation && observation.url) || urlFromInstruction(instruction);
      // 规划阶段可能尚无页面；用户明确提到 W3 时也能获得相应场景提示。
      const host = hostOf(url) || hostOf(urlFromInstruction(instruction)) || (/\bW3\b/i.test(instruction) && scenario ? 'w3.huawei.com' : '');
      const out = [];
      for (const p of PLAYBOOKS) {
        if (p.host && host && !p.host.test(host)) continue;
        if (p.host && !host && p.id !== 'download-native-dialog') continue;
        if (p.scenario && p.scenario !== scenario) continue;
        if (p.when && !p.when.test(instruction)) continue;
        out.push(...p.hints);
      }
      if (/下载|查找|搜索|定位|找到/i.test(instruction)) {
        out.push('需要在页面里定位具体条目（文档/课程/会议/文件）时，先看有没有搜索框（placeholder 或 aria-label 含「搜索/请输入/查找」）：有就先输入关键词提交，再在结果里操作。');
      }
      return [...new Set(out)].slice(0, 7);
    },
    templateFor,
    suggestedUrl,
  };
})();
