/* 站点流程知识（Site Playbooks）：按目标站点 + 任务关键词注入「下一步该点哪里」的提示。
 * 只提供提示文本，不改变动作权限；不依赖 Chrome API，可在 SW 与测试环境复用。 */
(() => {
  'use strict';

  const PLAYBOOKS = [
    {
      id: 'itsc-search',
      host: /(^|\.)itsc-soft-lb\.sd\.huawei\.com$/i,
      when: /下载|文档|方案|查找|搜索/i,
      hints: [
        '方案中心页面顶部/列表上方有搜索框：查找指定文档时，先在搜索框输入文档名关键词并提交，再从搜索结果里下载，不要逐页翻列表。',
        '搜索结果每行右侧通常有「下载」和「预览」两个入口：下载任务点「下载」，不要点文件名本身或「预览」。',
      ],
    },
    {
      id: 'w3-meeting',
      host: /(^|\.)w3\.huawei\.com$/i,
      when: /会议|预订|预定|视频会议/i,
      hints: [
        'W3 会议预订固定路径：在 https://w3.huawei.com/next/indexa.html 的顶部导航栏点「会议预订」入口，会进入 https://w3.huawei.com/emeeting/#/ （会议应用首页）。',
        '进入 emeeting 后，点「创建视频会议」（或「预约会议」）按钮进入创建表单，不要在首页用搜索框找入口。',
        'W3 用 iauth 单点登录：若进入模块时被跳到 iauth/#/ 等认证页，说明会话已失效——必须暂停并请用户登录，不要在认证页上继续点击或反复导航。',
        '时间选择：日期/时间框常是只读选择器，先点开日历再点具体日期与时段，不要用输入框直接打字。',
        '在 /emeeting/#/createMeeting 表单里：先填「主题」=GUI Agent；日期选 2026-10-31；开始时间 14:00、结束时间 15:00。若日期框可编辑就直接输入 2026-10-31 再点确认；点选日历后必须点「确定/OK」让选择落回输入框，再核对输入框里的值是否变成目标日期时间。',
        '已经停在 createMeeting 表单时不要重新导航回首页或重复点「会议预订」；只处理表单内字段。同一控件连续两次选择后值都没变，就换一种方式（直接输入→确认），不要反复点同一个日期单元格。',
        '若点「会议预订」后新标签被拦截、页面仍停在首页，不要反复点击：直接用 browser_navigate 打开 https://w3.huawei.com/emeeting/#/ 进入会议应用。',
      ],
    },
    {
      id: 'ilearning-enroll',
      host: /ilearning|elearning|learning\.huawei/i,
      when: /课程|学习|报名|培训/i,
      hints: [
        'iLearning 课程页：若页面显示「报名学习」，先点它完成报名；报名成功后会出现「查看课程」，必须再点「查看课程」进入学习页，课程目录才会出现。',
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

  globalThis.BrowserAgentPlaybooks = {
    hintsFor(task, observation) {
      const instruction = String((task && task.instruction) || '');
      const url = (observation && observation.url) || urlFromInstruction(instruction);
      const host = hostOf(url);
      const out = [];
      for (const p of PLAYBOOKS) {
        if (p.host && host && !p.host.test(host)) continue;
        if (p.host && !host && p.id !== 'download-native-dialog') continue;
        if (p.when && !p.when.test(instruction)) continue;
        out.push(...p.hints);
      }
      if (/下载|查找|搜索|定位|找到/i.test(instruction)) {
        out.push('需要在页面里定位具体条目（文档/课程/会议/文件）时，先看有没有搜索框（placeholder 或 aria-label 含「搜索/请输入/查找」）：有就先输入关键词提交，再在结果里操作。');
      }
      return [...new Set(out)].slice(0, 6);
    },
  };
})();
