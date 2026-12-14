# Agent S4 Task Agent for Windows

S4 在一个 Prime 对话和持久 Python 内核中按步骤选用浏览器、文件、文档、Python、桌面 GUI 和 Windows UI Automation。CLI 与 HTTP API 共用一个串行服务。见 [Hybrid 实施与验证](HYBRID.md) 和 [本地评测记录](HYBRID_RESULTS.md)。

**另一台 Windows 电脑验证 Qwen3.8 27B**　请直接将 [部署指南](DEPLOYMENT.md) 交给该机 Agent。使用 [`.env.qwen.example`](.env.qwen.example) 和网关实际部署 ID，执行 `py -3.12 bootstrap.py --skip-local-model`。配置后通过 `.\.venv\Scripts\python.exe examples\hybrid_dev.py --configured --serve` 启动隔离服务。省略 `--configured` 会使用本地 2B 对照配置。原有 Responses API 配置见 [`.env.example`](.env.example)。

## 安装

在 **Windows x64** 上准备 64 位 CPython 3.12。如果使用 Python 安装管理器，可以用 `py install 3.12` 安装。克隆本仓库，在仓库根目录打开 PowerShell。安装脚本安装 Playwright Chromium、Prime Agent 和 Python 依赖。完整安装还下载 CPU 版推理服务和视觉模型权重。 [Python Windows 下载](https://www.python.org/downloads/windows/) · [安装管理器文档](https://docs.python.org/3/using/windows.html#installing-runtimes)

```powershell
py -3.12 bootstrap.py
```

如果没有 `py` 启动器，可以直接用 Python 3.12 的 `python.exe` 执行 `bootstrap.py`。已下载的安装包可用 `--cache-dir` 指定目录。模型默认用 `llama.cpp` 在 `127.0.0.1:18765` 上运行 `qwen3.5-2b`。普通网页操作默认使用已安装的本机 Chrome。没有 Chrome 时可在启动服务时显式选 `--browser-channel chromium`。请在解锁的交互式桌面运行。

## 运行自己的任务

```powershell
.\.venv\Scripts\python.exe -m s4_task_agent --task '打开 https://example.com 并读取页面标题'
.\.venv\Scripts\python.exe -m s4_task_agent --task-file .\task.txt
```

`task.txt` 使用 UTF-8 编码。普通任务显示 `completed` 时表示 Prime Agent 已执行完毕，实际效果可从目标应用、任务输出和执行轨迹核对。Python 内核以当前 Windows 用户身份运行，建议用测试文档和测试窗口练习。

### 接口工具库

普通任务从实际启用的接口版本发现全部可用类别。`--mode` 仅用于兼容旧命令，不再筛选工具。第一次调用浏览器工具时，服务用 Playwright 在专用 Chrome 中新建任务窗口，在同一任务内复用。结束时关闭任务标签和弹窗，保留专用 Profile。只使用文件或桌面工具无需启动 Chrome。

CLI 默认连接 `127.0.0.1:8765`。端口空闲时会自动启动有鉴权的本机服务，再次调用会复用它。`python -m s4_task_agent --stop-service` 可以停止空闲的 CLI 自启服务。手动启动的 API 用 Ctrl+C 停止。服务配置和模型参数不匹配时会拒绝请求，退出旧服务后再切换。任务提交后关闭客户端不会撤销任务，重试前请查日志。

| 模块 | 能力 |
| --- | --- |
| `browser` | 导航并观察、读链接、新标签页、填表和点击。仅在所选版本包含该模块时提供。 |
| `playwright_pages` | 标签页管理、导航、历史记录和视口。 |
| `playwright_observe` | 页面快照、正文、HTML、截图和 iframe。 |
| `playwright_locators` | 元素属性、状态、匹配结果、局部快照和条件等待。 |
| `playwright_actions` | 点击、填写、选择、拖放、滚动、焦点和 DOM 事件。 |
| `playwright_input` | 键盘、鼠标坐标和触摸。 |
| `playwright_events` | URL、DOM、网络、弹窗和对话框的等待与触发。 |
| `playwright_files` | 下载、上传、文件选择器和网页 PDF。 |
| `playwright_diagnostics` | 控制台、错误、网络、存储和轨迹。 |
| `files`、`pdf`、`docs`、`cli_ops` | 本地文件读写、复制、移动、文档读取和编辑。 |
| `gui`、`atree` | 桌面截图、操作和 Windows UI Automation。 |

```powershell
.\.venv\Scripts\python.exe -m shadow_interface capabilities --summary
.\.venv\Scripts\python.exe -m shadow_interface doc playwright_actions.fill
```

浏览器函数在任务内核中使用 `await`。先列出页面，再查看无障碍快照。有多个页面时使用页面 ID。选择器可为 CSS 或 `{"by": "role", "value": "button", "options": {"name": "Submit"}}`。快照引用使用 `{"by": "ref", "value": "e2"}`。页面变化后重新取快照。

```python
from shadow_interface.helpers import playwright_observe, playwright_pages

page = (await playwright_pages.list_pages())[0]["id"]
await playwright_pages.goto("https://example.com", page=page)
print(await playwright_observe.snapshot(page))
```

`playwright_files.download` 在点击前监听下载，默认保存到任务的 `downloads/` 并返回本地路径。可把路径交给 `pdf.text` 或 `docs.text_of`，再用 `playwright_files.upload` 上传处理后的文件。用户明确要求时，可按指定路径用 `files` 修改或移动原文件。移动时已存在的目标默认报冲突。跨卷移动校验目标后再移除源文件。

`shadow_interface call` 支持位置字符串和 `--json` 对象或数组。异步浏览器调用需要任务提供的会话。连续浏览器步骤在 Prime 持久内核执行。

```powershell
.\.venv\Scripts\python.exe -m examples.browser_helpers_smoke
```

### 复用 W3 登录态

首次访问或登录过期时，在原任务窗口手动登录。也可以在服务停止后执行下列第一条命令预登录，看到应用主页后在终端按 Enter。第二条命令启动服务。

```powershell
.\.venv\Scripts\python.exe -m s4_task_agent.browser_auth login --url "https://w3.huawei.com/emeeting/#/"
.\.venv\Scripts\python.exe -m s4_task_agent.api --browser-channel chrome --login-timeout 300 --context-window 24576 --max-output-tokens 2048
```

默认目录为 `.runtime/browser-profile`。预登录与服务使用同一浏览器通道。若旧目录使用其他通道，保留它，另选 `--profile-dir` 并在新窗口登录。禁止指向日常浏览器配置。站点 Cookie 和本地存储会跨任务共享，窗口分离不提供账号隔离。原有受控评测始终使用独立临时上下文。

停留在 `login.huawei.com` 或 `--login-host HOST` 指定的登录主机超过 3 秒后，任务显示等待登录。返回目标应用并通过核验后，原任务继续。等待时间有独立预算，登录超时或写入后浏览器断开时请先核对业务结果。详见 [账号核验配置](HYBRID.md)。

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

从模板配置好 `.env` 后，在一个 PowerShell 窗口中启动任务 API。服务监听 `127.0.0.1:8765`，一次执行一个本机任务。未提供模型配置时，运行器默认使用本地 Qwen。

```powershell
.\.venv\Scripts\python.exe -m s4_task_agent.api
```

在另一个 PowerShell 窗口中提交任务。`GET /health` 可检查服务状态，`POST /tasks` 返回执行结果、运行目录和轨迹路径。浏览器任务可以在描述中直接给出目标 URL。

```powershell
$body = @{ task = '打开 https://example.com 并返回页面标题。' } | ConvertTo-Json
Invoke-RestMethod -Uri 'http://127.0.0.1:8765/tasks' -Method Post `
    -ContentType 'application/json; charset=utf-8' -Body $body -TimeoutSec 480
```

浏览器验收脚本通过 `POST /tasks` 执行 `read-page`、`new-page` 和 `dynamic-page`，核对工具调用、结果内容和本机夹具收到的表单提交。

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

在 Windows 上准备 Git 并通过安装脚本安装 Playwright Chromium。已有安装执行 `py -3.12 bootstrap.py --skip-local-model` 更新 Excel 读取依赖。按上面的方式启动任务 API，在日志页点击 **接口演进**。 [本机工作台](http://127.0.0.1:8765/evolution)

1. 下载任务模板，编辑 `任务` 和 `校验` 工作表。上传并确认预览后，任务表成为一份固定的评测集快照。分组填 `训练` 或 `验证`，场景 ID 和校验类型可在工作台查看。验证题至少需要一项校验，权重留空按 1 计算。
2. 选择接口版本，运行训练集。选中该版本的训练轨迹后点击「构造候选」。构造默认使用服务配置的模型，也可以填写 Meta 模型 ID。结果页展示候选提交、父版本和代码差异。
3. 审阅差异后点击「开始评测」。系统为父版本及候选分别执行验证任务，并用独立 Playwright 上下文和下载目录逐条重置现场。每个校验由程序检查，网页读取题可核对模型答复包含期望文本。报告显示部分分、通过率和每次运行的日志。
4. 通过 Playwright 兼容性检查且父版本已通过的验证题保持通过时，可手动启用候选。切回以前启用的版本即可回滚。普通任务记录实际加载的接口版本与提交。

首次保存任务表或在已安装 Git 的环境中运行任务时，会把当前 `shadow_interface/` 保存为 `seed`。Git 标签和 SQLite 记录默认位于 `.runtime/evolution-playwright/`，任务轨迹位于 `runs/`。`--evolution-root` 可选择另一份历史库。`--logs-only` 支持只读查看同一份数据。候选审阅后在本机执行，进程使用启动任务 API 的 Windows 用户权限。

### 上游移植范围

实现以 Agent S4 的 `fa8a86a866b85e6a98f15376382a98dcc22d3140` 为基准。沿用单父版本、独立 Git 版本、`notebook.jsonl`、训练轨迹及逐项评分。Excel 导入、Windows Playwright 场景和手动操作入口接在同一个任务运行器上。Meta 构造将上游训练证据整理为模型请求，接收结构化的 Python 文件改动和观察记录。静态检查后保存候选，由用户审阅并启动评测。 [上游变异流程](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/agent_s4/operators/mutation.py) · [上游 Builder 提示](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/osworld_setup/s4/prompts/synthetic_trajectories.md)

评测按通过项权重计 0～1 分，满分才通过。Playwright 或模型服务故障会标记在对应任务行中，结果不完整的比较需要补跑。验证校验和轨迹留在评测工作台。 [上游评分约定](https://github.com/simular-ai/Agent-S/blob/fa8a86a866b85e6a98f15376382a98dcc22d3140/agent_s4/scoring.py)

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
