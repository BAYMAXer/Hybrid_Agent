# 今晚到明早 9 点优化计划（2026-12-02 18:00 → 12-03 09:00）

## 0. 唯一参考

`browser用例清单.xlsx` / sheet `测试用例-v1`，共 16 条：

```text
001–010  基础下载/导出
011–014  iBUY PO/验收报告
015      GDEMate 测试策略导出（重点）
016      CloudTest 测试用例导出（重点）
```

原则：

- 清单是唯一任务来源；不自行增删用例。
- 每次跑某条前先清空该条 `samples/browser-XXX/output`，避免旧文件被误验收。
- 通过标准：`status=succeeded`、`files_verified`、期望文件存在且非空、类型正确。
- 单条失败必须留下：`task_id`、步数、耗时、终止原因、最后动作、截图/日志。
- 测试与生产隔离：测试用 `GUI_AGENT_HOME=D:\gui_agent_test_home`、端口 9340；生产 MCP 用 9333/8791。

## Phase 0：基线冻结（18:00–18:30）

1. 用最新 Excel 重新生成 `cases.json`，核对 16 个编号/名称/期望文件。
2. 处理已知数据矛盾（先记录，不擅自改清单）：
   - 002 参考列表含 `716ee057...zip`，但任务要求解压后删除压缩包；
   - 003/004/005 参考是 `vLLM-Benchmark测试.*`，实际页面产物可能是 `在昇腾 NPU 上部署推理服务.*`。
3. 清理 16 条输出目录，确认测试 profile 可用。
4. 检查 MCP `/health`、日志网关、测试浏览器端口。
5. 固化当前代码状态与测试基线（pytest 数量、已通过/失败）。

## Phase 1：Python 快速全量（18:30–20:30）

顺序：

```text
015, 016, 001, 002, 003, 004, 005, 006, 007, 008,
009, 010, 011, 012, 013, 014
```

预算：

- 015/016：`max-steps 70`、`wait 1300s`
- 其余：`max-steps 25`、`wait 600s`

命令模板：

```powershell
$env:GUI_AGENT_HOME='D:\gui_agent_test_home'
$env:GUI_AGENT_BROWSER_PORT='9340'
Remove-Item D:\gui_agent_EXE\gui_agent\samples\browser-015\output\* -Recurse -Force -ErrorAction SilentlyContinue
python samples\run_cases.py browser-015 --runner python --max-steps 70 --wait 1300
```

目标：

- 015：打通 `测试策略 → 总体测试策略 → 取消同步 → 在线阅览 → IDP 导出Word → 下载 → 重命名`
- 016：打通 CloudTest 测试用例导出
- 其余 14 条：保持通过，不回归

每条失败后只改一个变量（代码/提示/预算/选择器），立即单条复跑。

## Phase 2：重点攻坚（20:30–22:00）

### 015 GDEMate

已知问题：

- 编辑器/IDP 在跨域 iframe，主页面截图为白；
- “在线阅览文档”无可见文字、无 title，只有 `aria-describedby` + 隐藏 tooltip；
- 导出 Word 是 `<img id="tree_export" title="导出Word">`；
- 异步导出需要等待，不能过早判 stalled。

可用能力：

- `inspect_frames`（列出 frame + selector/tip）
- `click_frame(selector, frame_url)`
- 跨 frame JS
- 放宽 `no_progress_limit` / `early_stop_repeat`

若仍不稳定：

- 直接写 GDE 专用确定性 skill/Playwright 脚本，不再让模型自由发挥。

### 016 CloudTest

- 先定位导出入口、等待任务、下载文件；
- 必要时沿用“结果行/异步导出/下载”模式。

## Phase 3：用户态 MCP 模拟（22:00–00:30）

不再用 `--runner python`，改用生产 MCP：

```text
run_task(instruction, output_dir, expected_files)
→ wait_task(task_id)
```

逐条跑 16 条，重点验证：

- instruct 与清单一致；
- 文件落到指定 output；
- 日志上传到网关（ingest/images）；
- 任务状态真实，不是 runner 兜底造成假成功。

## Phase 4：稳定性大循环（00:30–03:30）

- 至少 3 轮全量，顺序正序/倒序/随机；
- 每条开始前清空输出；
- 记录每条每轮：成功、步数、耗时、终止原因；
- 对 flaky 用例额外重复 3 次；
- 只修可复现问题，不做无证据改动。

目标：16 条连续 2 轮全绿。

## Phase 5：长稳与收口（03:30–06:00）

- 再跑 2 轮全量，观察：
  - Chrome 崩溃/白屏；
  - 日志上传失败；
  - MCP 队列卡死；
  - 文件残留/权限问题。
- 若稳定：冻结代码。
- 若不稳：修复 → 单条验证 → 再全量一轮。

## Phase 6：最终交付（06:00–08:00）

1. 最终 16 条全量回归；
2. 构建 exe、安装、重启 MCP；
3. 验证 `/health`、12 个工具、网关日志；
4. 更新 `samples/reverse-run-notes.md` / 夜间汇总；
5. 代码 push，生成新 zip。

## Phase 7：汇报（08:00–09:00）

输出表：

| 用例 | 结果 | 步数 | 耗时 | 失败原因/证据 |
|---|---|---|---|---|

以及：

- 已经稳定；
- 仍 flaky；
- 根因；
- 今天建议优先级；
- 交付物链接。

## 夜间节奏

- 18:00 启动
- 每 2 小时自检一次：进度、失败分类、MCP 健康、是否偏离计划
- 任何一条连续 3 次同一原因失败：停止盲试，转确定性脚本
- 03:30 后不再引入大改，只做稳定性修复

## 风险与裁决

- 002/003/004/005 的参考文件与任务描述可能矛盾：先按清单跑，失败时记录证据，必要时请示是否修正清单。
- 015 的跨域 iframe 截图白屏：优先 DOM/frame 操作，不以截图作为唯一判断。
- 016 若涉及权限/环境：明确记录，不混入 Agent 失败。
