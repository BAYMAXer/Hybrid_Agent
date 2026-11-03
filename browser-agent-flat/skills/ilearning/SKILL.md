---
name: ilearning
description: 帮用户自动完成 iLearning（华为学习平台）的整门课程。仅当用户明确要求「学完/刷完/刷课/完成这门课/完成本课/上完/完成整门课」时使用；只要「报名」「进入学习页」等部分要求不适用（按普通网页任务执行）。由扩展在用户当前浏览器的课程标签页内直接执行，课程记到用户自己的账号。
---

# iLearning 课程自动完成

由**扩展自身**在当前课程标签页里直接执行（chrome.debugger / CDP，无 Playwright、无外部进程）。
核心逻辑封装在 `complete_course.js`（注册进 `globalThis.__skillScripts['ilearning']`，由 `background.js` 的 `performSkill` 经 `page-shim.js` 垫片调用）。
你只做一件事：**在课程页上派发 `skill:ilearning` 工具**。不要自己现编翻页/答题逻辑。

## 执行流程

1. 确认已打开用户给的课程 URL 且已登录（未登录让用户本人登录后再派发）；
2. 决策模型选择 `skill:ilearning` 工具后，脚本接管当前标签页，阻塞执行至整门课跑完；
3. 期间**禁止**调用任何浏览器工具（`browser_wait_for` / `browser_snapshot` 等）——它们会打断脚本；
4. 脚本日志经 `console.log` 转发进任务 log（`[ok] 章节` / `[playlist] 段数` / `[quiz]` / `[retry-full]` 等），可从任务记录实时查看进度；
5. 跑几分钟到几十分钟是正常的（长视频受平台真实观看时长限制），耐心等。

## 报告结果

脚本跑完返回一个结果对象，**直接按它报告，不要再复查**：

- `ok: true` → 报告"已完成全部 X/Y 章"。
- `ok: false` → 报告 `completedAfter/total`、`remaining`（未通过章节）、`failed`、`stoppedReason`。
- `stoppedReason === 'login'` → 让用户先登录再重试。

## 注意

- 脚本已含全部细节：目录扫描、绿勾检测、视频快进+降速重播、**多视频小节逐段播完（播放列表自动换源检测）**、PDF 内部滚动、Qwen 答题、问卷填写、逐章验证。不要自己额外操作。
- 视频章节若重播后仍无绿勾，是平台"真实观看时长"防作弊，属正常限制，如实报告。
- 全程只用用户自己的浏览器，不切换账号。
