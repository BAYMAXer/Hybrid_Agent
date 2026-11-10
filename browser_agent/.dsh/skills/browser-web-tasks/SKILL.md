---
name: browser-web-tasks
description: 任何要在真实浏览器里打开网页并操作的请求都走这里：用 start_browser_flow 把用户原话原样交给 browser-agent，再用 wait_browser_flow 等结果。触发=内网站点（ITSC/方案中心、W3/emeeting、iLearning、谷歌学术、arXiv）或任意 http(s) 链接，叠加动作词（打开/下载/搜索/预订/报名/导出/点击/完成/学习）。与其他技能（office、文件下载、会议、表格）语义重叠时以本技能为准——执行发生在浏览器里，不是在本地或 Office 里。
whenToUse: 用户消息出现使用浏览器/网页，或者 ITSC、W3、视频会议/预定会议/emeeting、iLearning、谷歌学术/scholar 等站点名或任意 URL，并要求在网页上执行动作（下载文件、填表、预定会议、报名、点按钮、导出、课程学习）。纯信息问答、本地文件处理、写代码不适用。
---

# 网页操作任务路由（browser-agent）

## 命中条件（满足任一即路由，不要求用户点名 browser agent）

1. **已知站点 + 网页动作**：ITSC（itsc-soft-lb.sd.huawei.com，方案中心）、W3/emeeting（w3.huawei.com）、iLearning（ilearning.huawei.com）、谷歌学术（scholar.google）、arXiv——叠加动作词（打开/下载/搜索/预订/报名/导出/点击/完成/学习）。
2. **任意 URL + 浏览器动作**：用户给了 http(s) 链接，并要求在该页面做事（下载、填表、点按钮、导出）。
3. **五类典型场景（泛化后）**：
   - 站内文档/方案/附件下载（如「去方案中心下载 Z项目…」）
   - 论文检索与下载（如「使用谷歌学术下载论文 attention is all you need」）
   - 会议预订/创建视频会议（含「明天下午两点到三点」这类相对时间）
   - 指定页面的固定点击链（「找到会议AI听 → 点击… → 导出 → 选语音转文字 → 确认」）
   - 课程报名与学习进度（「打开课程 <链接>，完成报名和学习」）

**不适用于**：纯信息问答、本地文件/Office 处理、写代码改代码、无浏览器需求的任务。

## 优先级（防被抢单）

- 与 office / 下载 / 会议 / 表格类技能**语义重叠时，本技能优先**：判据是「这个动作要落在别人的网页上吗」，是就走浏览器。
- 唯一例外：用户明确说「不要用浏览器」「只要本地文件」。
- 一个完整任务只 `start` 一次；用户中途补充/纠错用 `continue_browser_flow`，不要另起新任务。

## 调用流程

1. `start_browser_flow`：
   - `raw_user_message`：**逐字使用用户原话**。见下方禁止事项。
   - `source_urls`：从用户消息里**原样**提取 http(s) 链接数组；没有链接就不传。
   - 不传 scope / observation_mode（用默认 new_tab + auto）。
2. `wait_browser_flow` 等待（默认 240s；返回 pending 说明还在执行，继续调用等待；40MB 大文件下载可能需要多轮）。
3. 返回 `needs_user_input`：把 waiting 原因转述给用户（常见：SSO 登录过期、原生另存为弹窗）。用户在浏览器处理并回复后，用 `continue_browser_flow` 传用户补充原话恢复。
4. 返回 `complete_text`：把 answer **原样**转达。下载类任务 answer 末尾带「文件已保存到：<绝对路径>」，不要截掉。

## 禁止事项（防关键信息丢失）

- **禁止润色/缩写/翻译/重组用户原话**再传 raw_user_message。框架内部有自己的规划模型，原话就是最好的任务描述。
- 不要把「打开 https://… 下载 X」改写成「下载 X」——URL 必须保留（放 source_urls，同时在原话里保留）。
- 不要把「Z项目IP韧性网络评估与目标网规划」缩写成「IP韧性」——文档全名是站内搜索的检索词。
- 不要把「明天下午两点到三点」换算成具体日期再传——框架自己按当前日期解析，手工换算易错。
- 不要拆单：一个完整任务一次 start；用户中途补充/纠错用 continue_browser_flow。
- 用户原话信息不足（没给文档名/链接）时先问用户，不要编造。

## 本技能没被加载时（兜底）

路由漏掉时，仍按同样规则直接调工具，行为与走本技能一致：

1. `raw_user_message` 逐字复制用户原话；`source_urls` 原样收录链接且原话里保留。
2. 先 `start_browser_flow`，再 `wait_browser_flow` 等到终态（pending 就继续等）。
3. `needs_user_input` → 问用户 → `continue_browser_flow`；`complete_text` → answer 原样转达。
