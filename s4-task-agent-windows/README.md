# Agent S4 Task Agent for Windows

在 Windows 桌面运行本地任务，保留 S4 的 `shadow_interface` 工具发现和 Prime Agent 的持久 Python 内核。这个目录可以作为独立 GitHub 仓库的根目录，包含运行器、接口工具库和安装脚本。

在另一台电脑部署时，把 [部署指南](DEPLOYMENT.md) 交给该电脑上的 Agent。用 [`.env.example`](.env.example) 创建本地模型配置。

## 安装

在 **Windows x64** 上准备 64 位 CPython 3.12。如果使用 Python 安装管理器，可以用 `py install 3.12` 安装。克隆本仓库，在仓库根目录打开 PowerShell。首次安装会下载约 2 GB，包括执行引擎、CPU 版推理服务和视觉模型权重。 [Python Windows 下载](https://www.python.org/downloads/windows/) · [安装管理器文档](https://docs.python.org/3/using/windows.html#installing-runtimes)

```powershell
py -3.12 bootstrap.py
```

如果没有 `py` 启动器，可以直接用 Python 3.12 的 `python.exe` 执行 `bootstrap.py`。已下载的安装包可以通过 `--cache-dir` 指向其所在目录，安装脚本会校验文件。模型默认用 `llama.cpp` 在 `127.0.0.1:18765` 上运行 `qwen3.5-2b`，推理在本机进行。运行任务期间保持桌面解锁，让目标窗口留在主显示器前台。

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
| `browser_tabs` | 查找、打开、激活和关闭标签页。先选择标签 ID，之后的操作显式传入。 |
| `browser_page` | 读取网页正文、查看可见控件及它们的选择器、保存当前页面截图。 |
| `browser_actions` | 用 CSS 选择器点击、填写、选择选项，以及等待元素。 |
| `browser_frames` | 枚举页面及嵌套 iframe 的控件，在指定 frame 的 JavaScript 上下文执行表达式。 |
| `browser_downloads` | 快照任务下载目录，等待文件完成后把本地路径交给 PDF 或 Office 工具。 |
| `browser_cdp` | 执行通用 CDP 命令、运行 JavaScript 或等待自定义页面条件。 |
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

使用浏览器工具时，用独立的测试配置启动 Chrome 并打开本地 DevTools 端口。以下示例用 Chrome 的默认安装位置，工具默认连接 `127.0.0.1:9222`。 [Chrome 调试端口要求](https://developer.chrome.com/blog/remote-debugging-port)

```powershell
& "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" `
    --remote-debugging-port=9222 "--user-data-dir=$env:TEMP\s4-test-chrome"
```

在任务的 Python 工具中导入需要的模块。先从 `browser_tabs.list_tabs()` 获取页面的 `id`，再把它传给 `tab`。`tab` 也接受能唯一匹配 URL 或标题的子串。旧脚本可以继续导入 `browser`。

| 工具 | 用途 |
| --- | --- |
| `browser_cdp.cdp_eval(expression, ...)` | 在指定标签页执行 JavaScript 表达式，默认等待 Promise，返回 `value` |
| `browser_cdp.cdp_call(method, params=None, ...)` | 向指定标签页发送一条 CDP 命令，`params` 用 Python 字典传入，协议结果在 `value` |
| `browser_page.page_text(selector=None, max_chars=20000, ...)` | 读取页面正文或 CSS 选择器所指元素的可见文本，最多返回 `max_chars` 个字符 |
| `browser_cdp.wait_for(expression, ..., timeout=55, interval=2.0)` | 轮询页面条件，`ready` 表示条件已达成，`attempts` 为尝试次数 |

调用失败时检查 `error`。等待超时或执行报错时 `ready` 为 `False`，超时前的最后结果可用于排查。

#### 常用浏览器场景

| 场景 | 接口 |
| --- | --- |
| 识别页面内容和可操作控件 | `browser_page.page_snapshot` 返回可见控件的名称、CSS 选择器和状态，可指定子树与返回上限。 |
| 操作表单与菜单 | `browser_actions` 提供 `click_element`、`fill_element` 和 `select_option`。点击支持按名称缩小 CSS 匹配范围，可传入 `expected_url` 防止在跳转后的页面操作。 |
| 等待动态内容 | `browser_actions.wait_for_element` 等待元素出现、可见或隐藏。需要判断业务状态时可用 `browser_cdp.wait_for`。 |
| 切换标签与截图 | `browser_tabs.list_tabs` 返回标签 ID，`activate_tab` 和 `close_tab` 接受标签 ID。`browser_page.page_screenshot` 会激活所选标签并返回截图路径，可用 `attach_image` 放进 Prime 轨迹。 |
| 定位 iframe 内控件 | `browser_frames.inspect_frames` 返回 frame ID、父 frame 和各自的控件。用 `browser_frames.frame_eval` 在明确指定的 frame 中读写 DOM，支持跨站与嵌套 iframe。 |
| 下载后读取文件 | 点击前调用 `browser_downloads.list_downloads`，然后把快照交给 `browser_downloads.wait_for_download`。工具观察 Chrome 已配置的任务下载目录，文件收据中的 `path` 可交给 `pdf.text` 或 `docs.text_of`。 |

```python
from shadow_interface.helpers import browser_actions, browser_page

# 使用任务分配的 Chrome 调试端口。先从 browser_tabs.list_tabs(port) 取已知标签 ID。
page = browser_page.page_snapshot(port=port, tab=tab_id)["value"]
browser_actions.fill_element("#order", "A123", port=port, tab=tab_id, expected_url=page["url"])
browser_actions.click_element("button", text="Search", port=port, tab=tab_id, expected_url=page["url"])
browser_actions.wait_for_element("#results", port=port, tab=tab_id)
print(browser_page.page_text("#results", port=port, tab=tab_id))
```

这些接口按 Hybrid_Agent `browser` 分支 `e8c4063` 的页面观测、动作定位、frame 检查和下载回执重新实现，复用本项目已有的 CDP 连接。任务启动时会列出实际接口版本提供的工具。新建的接口版本库会把这些工具收入 `seed`。已经登记的 Git 版本继续使用其固定提交。 [浏览器分支实现](https://github.com/BAYMAXer/Hybrid_Agent/blob/e8c4063bf2b996417b224ff75558c5b760c8e267/hybrid_agent/browser_session.py)

用独立 Chrome 和本地夹具检查这些接口，包括动态表单、标签切换、嵌套 iframe 和 PDF / Word 下载。

```powershell
.\.venv\Scripts\python.exe -m examples.browser_helpers_smoke
```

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

日志页的「运行结束」对应 `completed`，表示 Prime 正常结束。业务任务的成功由调用方根据目标应用状态或输出文件自行校验。

## 手动接口演进

在 Windows 上准备 Git 和 Chrome。已有安装执行 `py -3.12 bootstrap.py --skip-local-model` 更新 Excel 读取依赖。按上面的方式启动任务 API，在日志页点击 **接口演进**。 [本机工作台](http://127.0.0.1:8765/evolution)

1. 下载任务模板，编辑 `任务` 和 `校验` 工作表。上传并确认预览后，任务表成为一份固定的评测集快照。分组填 `训练` 或 `验证`，场景 ID 和校验类型可在工作台查看。验证题至少需要一项校验，权重留空按 1 计算。
2. 选择接口版本，运行训练集。选中该版本的训练轨迹后点击「构造候选」。构造默认使用服务配置的模型，也可以填写 Meta 模型 ID。结果页展示候选提交、父版本和代码差异。
3. 审阅差异后点击「开始评测」。系统为父版本及候选分别执行验证任务，并用独立 Chrome 配置和下载目录逐条重置现场。每个校验由程序检查，网页读取题可核对模型答复包含期望文本。报告显示部分分、通过率和每次运行的日志。
4. 通过 Chrome 兼容性检查且父版本已通过的验证题保持通过时，可手动启用候选。切回以前启用的版本即可回滚。普通任务记录实际加载的接口版本与提交。

首次保存任务表或在已安装 Git 的环境中运行任务时，会把当前 `shadow_interface/` 保存为 `seed`。Git 标签和 SQLite 记录默认位于 `.runtime/evolution/`，任务轨迹位于 `runs/`。`--evolution-root` 可选择另一份历史库。`--logs-only` 支持只读查看同一份数据。候选审阅后在本机执行，进程使用启动任务 API 的 Windows 用户权限。

### 上游移植范围

实现以 Agent S4 的 `fa8a86a866b85e6a98f15376382a98dcc22d3140` 为基准。沿用单父版本、独立 Git 版本、`notebook.jsonl`、训练轨迹及逐项评分。Excel 导入、Windows Chrome 场景和手动操作入口接在同一个任务运行器上。Meta 构造将上游训练证据整理为模型请求，接收结构化的 Python 文件改动和观察记录。静态检查后保存候选，由用户审阅并启动评测。 [上游变异流程](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/agent_s4/operators/mutation.py) · [上游 Builder 提示](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/osworld_setup/s4/prompts/synthetic_trajectories.md)

评测按通过项权重计 0～1 分，满分才通过。Chrome 或模型服务故障会标记在对应任务行中，结果不完整的比较需要补跑。验证校验和轨迹留在评测工作台。 [上游评分约定](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/agent_s4/scoring.py)

```powershell
.\.venv\Scripts\python.exe .\examples\browser_api_smoke.py
```

## 查看结果

每次运行会打印一个独立目录，默认保存在 `runs/`。

- `result.json` 保存状态、回复、耗时、模型步数和工具调用数。
- `trajectory.jsonl` 保存 Prime Agent 的原始执行事件。
- 截图和诊断日志保存在同一目录。

## 分享给同事

把此目录中的源码、安装脚本、`.env.example` 和文档放到自己的 GitHub 仓库根目录，保留 `.gitignore`、`LICENSE` 和 `THIRD_PARTY_NOTICES.md`。本机 `.env`、`.venv/`、`.runtime/` 和 `runs/` 由 `.gitignore` 排除。提交前用 `git status --short` 检查待提交内容。同事克隆后可按 [部署指南](DEPLOYMENT.md) 初始化并验证运行。

上游代码和下载组件的出处见 [第三方声明](THIRD_PARTY_NOTICES.md)。
