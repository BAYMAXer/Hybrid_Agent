# GUI 流程基线评测报告（2026-10-30）

> 基线版本：`ee81f6d` 原版代码（commit 3399aa7）
> 通道：直连扩展（自建 WS 服务端 17903，绕开 MCP 端口争用）+ 早期 MCP 通道对照
> 模型：decision=Qwen3.6-27B / verification=d3-flash(systemone) / grounding=UI-Venus-2-9B

---

## 一、总览

| 任务 | 结果 | 耗时 | 步数 | 模型调用 | 失败原因（归因） |
|---|---|---|---|---|---|
| T1 方案中心下载文档 | ❌ WAIT_USER | 2.35min | 4 | 15 | `OCCLUDED_TARGET`：门户有遮挡层，点发后效果不确定 → 暂停等用户 |
| T2 谷歌搜索下载论文 | ❌ 卡死/暂停 | 5~12min | 12(停滞) | 51 | Google 在受限网络不可达：页面 loading 空转，无新模型调用；另一跑 `capture_failed` |
| T3 W3 会议预订 | ❌ WAIT_USER | 4.9min | 9 | 35 | `capture_failed / observe_after_action`：动作后截图失败；早前另一跑 `NO_HISTORY_ENTRY`（SPA 里按了浏览器后退） |
| T4 会议AI听导出 | ✅ PASS ×2 | 2.65min | 5 | 23 | 真实下载回执：语音转文字 docx 26.9KB，verification passed |
| T5 iLearning 课程 | ❌ WAIT_USER | 1.1~4.3min | 1~2 | 3~7 | `EXECUTION_INTERRUPTED`：派发阶段上下文消失（课程页 SSO 跳转/iframe），3 次复现 |

**成功率 1/5（20%），任务 T4 可复现通过。**

---

## 二、调用账单（P0 优化的直接证据）

### T1（4 步 15 次调用）
| purpose | 次数 | 总耗时 | 单次均值 |
|---|---|---|---|
| route（dom/gui 判决） | 4 | 2.7s | 0.68s |
| act（决策） | 4 | 32.0s | 8.0s |
| subgoal（独立验收） | 3 | 3.9s | 1.3s |
| action（transition 四问） | 3 | 15.2s | 5.1s |
| plan | 1 | 28.7s | 28.7s |

**关键数据：**
- **act 输入 token 曲线：9.4K → 15.3K → 18.0K → 21.3K**（4 步翻 2.3 倍，证实 memory.records 膨胀）
- **transition 四问 judge 单次输入 31K → 39.9K → 42K token**，输出 0（systemone），~5s/次，**结果不进任何控制流**
- route 每步 1 次，0.68s/次，纯开销（有可用 ref 时结果本可确定性判定）

### T3（9 步 35 次调用，4.9 分钟）
| purpose | 次数 | 总耗时 |
|---|---|---|
| act | 9 | 100.3s（11.1s/次） |
| route | 9 | 6.1s |
| action（transition） | 7 | 31.6s |
| subgoal | 7 | 12.0s |
| plan | 1 | 40.6s |
| replan | 1 | 41.3s |
| grounding | 1 | 1.4s |

### T4（5 步 23 次调用，PASS）
| purpose | 次数 | 总耗时 |
|---|---|---|
| act | 6 | 50.5s |
| route | 5 | 3.0s |
| action（transition） | 5 | 19.5s |
| subgoal | 5 | 8.1s |
| plan | 1 | 37.7s |
| task（终验） | 1 | 1.1s |

**规律：每步 4~5 次模型调用，其中 2 次（route、action）对控制流零贡献。**

### T2（谷歌学术版，10 步 43 次调用）
act 12 次 / route 11 / action 9 / subgoal 9 / plan 1 / replan 1 —— **replan 16s，act 累计 82.7s**。

---

## 三、失败根因（按影响面排序）

### 1. 截图观测依赖 `captureVisibleTab`（系统性，T2/T3 必中）
`browser-service.js:72/80` 用 `chrome.tabs.captureVisibleTab(windowId)`——**只能截「窗口内可见的活动标签」**。任务标签是 `new_tab` 后台标签（active:false），一旦窗口失焦/被切走/最小化，截图失败 → `capture_failed / observe_after_action` → **直接暂停等用户**。
代码里其实已有可用的 CDP 方案（`native-browser.js:88 Page.captureScreenshot fromSurface:true`，后台标签可截），但主观测链路没用。
**→ P2 优先级应提升：观测截图切 CDP，或前台化任务窗口。**

### 2. SPA 里的导航/历史语义缺模板（T3）
- `NO_HISTORY_ENTRY`：决策模型在 SPA（hash 路由）里选择「浏览器后退」纠正路径，但无历史条目 → 暂停。SPA 内应用页面内入口，不应依赖 browser_back。
- 空路由 `#/` 与内页 `#/xxx` 的导航证据严格比对问题（昨天 a64e9b9 修过被回退）→ 空转 replan。
**→ P2「SPA 空路由导航」模板 + 保留 `matchesNavigation` 修复。**

### 3. 遮挡层没有处理剧本（T1）
ITSC 门户弹出/公告层遮挡目标 → executor 判定 `OCCLUDED_TARGET`、不确定是否派发 → 暂停。「不确定派发」的保守是对的，但**缺少「识别弹层 → 关闭弹层/改点弹层内目标 → 重新观察」的自动化路径**，直接交给用户。
**→ P2「弹窗/遮挡」模板。**

### 4. 无进展时不主动止损（T2）
Google 不可达 → 页面 readyState 长期 loading → agent 每 1s 重观察但**无模型调用、无步进**，一直耗到 30 分钟总预算。需要「N 分钟无进展 → 主动失败/换策略」的看门狗。

### 5. 课程页 EXECUTION_INTERRUPTED（T5，3 次复现）
派发阶段抛无错误码异常，兜底为 `EXECUTION_INTERRUPTED`——最可能是课程页登录/SSO 跳转或 iframe 导致执行上下文消失。需要区分「跳转导致」并允许重新定位，而不是整体暂停。

### 6. 规划慢（每次 plan 25~40s，replan 再 +16~41s）
T4 的 23 次调用里 plan 占 37.7s（单次最长项）。结构化指令 fast-plan 的收益点依然成立。

---

## 四、与优化方案的对应（数据支持）

| 方案项 | 现状证据 | 预期 |
|---|---|---|
| P0 删 transition 四问 judge | 每步 1 次、5s、31~42K token、零控制流影响 | 每步 -1 次调用，token 大幅下降 |
| P0 删 readiness judge | 结果只存不读 | 加载期每轮 -1 次 |
| P0/P1 route 合并进 act | 每步 1 次、0.68s、有 ref 时被推翻 | 每步 -1 次调用 |
| P0 records 20→5 | act token 4 步翻 2.3 倍 | 曲线压平，act 稳定 9~10s |
| P1 subgoal 只传 after 图 | 双图 1.3s/次 | 省 token |
| P2 弹窗/遮挡模板 | T1 OCCLUDED_TARGET | 自动关弹层继续 |
| P2 SPA 模板 | T3 NO_HISTORY_ENTRY / 空路由 | 不空转 |
| P2 文件列表/下载 | T4 已 PASS（说明下载链路成熟），T1 下载未验证 | 保持 |
| P3 fast-plan | plan 25~40s/任务 | 首步秒级 |
| **新增：观测截图切 CDP** | T2/T3 capture_failed | 后台标签也能观测 |
| **新增：无进展看门狗** | T2 空转 30 分钟 | 5 分钟无进展主动止损 |

---

## 五、评测方法（可复用）

- `browser-agent-mcp/run-direct.mjs`：自建 WS 服务端（默认 17903），直连扩展，逐任务跑批，结果写 `baseline-results.jsonl`
- `browser-agent-mcp/run-baseline.mjs`：经 MCP 服务的对照通道（易受端口争用影响）
- 扩展端口：`command-bridge.js` `BRIDGE_WS_PORT=17903`（**测试期临时值，正式环境需改回 17902**）
- 每任务记录：result/耗时/步数/调用次数与 role+purpose 构成/token 用量/失败原因/下载回执
