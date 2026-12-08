# Jev 优化 A/B 实验报告（本地验证，未合入）

日期：2026-12-08 ｜ 实验：关闭每步 action_transition Jev 调用

## 实验设计

- **开关**：`GUI_AGENT_JEV_TRANSITION=0`（本地新增，runtime_settings 透传到
  DecisionJudgeConfig.transition_diagnostics，控制 `_parallel_action_review`
  是否发起每步四问）
- **A 组（基线）**：transition 开启，取历史任务（012: dfbfbed80819 等）
- **B 组（实验）**：transition 关闭，今天本机跑 012/013/016 三条
  （49120ea1bae8 / cb98b14ab1d4 / 911a3a59f880）
- 已核实 B 组事件流中 `action_transition` 调用数为 0（关闭生效），
  保留 task_routing / mode_selection / step_review

## 结果

### 任务级（3 条全 succeeded，质量未降）

| 用例 | A 基线 | B（transition 关） |
|---|---|---|
| 012 wiki | 14-25 步 / 315-632s | **10 步 / 198s** |
| 013 iBUY | 10-14 步 / 144-260s | 12 步 / 259s |
| 016 CloudTest | 13-29 步 / 342-613s | 13 步 / 663s（站点本次导出慢） |

### 模型调用级（干净口径，避开站点噪声）

| 指标 | A 组 | B 组 | 变化 |
|---|---|---|---|
| **Jev 调用数** | 73 | 66 | -10% |
| **Jev 总耗时** | 181s | 118s | **-35%** |
| **Jev 占墙钟** | 29% | **11%** | **-18pp** |
| Jev 单次均值 | 2.48s | 1.79s | -28% |
| 决策调用数 | 36 | 37 | 持平 |
| 决策总耗时 | 360s | 306s | -15% |

## 结论

1. **省时显著且干净**：Jev 耗时降 35%、占墙钟从 29% 降到 11%；
   决策耗时也降了 15%（每步少等 Jev 四问并行窗口的汇合）。
2. **质量没有明显回归**：3 条全部 succeeded、步数无恶化（012 还显著变好），
   文件验收（files_verified）照常生效——transition 本来就是"辅助诊断"
   （routing 提示/replan 建议），不是完成判定的权威路径。
3. 单次实验有噪声（016 站点导出慢、013 略涨），需要全量 16 条回归确认。

## 建议后续（未做，等决策）

1. 全量 16 条 A/B（各跑一遍）确认质量无回归；
2. 若确认，把 `GUI_AGENT_JEV_TRANSITION=0` 设为默认或写进 settings；
3. 保留开关（某些难用例可单独开回 transition 诊断）。
