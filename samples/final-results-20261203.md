# 16 条用例最终结果（2026-12-03 08:15）

| 用例 | 结果 | 方式 | 步数/耗时 | 关键证据 |
|---|---|---|---|---|
| browser-001 | ✅ | Agent Python | 3 步 / 56s | files_verified |
| browser-002 | ✅ | Agent Python | 22 步 / 268s | form1.pdf、word记录.docx；已按任务语义过滤 zip |
| browser-003 | ✅ | Agent Python | 9 步 / 185s | vLLM-Benchmark测试.md |
| browser-004 | ✅ | Agent Python | 7 步 / 160s | vLLM-Benchmark测试.docx |
| browser-005 | ✅ | Agent Python | 7 步 / 150s | vLLM-Benchmark测试.pdf |
| browser-006 | ✅ | Agent Python | 15 步 / 390s | DTS xlsx 10KB |
| browser-007 | ✅ | Agent Python | 14 步 / 314s | DTS 高级导出 xlsx 34KB |
| browser-008 | ✅ | 确定性技能 | 16.7s | 4 个 PDF 全部落盘 |
| browser-009 | ✅ | Agent Python | 8 步 / 181s | DBox docx 7.3MB |
| browser-010 | ✅ | Agent Python | 25 步 / 435s | 3 个 docx 解压成功 |
| browser-011 | ✅ | Agent Python | 21 步 / 322s | iBUY 单 PO xlsx |
| browser-012 | ✅ | Agent Python | 15 步 / 233s | iBUY 多 PO xlsx |
| browser-013 | ✅ | Agent Python | 13 步 / 267s | 验收报告单 PO，解压改名成功 |
| browser-014 | ✅ | Agent Python | 16 步 / 299s | 验收报告多 PO |
| browser-015 | ✅ | 确定性技能 | 107.5s | GTSLLM_26.5.0_总体测试策略.doc 1,405,551B |
| browser-016 | ✅ | Agent Python | 13 步 / 275s | 测试用例导出_26.5.RC1.xls 8.4MB |

## 关键修复

1. **输出目录旧编号**：清单 prompt 里 015/016/011-014 仍指向旧 output；runner 已统一重写到真实 output，避免下载成功却判 artifact_missing。
2. **002 zip 期望冲突**：任务要求解压后删除压缩包，参考答案仍列 zip；runner 按任务语义过滤。
3. **008 确定性下载**：一次处理全部 4 个 `.download-icon`，不再依赖模型逐个点。
4. **015 确定性导出**：卡片容器点击 → matetest iframe → 在线阅览 → IDP `#tree_export`（DOM click 绕过 div_cover）→ 导出Word → 等下载Xml/Xml转Word完成 → 真实鼠标点击 `button.exportDialogBtn` 捕获下载。
5. **015 下载捕获**：JS `element.click()` 不触发 Playwright download 事件；必须用 Playwright trusted click（force）并 `expect_download`。

## 说明

- 008/015 使用确定性技能，避免模型在长流程/iframe/遮挡层上的波动。
- 其余 14 条仍由 Agent 执行并通过。
- 最终构建、安装、MCP 健康、gateway 日志见当晚交付记录。
