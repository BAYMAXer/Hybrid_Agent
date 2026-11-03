# iLearning 自动完成 Skill

帮用户自动完成 iLearning（华为学习平台）课程。由**扩展自身**在用户当前浏览器的课程标签页内直接执行（chrome.debugger / CDP 页面垫片），课程记到用户自己的账号。

## 目录结构

```
skills/ilearning/
├── SKILL.md                   # skill 说明：指导 agent 如何派发（课程页上直接调用 skill:ilearning）
├── complete_course.js         # 核心脚本：注册进 __skillScripts，由 background.js performSkill 经 page-shim 执行
└── README.md                  # 本文件
```

- `complete_course.js` 封装了全部刷课逻辑：扫目录、逐章处理视频/文档/文本/测验/考试/问卷、**多视频小节逐段播完（ended 后检测播放列表自动换源）**、验证绿勾、进度统计。
- `SKILL.md` 只做编排，**不让 agent 自己现编操作**——它只负责在课程页派发 `skill:ilearning` 工具、报告结果。

## 原理（为什么课程记到自己的账号）

扩展直接操作用户本人日常用的 Chrome 里的课程标签页，登录态就是用户自己的账号。脚本经 `page-shim.js`（CDP → Playwright page 接口垫片）在标签页内执行，不需要 Playwright、不需要外部进程。

## 使用

对 agent 说：

> 帮我学完 https://ilearning.huawei.com/course/100000/application-learn/CNE202308101128048-734?...

agent 会：

1. 打开课程页（未登录提示用户本人登录一次）；
2. 决策模型选择 `skill:ilearning`，脚本接管当前标签页从头跑完课程；
3. 返回 `{ ok, completedAfter, total, remaining, failed }`，agent 如实汇报。

## 已知限制

- 视频章节：平台有"真实观看时长"防作弊，快进未标记完成时脚本会自动降 1x 重播；多视频小节会先逐段补播剩余视频再考虑重播；若仍无绿勾属正常限制。
- 测验/考试：答题请求由扩展转发到决策模型网关（见 background.js `skillAnswerFetch`）。
