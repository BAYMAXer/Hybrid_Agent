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

## 待跑

browser-023 ～ browser-001 仍按倒序继续执行；跑完后补齐每条的结果与根因。
