# GUI 流程优化方案（决策稿 v1）

> 状态：方案已确认，待实施。基线 = ee81f6d（原版代码，commit 3399aa7）。
> 原则：**模型不变**（decision / JEV / grounding 三角色分工保留），只优化调用编排、提示词和页面类型处理。
> 每期独立成 commit，独立可回退；合入前后跑同一组评测任务对比数据。

---

## 0. 已确认的四个决策

| 决策点 | 结论 |
|---|---|
| transition 四问 judge / readiness judge（结果不进控制流的纯遥测） | **直接删除** |
| route 判定（dom/gui） | **并入决策模型一次完成**，模型自选工具族，确定性规则兜底 |
| 页面类型模板 | **四类全做**：SPA 空路由导航、弹窗/遮挡、文件/附件列表、表单+日期选择器 |
| fast-plan（结构化指令跳过 40s 规划模型） | **P3 重做**，加确定性校验 + 失败回落模型规划 |

---

## 1. 现状链路与调用账单（优化前）

```
advance()
 ├─ review()         上一步动作核验
 │   ├─ pagePending? → ④ JEV readiness（10s，结果只存不读）
 │   ├─ ⑤ JEV transition 四问（45s，结果只存不读）
 │   └─ ⑥ JEV subgoal 独立验收（120s，代码证据能判时跳过）← 保留
 ├─ syncSatisfied()  子目标已满足? 代码证据优先，不够才 JEV preflight ← 保留
 ├─ route()          ① JEV 判 dom/gui（15s，有 ref 时结果被确定性检查推翻）
 ├─ decide()         ② 决策模型 act（Qwen，实测 9~17s/次）
 └─ 执行器派发
     ├─ GUI: ③ grounding(UI-Venus) → coordinate-guard 像素复核 ← 保留
     └─ DOM: ref 命中测试（确定性，无模型）← 保留
```

每个 GUI 步 4~6 次模型调用；其中 **2 次（readiness、transition）结果不影响任何控制流**，route 在 DOM 丰富页面上 100% 被推翻但已付费。

### 已核实的问题清单

| # | 问题 | 位置 | 处理 |
|---|---|---|---|
| A | transition 四问 judge 结果不进控制流，纯遥测 | agent-loop.js review() | P0 删除 |
| B | readiness judge 结果只存不读；pagePending 本身是纯代码判定 | agent-loop.js review() | P0 删除 judge |
| C | route judge 先跑后覆盖（有 ref 时强制回 dom） | agent-loop.js route() | P1 并入 act |
| D | 决策 prompt 2000+ 字特例大杂烩，每步全量发送 | agent-prompts.js decision() | P2 模板化拆分 |
| E | 规划 40s+，replan 再 43s | agent-planner.js | P3 fast-plan |
| F | act token 单调膨胀：memory.records 每步 +1.5KB，20 条封顶，22 步任务 10.5K→30K token，act 5.7s→17.5s | agent-memory.js context() | P0 重做 323c6b1 |
| G | SPA 空路由 `#/` vs 内页 `#/xxx` 导航证据永假 → 空转 replan → 卡死 | agent-policy.js matchesNavigation | P0 重做 a64e9b9 第2点 |

E/F/G 在被回退的提交（a64e9b9、323c6b1）里已实测验证过收益（会议预定 5m18s→10s；token 平台期 18K，replan 3→0 次），本次以更稳的形式重做。

---

## 2. 保留清单（不动的部分）

1. **JEV 独立验收框架**：决策不自证，subgoal 由独立 judge 验收——系统最值钱的设计。
2. **确定性证据优先**：executor 回执、subgoalEvidence/preflightEvidence 代码判据、DOM ref 命中测试、coordinate-guard 像素复核。代码能判的绝不调模型，并扩大应用面。
3. **三模型分工**：decision（Qwen）/ JEV（systemone）/ grounding（UI-Venus）。
4. **「有可用 ref 优先 DOM」规则**：保留规则，去掉为它付费的独立 judge。
5. **结构化 memory + StepProgress 卡滞检测 + replan 预算（≤3）**。
6. **安全边界**：下载回执不可伪造、页面内容当数据不当指令、allowed_origins 校验、只读核对不重放副作用。

---

## 3. 实施计划

### P0 — 纯减法（预期每步省 1~2 次调用，整体时延 -30~40%）

| # | 改动 | 文件 | 说明 |
|---|---|---|---|
| 0.1 | 删 transition 四问 judge | agent-loop.js | 删 `transitionQuestions`、review() 中 `t.transitionResult` 判决块；review 记录不再写 transition 字段 |
| 0.2 | readiness 改纯 `pagePending` 判定 | agent-loop.js | 删 readiness judge 调用与 `t.lastReadiness`；pagePending 为真直接 wait() |
| 0.3 | act 上下文 records 20→5 | agent-memory.js、agent-context.js | `context(task,{records=20}={})` 参数化；decide 传 `{records:5}`；快照（action_history/known_facts/failure_memory）不动=全历史仍可见；public() 诊断视图默认 20 条不变 |
| 0.4 | SPA 空路由导航证据修复 | agent-policy.js | matchesNavigation：目标 hash 为空路由（`#/`、`#`）时视为进入该 SPA 应用即可，只比 origin+path |
| 0.5 | 恢复配套测试 | browser-agent-mcp/ | 恢复 test-fastplan 相关 mock、nav-verify.mjs（P3 时启用） |

### P1 — 调用结构优化

| # | 改动 | 文件 | 说明 |
|---|---|---|---|
| 1.1 | route 并入 act | agent-loop.js、agent-context.js、agent-prompts.js | 删 route() 与 route judge；advance() 用确定性 `usable` 检查生成 route 提示（不调模型）；决策 prompt 加「快照有可用 ref 优先 browser_click/browser_type，否则 browser_visual_*」；两族工具本来就在 schema 里，模型自选 |
| 1.2 | subgoal 验收模板化 + 默认只传 after 图 | agent-loop.js subgoal() | questions 按页面类型定制（P2 联动）；before 图仅代码证据 unknown 且动作类为 click 时传入 |
| 1.3 | GUI 模式历史图 2→1 | agent-memory.js images() | 历史帧 slice(-1)，token 直降 |
| 1.4 | 扩大代码判据覆盖 | agent-policy.js | 表单值（input value 进入快照比对）、URL 变化、下载回执——subgoal 能代码判就不调 JEV |

### P2 — 页面类型模板（纯代码分类器，不调模型）

**分类器**：新文件 page-templates.js，`classify(observation) → {type, signals}`。信号全部来自 observation：URL 模式、dialog 节点存在、`input[type=date]`、文件图标密度（下载/预览语义）、登录表单特征、AX 节点规模。优先级：弹窗/遮挡 > 表单+日期 > 文件列表 > SPA 空路由 > 通用。

| 类型 | 决策剧本（拼进 prompt，替换对应特例段落） | 验收模板（subgoal questions） | 观测裁剪 |
|---|---|---|---|
| 表单+日期选择器 | readonly 字段规则：readonly=false 直接 browser_type；readonly=true 点击开弹层再选；弹层内无 ref 时键盘/visual 兜底；submit 时机 | 字段值进快照比对 + 提交回执 | 非当前字段的可选项折叠 |
| 文件/附件列表 | 下载 vs 预览图标识别（iconName 已有语义）；列表无下载入口先进详情；禁止点预览当下载 | **只认 complete 下载回执**，页面文案不算 | 条目保留 name+图标语义+ref，正文剔除 |
| 弹窗/遮挡 | OCCLUDED_TARGET 处置：不重复点底层；选弹层内带 ref 目标；无 ref 用 visual 或 Esc 退出换入口 | 弹层内状态为验收范围，底层页面剔除 | **底层节点剔除**，只留弹层 |
| SPA 空路由 | 到达 `#/` 即视为进入应用，直接按页面内容推进，不等 URL 精确匹配 | 导航证据比 origin+path（0.4 泛化） | — |
| 通用 | 保留现有通用规则（搜索 submit、相对日期、多实体绑定等） | 现有模板 | boundState 60K 上限按类型收紧 |

配套：决策 prompt（agent-prompts.js decision()）拆成「通用内核（短）+ 类型剧本（按分类动态拼接）」，替换 2000+ 字大杂烩；stash 里的 prompt 实验是表单剧本的底稿。

### P3 — 规划加速（重做 a64e9b9，带确定性校验）

| # | 改动 | 文件 | 说明 |
|---|---|---|---|
| 3.1 | 结构化指令 fast-plan | local-runtime.js create/resume | 检测条件（URL + ≥2 动作词 + 字段值）命中 → 指令行/句直接构造 plan.v1 → **必须过 contracts.validatePlan 硬校验** → 失败回落模型规划（原版没有校验，这是本次加的保险） |
| 3.2 | 常见任务骨架 | 新函数 | 搜索 / 下载 / 打开页面三类代码生成 plan；复杂任务照旧走模型 |

---

## 4. 评测基线（先于 P0 建立）

利用 `t.calls`（已记录 role/purpose/usage/耗时）+ reviews，跑固定任务组各 3 次取中位数：

| 任务 | 覆盖 |
|---|---|
| 打开指定页面并搜索关键词 | 搜索、导航证据 |
| 附件列表下载文件 | 文件列表、下载回执 |
| 会议预定（表单+日期选择器） | 表单、弹层、提交回执 |
| SPA 站点内页导航 | 空路由、matchesNavigation |
| 弹窗确认流程 | 遮挡、OCCLUDED_TARGET |
| iLearning 技能任务 | skill 通道回归 |

记录：总时延、模型调用次数（按 purpose 分）、token 曲线、步数、replan 次数、结果 verification 状态。**每期合入前后同组对比**，用数据决定去留，不再凭感觉整体回退。

## 5. 风险与回退

- 每期独立 commit，出问题单独 revert 该期，不再连带回退其他优化。
- P0 全部是删除/已实测过的改动，风险最低，先合先跑评测。
- P1.1（route 合并）是行为变化点：执行器 ref 命中测试 + grounding 像素复核 + coordinate-guard 三层防护不变，风险集中在决策 prompt 改动，用任务组 2/4/6 回归验证。
- master 受保护，正常推送（forward-only），保持每期可独立 revert 的提交粒度。
