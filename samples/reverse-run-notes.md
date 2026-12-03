# 倒序全量样例问题记录（测试模式，源码运行）

命令：

```powershell
python samples\run_cases.py browser-028 ... browser-001 --runner python --max-steps 18 --wait 420
```

说明：每条用例独立进程、独立任务；日志看板标记为“本地测试 · exe 1.0.0”。
`--wait 420` 到点会结束该条用例，因此表中 `running` 表示“超时截断”，不是模型正常结束。

## 当前结果（倒序执行中）

| 用例 | 结果 | 步数 | 初步问题 |
| --- | --- | --- | --- |
| browser-028 MetaERP 单合同 | ⏭ 权限阻塞，跳过 | 12 | 停在 `zerotrust.security.huawei.com` 零信任登录，无法自动通过 |
| browser-027 MetaERP BG Enterprise | ⏭ 权限阻塞，跳过 | 2 | goto 后截图/AX 采集失败，连续两轮“当前截图不可用” |
| browser-026 ESDP 多合同 | ⏱ 超时截断 | 13 | ESDP 导出流程超过 420s，未产出文件 |
| browser-025 ESDP 单合同 | ⏱ 超时截断 | 12 | 同上，未产出文件 |
| browser-024 eCARE 延期 | ⏭ ePlus 域名无权限，跳过 | 15+ | 已生成 xlsx，但域名被要求跳过 |
| browser-023 ePLUS 单行通路 | ✅ files_verified | 12 | 该条实际跑通 |
| browser-022 ePLUS 多行通路 | ⏭ ePlus 域名无权限，跳过 | 13 | 超时截断，按要求跳过 |
| browser-021 eISDP 进行中 | ⏭ eISDP 无权限，跳过 | 5 | 按要求跳过 |
| browser-020 eISDP 未开工 | ⏭ eISDP 无权限，跳过 | — | 未执行 |
| browser-019 eISDP 已完工 | ⏭ eISDP 无权限，跳过 | — | 未执行 |
| browser-018 iBuy 验收报告（多 PO） | ✅ files_verified | 10 | 已修复导出浮层：点击“导出查询”而不是“确定”；232s 完成 |
| browser-017 iBuy 验收报告（单 PO） | 待跑 | — | 续跑从 017 开始 |

## 已确认的共性问题

1. **零信任站点（MetaERP）无法自动登录**：028 明确卡在 `login.huawei.com → zerotrust ...`；027 在 goto 后直接截图失败，疑似页面/浏览器状态异常。
2. **ESDP 导出耗时超过 420s**：025/026 在“导出授权行 → 任务通知 → 下载”链路上没有在时限内完成，需要更长预算或专用导出轮询。
3. **测试模式仍受页面/截图可用性影响**：027 的失败是截图/AX 采集失败，不是业务动作错误。
4. **日志看板已能区分本地测试与 exe 1.0.0 任务**：任务卡显示 `本地测试`/`用户任务` + `exe 1.0.0`。

## 016/015 权限结论（09:50）

- iBuy 验收单附件最终弹框返回 `EDM-E100: ... You do not have permission to access the document of this app.`
- 这是**文档权限不足**，不是 Agent 动作问题；016 的 5 个附件因此无法下载。
- 新增 `permission_required` 检测：页面出现 `EDM-E100`/`do not have permission`/`没有权限访问` 时立即停止，
  返回明确原因，不再继续点 6～8 步。
- 实测 016 在 12 步停止，final_answer 直接给出 `EDM-E100` 原文；不再 17 步 artifact_missing。
- 015 与 016 同一附件链路，预计同样受 EDM 文档权限限制，后续按权限用例处理。

## 夜间最终状态（03:30）

- 有权限 21 条：稳定成功 16 条；剩余 016/015（导航+附件专项）、026/025（ESDP hover）、012（样例版本过期）。
- 已修复并验证：wiki 004/005、DBox 009、DTS 006/007、基础 001/002/003 冒烟回归。
- MCP：`ok=true, version=1.0.0, queue=0`；`02:03` 重启后无新 ERROR。
- 测试：53 项通过；最新提交以 `git log -1` 为准。
- 08:00 自动输出最终交付总结。



- 生产日志发现 `wait_browser_flow` 抛 `AttributeError: 'dict' object has no attribute 'status'`：
  `manager.wait()` 返回 dict，`_contract()` 只接受 TaskRecord。
- 已让 `_contract()` 同时接受 TaskRecord 和 to_dict() 字典；新增回归测试。
- 重建/安装 exe，生产 MCP `ok=true, queue=0`；53 项测试通过。



- 冒烟回归 `001/002/003`：全部 `succeeded / files_verified`（2 / 12 / 7 步），
  说明新增的截图重试、精确文本路由、同 ref 防循环没有破坏基础下载链路。
- 生产 MCP `ok=true, queue=0`。



- `browser-016` 再次失败（17 步）：即使提示“只点一次验收单查询”，仍进入查询/附件链路后
  没有产生文件。该用例的导航与附件弹窗都需要专门拆解，暂不阻塞整体。
- DTS `006/007` 保持成功；wiki `004/005`、DBox `009` 保持成功。
- 当前 21 条有权限用例稳定成功 16 条；剩余集中在 016/015、026/025、012（数据过期）。



- `browser-016` 补跑仍失败，但这次不是附件弹窗，而是**搜索阶段**：点击“验收单查询”两次后
  输入 PO，再点“搜索”没有产生结果，随后转 JS 仍未推进。说明该页面到达查询页的路径本身不稳定，
  需要先固定“只点一次验收单查询 → 确认页面标题/输入框 → 再输入”。
- 新增 `grounding_failed` 时的**按文本 JS 点击回退**（叶子文本 mouseover + click），
  用于“导出/确定”等非直接节点；DTS 已被前面的精确路由覆盖，016 尚未因此通过。
- 生产 MCP 已更新到最新 exe，`ok=true, queue=0`。



- `browser-006/007 DTS` 已通过（11/14 步），DTS 两条闭环。
- `browser-016` 补跑仍失败 16 步：附件弹窗能勾选，但确认后无下载事实。
- `browser-026 ESDP` 补跑仍卡在左侧菜单：模型仍选择视觉点“展开箭头”，
  `grounding_failed` 后没有改走 hover JS；提示不够，下一步需要真正的 hover 动作或
  确定性 JS mouseover 回退。
- `browser-012` 为样例版本过期（期望 26.5.0，页面 27.2.0）。
- 生产 MCP 已更新，`ok=true, queue=0`。



- `browser-006 DTS`：✅ 11 步，产出 `DTS问题单列表_GTSLLM_26.5.RC1.xlsx`（10,066 字节）。
- `browser-007 DTS 高级导出`：✅ 14 步，产出 `DTS问题单列表_GTSLLM_26.5.RC1_高级导出.xlsx`（34,636 字节）。
- 修复点：提示模型按“结果行文本 → 该行 `input[type=checkbox]`”一次 JS 勾选；弹窗确认优先真实按钮，不要重复点批量下载。
- `browser-016` 仍失败 16 步：附件弹窗能勾选但确认后无下载事实，需要进一步拆解弹窗 DOM。
- 生产 MCP 已更新，`ok=true, queue=0`。



- `browser-006 DTS`：同 ref 连续点击保护生效，不再反复点搜索框；模型改走 JS 检查复选框，
  但 13 步内仍未完成勾选/导出，仍 `artifact_missing`。说明“防循环”有效，但 DTS 结果行
  需要更直接的 DOM 选择策略（后续给“按文本勾选结果行”的通用动作）。
- `browser-012 GDEMate`：已推进到导出 UI，但样例期望 `26.5.0`、页面最新为 `27.2.0`，
  属于数据过期，需要更新样例或改成动态版本。
- 生产 MCP 已更新到最新 exe，`ok=true, queue=0`。



- `browser-006 DTS`：重复 type 拦截生效，已从“反复输入”推进到导出并下载
  `DTS问题单列表_20261201230910.xlsx`；但 300s 预算内没完成重命名，任务被截断。
  该条说明搜索提交问题已修，剩余是收尾预算/改名。
- `browser-012 GDEMate`：已从“反复点测试策略”推进到选版本、打开策略卡片、同步确认、
  导出 WORD、关闭对比弹窗；但测试期望 `GTSLLM_26.5.0_总体测试策略.doc`，页面最新版本
  已是 `27.2.0`，属于样例期望过期（数据问题），不是动作完全跑不通。
- 已重建/安装 exe，生产 MCP `ok=true, queue=0`。



- `browser-009 DBox` 补跑：`succeeded / files_verified`，6 步，文件 7,669,605 字节；UTF-8 输出修复生效。
- `browser-004 wiki Word` 补跑：`succeeded / files_verified`，6 步；截图重试 + 菜单精确文本路由生效，不再反复 grounding_failed。
- `browser-005 wiki PDF` 补跑：`succeeded / files_verified`，7 步；同一修复生效。
- 已重建并安装 exe，生产 MCP 仍 `ok=true, queue=0`。
- 仍待处理：`012` 同 ref 页签循环、`016/015` 附件批量下载、`026/025` ESDP 菜单循环、`007/006` DTS 搜索结果/导出。



- 新增成功：`014/013/011/010/008` 均 `files_verified`；`010` 用了 20 步。
- `browser-012 GDEMate`：13 步失败，反复点击“测试策略”同一个 `target_ref=3`，页签没有推进，属于“跑不通/拖沓”。需要加同 ref 连续点击保护或改用页签内真实入口。
- `browser-009 DBox`：文件已下载（`GTSLLM 26.5.0 模型推理系统功能设计说明书.docx`），但子进程在打印结果时因 ✅ 字符触发 GBK `UnicodeEncodeError`，stdout 为空，run_cases 记为 null。已在 `exe_main.main()` 把 stdout/stderr 设为 UTF-8，后续不会再复现；009 需要补跑一次确认。
- `browser-007 DTS` 正在跑；生产 MCP 正常。



- 已完成 7 条：`023/018/017` succeeded；`026/025` 超时截断；`016/015` 失败（artifact_missing）。
- `browser-016`（16 步，0 文件）：在附件弹窗里反复“批量下载 → 确定”，没有产生下载事实。疑似弹窗没勾选“序号”全选，或确认按钮不是坐标点到的那个；需要看 AX/截图定位真实确认按钮。
- `browser-015`（16 步，0 文件）：同一类批量下载循环。
- `browser-014` 正在跑，生产 MCP 正常（queue=0）。
- 待优化：附件批量下载不要在没有下载事实时重复点同一个“批量下载/确定”；应检查全选复选框状态，确认弹窗里的真实“下载/确定”按钮，并在无进展时换策略。



- 生产 MCP `/health`：`ok=true, queue=0, version=1.0.0`，与测试隔离（测试 9340，生产 9333）。
- `browser-026 ESDP 多合同`：420s 超时截断，10 步停在 `esdp.../#/licenseManagement`；动作在“License 调测与维护 / 任务中心”左侧菜单反复点击，其中第 4/5 步 `grounding_failed=true`，没有进入导出流程。属于“跑不通 + 拖沓”。
- `browser-025 ESDP 单合同`：同一菜单区域循环，当前 9 步，预计同样超时。
- 待优化：ESDP 左侧菜单是 hover/展开箭头交互，视觉 grounding 不稳定；应优先用 DOM ref 点击菜单文字，点不开再点展开箭头，连续两次无变化就换入口，不能在同一坐标反复点。
- 其余有权限用例仍在队列中。



## 2026-12-02 夜间实测记录

- 测试 profile 复位后，browser-001 3 步通过（files_verified）。
- browser-003 9 步通过（vLLM-Benchmark测试.md）。
- browser-002 22 步失败：实际只产出 form1.pdf、word记录.docx；参考列仍要求 716ee057...zip，但任务要求“解压后删除压缩包”。已在 run_cases 中按任务语义过滤 zip 期望，需复跑。
- browser-016 13 步通过（files_verified），文件 `测试用例导出_26.5.RC1.xls` 8.4MB。关键修复：case prompt 里的旧输出目录（browser-011）被统一改写到本条 output，否则下载成功也判 artifact_missing。
- browser-015 手工闭环成功：IDP 编辑器 `#tree_export` 被 `<div id="div_cover">` 遮挡，普通/坐标点击失败；用 DOM `element.click()` 可绕过。导出弹窗 `TerminalProtocolLiteExport.html` 中依次等待“下载Xml 完成、Xml转Word 完成”，再点精确“下载”。产出 `GTSLLM_26.5.0_总体测试策略.doc`，1,405,553 字节。
- 015 仍缺 Agent 自动闭环：模型会 inspect_frames/click_frame，但 selector/点击路径不稳定；下一步需固化 gde_export_word 确定性动作。

## 02:00-04:30 进展

- browser-008 已用确定性脚本 `samples/deterministic_008.py` 跑通：一次 JS/Playwright 点击全部 4 个 `.download-icon`，4 个 PDF 全部落盘，合计约 0.73MB。
- 当前 Agent Python 通过 14 条；008 确定性通过；合计 15/16。
- browser-015 仍差自动化前置导航：deterministic_015.py 能选版本、点顶部测试策略页签（坐标 535,109），能点“GTSLLM 27.2.0 总体测试策略”，但点击后 matetest 页面没有出现“在线阅览文档”工具栏按钮（只有新增/详情图标），随后无法进 IDP。
- 手工已验证：进入 IDP 后 `#tree_export` 被 div_cover 遮挡，DOM click 可绕过；导出弹窗等待 下载Xml/Xml转Word 完成，再点精确“下载”即可产出 1.4MB doc。
- 结论：015 的前置“打开测试策略文档”选择器仍需修正；导出段已解决。
