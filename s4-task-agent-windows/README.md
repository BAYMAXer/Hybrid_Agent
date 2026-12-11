# Agent S4 Task Agent for Windows

在 Windows 桌面运行本地任务，保留 S4 的 `shadow_interface` 工具发现和 Prime Agent 的持久 Python 内核。这个目录可以作为独立 GitHub 仓库的根目录，包含运行器、接口工具库和安装脚本。

在另一台电脑部署时，把 [部署指南](DEPLOYMENT.md) 交给该电脑上的 Agent。用 [`.env.example`](.env.example) 创建本地模型配置。

## 安装和首次运行

在 **Windows x64** 上准备 64 位 CPython 3.12。如果使用 Python 安装管理器，可以用 `py install 3.12` 安装。克隆本仓库，在仓库根目录打开 PowerShell。首次安装会下载约 2 GB，包括执行引擎、CPU 版推理服务和视觉模型权重。 [Python Windows 下载](https://www.python.org/downloads/windows/) · [安装管理器文档](https://docs.python.org/3/using/windows.html#installing-runtimes)

```powershell
py -3.12 bootstrap.py
.\.venv\Scripts\python.exe -m s4_task_agent --notepad-text 'S4'
```

如果没有 `py` 启动器，可以直接用 Python 3.12 的 `python.exe` 执行 `bootstrap.py`。已下载的安装包可以通过 `--cache-dir` 指向其所在目录，安装脚本会校验文件。模型默认用 `llama.cpp` 在 `127.0.0.1:18765` 上运行 `qwen3.5-2b`，推理在本机进行。运行任务期间保持桌面解锁，让目标窗口留在主显示器前台。

记事本测试会创建空文档，让模型输入 `S4`、保存并截图。启动器核对文档实际落盘的内容和截图文件，显示 `verified` 时表示校验通过。

## 运行自己的任务

```powershell
.\.venv\Scripts\python.exe -m s4_task_agent --task '截取当前屏幕并描述前台窗口'
.\.venv\Scripts\python.exe -m s4_task_agent --task-file .\task.txt
```

`task.txt` 使用 UTF-8 编码。普通任务显示 `completed` 时表示 Prime Agent 已执行完毕，实际效果可从目标应用、任务输出和执行轨迹核对。Python 内核以当前 Windows 用户身份运行，建议用测试文档和测试窗口练习。

### 接口工具库

| 模块 | Windows 上可用的能力 |
| --- | --- |
| `gui` | 截图、点击、快捷键、前台窗口标题、打开文件、Unicode 输入和截图元素定位。`call_grounding_model` 使用任务所选的视觉模型端点，返回相对截图的像素坐标。 |
| `atree` | 使用 Windows UI Automation 读取前台窗口的可访问控件树和焦点元素，另可列出可见窗口。 |
| `browser` | 通过本机 Chrome DevTools 端口查看和打开标签页、执行 CDP 命令及页面 JavaScript、读取页面文本、等待页面状态。 |
| `cli_ops` | 直接从 `.docx`、`.pptx`、`.xlsx` 读取 XML 结构和文本。 |
| `pdf` | 提取全文或指定页的文本，读取页数和元数据，将页面渲染为 PNG。 |
| `docs` | 读取 OOXML 与 OpenDocument 的文本和内部部件，替换内容、导出部件并检查文件结构。 |

运行以下命令查看工具名称、参数和说明。已有安装可重新执行 `py -3.12 bootstrap.py --skip-local-model` 更新 Python 依赖，包括浏览器所用的 `websockets` 和 PDF 工具所用的 `pypdfium2`。

```powershell
.\.venv\Scripts\python.exe -m shadow_interface capabilities
```

无障碍树使用 Windows UI Automation 的 Control View，只查询前台窗口。`get_accessibility_tree()` 仍返回 `stdout`、`stderr`、`returncode`。成功时把 `stdout` 按 JSON 解码，就能取得 `window`、`nodes` 和 `truncated`。控制节点最多 100 个，根节点深度为 0，最深为 6。`parent` 是父节点的列表索引，根节点为 `null`。迁移 Linux 调用时，请把角色和名称的匹配改为读取节点字段。

```python
import json
from shadow_interface.helpers import atree

result = atree.get_accessibility_tree()
if result["returncode"] != 0:
    raise RuntimeError(result["stderr"].strip())
tree = json.loads(result["stdout"])
```

浏览器任务下载文件后，可以在任务的 Python 工具中读取内容并检查文件。PDF 页码从 1 开始，页范围包含起止页。`pdf.text` 读取已有文本层，扫描页可用 `pdf.pages` 转为 PNG 查看。`docs.validate` 检查压缩包和 XML 结构。

```python
from shadow_interface.helpers import docs, pdf

print(pdf.text("report.pdf", pages=(1, 2)))
print(docs.text_of("report.docx"))
print(docs.validate("report.docx"))
```

使用 `browser` 时，用独立的测试配置启动 Chrome 并打开本地 DevTools 端口。以下示例用 Chrome 的默认安装位置，工具默认连接 `127.0.0.1:9222`。 [Chrome 调试端口要求](https://developer.chrome.com/blog/remote-debugging-port)

```powershell
& "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" `
    --remote-debugging-port=9222 "--user-data-dir=$env:TEMP\s4-test-chrome"
```

在任务的 Python 工具中用 `from shadow_interface.helpers import browser` 导入，先从 `get_chrome_targets()` 获取页面的 `id`，再把它传给 `tab`。`tab` 也接受能唯一匹配 URL 或标题的子串。多标签测试优先用 ID。

| 工具 | 用途 |
| --- | --- |
| `cdp_eval(expression, ...)` | 在指定标签页执行 JavaScript 表达式，默认等待 Promise，返回 `value` |
| `cdp_call(method, params=None, ...)` | 向指定标签页发送一条 CDP 命令，`params` 用 Python 字典传入，协议结果在 `value` |
| `page_text(selector=None, max_chars=20000, ...)` | 读取页面正文或 CSS 选择器所指元素的可见文本，最多返回 `max_chars` 个字符 |
| `wait_for(expression, ..., timeout=55, interval=2.0)` | 轮询页面条件，`ready` 表示条件已达成，`attempts` 为尝试次数 |

调用失败时检查 `error`。等待超时或执行报错时 `ready` 为 `False`，超时前的最后结果可用于排查。

### 使用已有模型服务

模型端点需兼容 OpenAI Chat Completions API，模型需支持图像输入和工具调用。安装时可跳过默认本地模型，在运行时指定模型端点。

```powershell
py -3.12 bootstrap.py --skip-local-model
.\.venv\Scripts\python.exe -m s4_task_agent --task-file .\task.txt `
  --base-url 'http://127.0.0.1:8000/v1' --model 'your-vision-model'
```

如服务需要 API Key，请在当前 PowerShell 进程中设置 `S4_MODEL_API_KEY`，并在运行命令后加上 `--api-key-env S4_MODEL_API_KEY`。任务文本和模型收到的截图会发送到指定端点。运行 `--help` 可查看超时、模型上下文窗口和输出 token 数等选项。

## 用 GPT-6 Luna 和本地任务 API 测试

`--provider openai` 默认以 OpenAI Responses API 调用 `gpt-6-luna`。可从 `.env.example` 复制 `.env`，填写 `OPENAI_API_KEY`，并在同一文件设置模型地址和型号。命令行选项优先于当前环境变量和 `.env`，`.env` 已加入 Git 忽略规则。只使用云端模型时，首次安装可以运行 `py -3.12 bootstrap.py --skip-local-model`。 [GPT-6 Luna API 文档](https://developers.openai.com/api/docs/models/gpt-6-luna)

从模板配置好 `.env` 后，在一个 PowerShell 窗口中启动任务 API。服务监听 `127.0.0.1:8765`，一次执行一个本机桌面任务。未提供模型配置时，运行器默认使用本地 Qwen。

```powershell
.\.venv\Scripts\python.exe -m s4_task_agent.api
```

在另一个 PowerShell 窗口中提交任务。`GET /health` 可检查服务状态，`POST /tasks` 返回执行结果、运行目录和轨迹路径。浏览器任务需在任务描述中注明用于测试的 Chrome 调试端口。

```powershell
$body = @{ task = '列出本机 Chrome 调试端口 9222 中的测试标签页并返回标题。' } | ConvertTo-Json
Invoke-RestMethod -Uri 'http://127.0.0.1:8765/tasks' -Method Post `
    -ContentType 'application/json; charset=utf-8' -Body $body -TimeoutSec 480
```

也可以运行浏览器验收脚本。它启动独立的无头 Chrome 和本机测试页，通过任务 API 执行 `read-tab`、`open-tab` 和 `cdp-flow`，并核对实际标签页状态及工具结果。可用 `--case cdp-flow` 单独验证同标签导航、页面读取和动态等待。

## 查看任务日志

启动任务 API 后打开 [本机日志界面](http://127.0.0.1:8765/logs)。执行任务时界面会自动更新运行阶段、模型输出和工具调用。选择左侧的历史任务可以回看消息、工具参数与结果、截图、Token 用量、停止原因及诊断日志。

只查看日志时，可以单独启动查看服务，不用配置模型。该服务和任务 API 可以同时运行并读取同一个 `runs/`。

```powershell
.\.venv\Scripts\python.exe -m s4_task_agent.api --logs-only --port 8766
```

打开 [只读日志界面](http://127.0.0.1:8766/logs)。任务列表会扫描配置日志目录及其子目录中的全部 CLI 和 API 运行。长时间线可以通过「显示更早的步骤」回看到第一步。任务使用自定义 `--run-root` 时，把相同路径传给查看服务。若任务 API 使用 `--token-env`，查看界面时填入该本地 API 的 Bearer Token。

每步的可见输入由已有消息和工具结果重建。新任务还记录 S4 传给 Prime 的系统提示和模型设置，历史任务可查看当时已落盘的字段。

日志页的「运行结束」对应 `completed`，表示 Prime 正常结束。业务任务的成功由调用方根据目标应用状态或输出文件自行校验。内置记事本验收会比对实际保存的文本，并检查 PNG 截图文件是否存在。两项通过后返回 `verified`，日志页显示「结果已校验」。

```powershell
.\.venv\Scripts\python.exe .\examples\browser_api_smoke.py
```

## 查看结果

每次运行会打印一个独立目录，默认保存在 `runs/`。

- `result.json` 保存状态、回复、耗时、模型步数和工具调用数。
- `trajectory.jsonl` 保存 Prime Agent 的原始执行事件。
- 截图、记事本测试文档和诊断日志保存在同一目录。

## 分享给同事

把此目录中的源码、安装脚本、`.env.example` 和文档放到自己的 GitHub 仓库根目录，保留 `.gitignore`、`LICENSE` 和 `THIRD_PARTY_NOTICES.md`。本机 `.env`、`.venv/`、`.runtime/` 和 `runs/` 由 `.gitignore` 排除。提交前用 `git status --short` 检查待提交内容。同事克隆后可按 [部署指南](DEPLOYMENT.md) 初始化并验证运行。

上游代码和下载组件的出处见 [第三方声明](THIRD_PARTY_NOTICES.md)。
