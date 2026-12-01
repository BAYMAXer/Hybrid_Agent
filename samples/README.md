# browser 用例样例跑批

数据来源：仓库根目录 `browser用例清单.xlsx`（28 条，browser-001～028）。运行前先把
第一个 sheet 导出为 `cases.json`（字段名保持表头原样）：

```python
import json, openpyxl
ws = openpyxl.load_workbook("browser用例清单.xlsx", data_only=True).worksheets[0]
rows = list(ws.iter_rows(values_only=True))
json.dump([dict(zip(rows[0], r)) for r in rows[1:] if r and r[0]],
          open("cases.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
```

## 运行

```powershell
python samples\run_cases.py browser-001                # 单条
python samples\run_cases.py browser-001 browser-004    # 多条
python samples\run_cases.py --all --max-steps 30       # 全部（耗时长）
```

每条用例：

- 启动**独立的** `gui-agent.exe --task ...` 进程（任务结束即退出，浏览器随之关闭）；
- 把 prompt 里的 `@输出结果` 替换为 `samples\<用例>\output`；
- 结果写 `samples\<用例>\{summary.json, stdout.json, stderr.log}`；
- `summary.json` 同时给框架判定（`success/termination_reason`）和产物对比
  （`expected_files` / `output_files` / `artifacts_ok`）。

默认读取 `%LOCALAPPDATA%\GuiAgent\settings.json`，可用 `--settings` 覆盖。

## 登录态

用例都假设 W3 自动登录。独立 Chrome profile（`%LOCALAPPDATA%\GuiAgent\chrome-profile`）
首次访问时约 20 秒完成自动登录；之后复用该 profile。

- 3ms / wiki：实测可自动登录并完成任务。
- MetaERP（`one.erp.huawei.com`）：跳到 `zerotrust.security.huawei.com/nidp/oauth`
  后停住，需要更强的零信任认证；日常 Chrome 的登录态不在自动化 profile 里。
- DTS：页面能进，但决策模型在版本下拉框上重复点击同一 ref，触发 `stalled`。

## 2026-12-01 实测

| 用例 | 结果 | 产物 |
| --- | --- | --- |
| browser-001 | ✅ `files_verified` | `prompt.txt` |
| browser-002 | ✅ `files_verified` | `form1.pdf`、`word记录.docx`（zip 也保留在目录） |
| browser-003 | ✅ `files_verified` | `在昇腾 NPU 上部署推理服务.md` |
| browser-004 | ✅ `files_verified` | `在昇腾 NPU 上部署推理服务.docx` |
| browser-005 | ✅ `files_verified` | 日期子目录内 `在昇腾 NPU 上部署推理服务.pdf` |
| browser-006 | ✅ `files_verified`（30 步，628s） | `DTS问题单列表_GTSLLM_26.5.RC1.xlsx` |
| browser-007 | ❌ 高级导出流程未完成 | 无 |
| browser-008 | ❌ 4 个附件只下载 2 个 | 2 个 PDF |
| browser-009/010 | 按用户要求中断，未继续等超时 | — |
| browser-011～028 | 未跑 | — |

browser-003/004/005 的参考答案写的是 `vLLM-Benchmark测试.*`，但目标 URL 当前页面标题是
“在昇腾 NPU 上部署推理服务”，实际导出的是该页面；`cases.json` 已按实际标题修正。

已落地的稳定性改动：`--output-dir` 让浏览器下载直接进任务目录、`--expect-file` 做确定性文件验收、
Windows PowerShell 命令不再被 `cmd.exe` 吞引号、菜单项按唯一 exact-name 走 DOM、`get_page_source`
与重复 `request_finish` 有上限、任务末尾“关闭浏览器”被移除。
