# Agent S4 在 Windows 上的部署与验收

这份指南供另一台 Windows 电脑上的执行 Agent 使用。默认部署目标是通过本地任务 API 驱动 Chrome，并用 OpenAI Responses API 上的 GPT-6 Luna 执行任务。

## 交给执行 Agent 的指令

> 在这台 Windows 电脑解压交接包或克隆项目。进入包含 `bootstrap.py` 和 `.env.example` 的项目根目录，按本指南检查环境、安装运行时、配置模型并启动本地任务 API。真实密钥由我在这台电脑上填写。先检查 `GET /health`，再执行 Chrome 验收的三个用例。回报模型配置、每项验收的结果和本地运行记录。遇到凭据或额度问题，完成可以独立执行的安装检查，并报告具体错误码和待验收的用例。

## 1. 准备目标电脑

1. 使用 Windows x64 和 64 位 CPython 3.12。通过普通用户的交互式 PowerShell 运行。GUI 和无障碍树任务需要在已解锁的 Windows 桌面上执行。
2. 安装 Chrome 以执行浏览器验收。脚本会启动独立的无头测试实例和本机测试页。如果 Chrome 在非默认目录，可通过 `--chrome` 提供 `chrome.exe` 的路径。
3. 准备可访问安装包和 Python 依赖源的网络。使用云端模型时，目标电脑也需要能连到所选模型端点。Python 安装管理器可用 `py install 3.12` 安装指定版本。 [Python Windows 安装说明](https://docs.python.org/3/using/windows.html#installing-runtimes)

解压 `s4-task-agent-windows-handoff.zip` 到新的工作目录，打开 PowerShell，进入解压得到的 `s4-task-agent-windows` 目录。也可以从 GitHub 克隆源码并进入仓库根目录。交接包包含公开配置模板。目标电脑按需生成 `.env`、`.venv/`、`.runtime/` 和 `runs/`。

```powershell
Get-Item -LiteralPath .\bootstrap.py, .\.env.example, .\DEPLOYMENT.md
py -3.12 -c "import platform, struct, sys; print(platform.python_implementation(), sys.version.split()[0], platform.machine(), struct.calcsize('P') * 8)"
```

确认输出为 CPython 3.12.x，架构为 AMD64 或 x86_64，指针位数为 64。如果没有 `py`，用实际安装的 64 位 CPython 3.12 的 `python.exe` 执行同一个版本检查，并在后续安装命令中用该解释器替换 `py -3.12`。

## 2. 安装运行环境

使用 GPT-6 Luna 或已有模型 API 时，执行云端模式安装。

```powershell
py -3.12 bootstrap.py --skip-local-model
```

如果 `python.exe` 已经通过上一步的版本检查，也可以执行 `python.exe bootstrap.py --skip-local-model`。安装脚本会建立项目自己的虚拟环境，安装 Python 依赖，并下载和校验固定版本的 Prime Agent。安装结束后检查这三个入口。

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.runtime\prime-agent\prime-agent.exe --version
.\.venv\Scripts\python.exe -X utf8 -m shadow_interface capabilities
```

Prime Agent 应显示 `0.10.5`。工具清单应包含 `browser_tabs`、`browser_page`、`browser_actions`、`browser_frames`、`browser_downloads` 和 `browser_cdp`，以及桌面与文档工具。如果从旧版本更新，重新执行上面的安装命令以安装 `websockets` 和 `pypdfium2`。后续命令直接使用项目的 Python 解释器即可。

## 3. 配置模型地址与密钥

从模板创建目标电脑自己的配置。如果已有 `.env`，打开它并按所选模型修改对应字段。

```powershell
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
```

用本地文本编辑器打开 `.env` 并填写以下配置。

| 配置变量 | 填写内容 |
| --- | --- |
| `S4_MODEL_PROVIDER` | `openai` 走 Responses API，`compatible` 走兼容的 Chat Completions API |
| `S4_MODEL_BASE_URL` | 模型服务根地址，例如 `https://api.openai.com/v1`。具体请求路径由客户端添加 |
| `S4_MODEL_ID` | 服务支持的模型 ID，例如 `gpt-6-luna` |
| `S4_MODEL_API_KEY_ENV` | 保存密钥的变量名。可填写 `OPENAI_API_KEY` 或 `S4_MODEL_API_KEY`，分别对应所选服务 |
| `OPENAI_API_KEY`、`S4_MODEL_API_KEY` | 由操作者在目标电脑填写的实际密钥 |

每项配置按「命令行参数 → 当前进程环境变量 → 项目根目录 `.env` → 应用默认值」取值。仍支持 `--provider`、`--base-url`、`--model` 和 `--api-key-env`。切换现有配置的 provider 时，一起检查地址、模型和密钥变量名。修改配置后重新启动任务 API 服务。

操作者将密钥粘贴到目标电脑的本地编辑器或在本地设置环境变量。交接报告只记录服务类型、模型 ID、错误码和验收结果。密钥和包含敏感内容的原始日志留在目标机。

### 方案 A 使用官方 GPT-6 Luna

保留交接模板的官方配置，填入 `OPENAI_API_KEY`。官方 Responses 端点会默认使用这个变量名。模型支持函数调用和图像输入，账户需具备对应 API 访问权限和可用额度。 [GPT-6 Luna 官方文档](https://developers.openai.com/api/docs/models/gpt-6-luna) · [OpenAI API Key 管理](https://platform.openai.com/api-keys)

```dotenv
S4_MODEL_PROVIDER=openai
S4_MODEL_BASE_URL=https://api.openai.com/v1
S4_MODEL_ID=gpt-6-luna
S4_MODEL_API_KEY_ENV=
OPENAI_API_KEY=
```

### 方案 B 使用已有的兼容模型服务

把下面的示例地址和模型 ID 换成服务方提供的值。用于视觉任务的模型应支持图像输入和工具调用。服务需要认证时，指定自己的密钥变量。公开模板保留空值。

```dotenv
S4_MODEL_PROVIDER=compatible
S4_MODEL_BASE_URL=https://example.com/v1
S4_MODEL_ID=your-vision-model
S4_MODEL_API_KEY_ENV=S4_MODEL_API_KEY
S4_MODEL_API_KEY=
```

若兼容服务允许免密钥访问，把 `S4_MODEL_API_KEY_ENV` 留空。自定义 Responses API 端点可用 `S4_MODEL_PROVIDER=openai`，并显式指定其专用密钥变量名。

### 可选 使用本地 Qwen

运行 `py -3.12 bootstrap.py` 安装本地推理服务和模型权重，再使用以下配置。默认本地服务由任务运行器启动。浏览器验收仍走同一个本地任务 API。

```dotenv
S4_MODEL_PROVIDER=compatible
S4_MODEL_BASE_URL=http://127.0.0.1:18765/v1
S4_MODEL_ID=qwen3.5-2b
S4_MODEL_API_KEY_ENV=
```

## 4. 启动本地任务 API

在第一个 PowerShell 窗口保持服务运行。模型配置来自上一步。任务入口默认绑定本机 `127.0.0.1:8765`，其中一个桌面任务结束后即可提交下一项。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m s4_task_agent.api
```

在第二个 PowerShell 窗口进入同一个项目根目录，检查服务状态。健康检查通过表示任务入口已启动，模型授权和能力仍需用真实任务验收。

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health'
```

预期返回 `status = ok`，空闲时 `busy = False`。端口 8765 已占用时，启动服务加上 `--port 8766`，并把下面各命令中的端口一并改为 8766。

## 5. 验收浏览器操作

在第二个窗口运行验收脚本。它创建独立 Chrome 测试配置和本机合成页面，通过 `POST /tasks` 提交任务，再通过 Chrome DevTools 检查实际浏览器状态。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\examples\browser_api_smoke.py
```

成功时应看到 `PASS read-tab`、`PASS open-tab` 和 `PASS cdp-flow`，退出码为 0。第一项读取标签页标题和 URL，并核对浏览器状态。第二项验证新标签页的实际 URL 和标题，并检查原标签页仍在。`cdp-flow` 在指定的现有标签页导航，校验 DOM 读取、CSS 选择器文本和动态等待，还检查找不到元素和 JavaScript 报错时的结果。需要定位失败用例时可单独运行。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\examples\browser_api_smoke.py --case read-tab
.\.venv\Scripts\python.exe -X utf8 .\examples\browser_api_smoke.py --case open-tab
.\.venv\Scripts\python.exe -X utf8 .\examples\browser_api_smoke.py --case cdp-flow
```

更改服务端口后，给验收脚本传 `--api-port`。在验收之外驱动自己的测试 Chrome 时，使用独立用户数据目录和本机调试端口，在任务描述中注明端口。 [Chrome 调试配置说明](https://developer.chrome.com/blog/remote-debugging-port)

在任务的 Python 工具中从 `shadow_interface.helpers` 导入需要的模块。用 `browser_tabs.list_tabs(port=...)` 取得标签页 ID，并作为 `tab` 传给后续工具。用 `browser_page` 观察页面，用 `browser_actions` 操作控件，遇到自定义页面条件或协议命令时用 `browser_cdp`。读取或命令结果可从 `value` 取得。执行失败时查看 `error`，等待条件成功后 `ready` 才会为 `True`。

## 6. 提交自己的任务并查看记录

`POST /tasks` 接受 UTF-8 JSON。下面用一个简单文本任务检查 API 调用方式，可把 `task` 改成自己的任务。

```powershell
$body = @{ task = '请回复 S4-API-OK。' } | ConvertTo-Json -Compress
$response = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/tasks' -Method Post `
    -ContentType 'application/json; charset=utf-8' `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 500
$response.result | Select-Object status, reply, elapsed_seconds, tool_calls
$response.artifacts
```

响应的 `result` 提供任务状态。`completed` 表示执行循环正常结束。浏览器是否真的完成动作，按第 5 步的独立验收判断。

响应的 `run_dir` 和 `artifacts` 指向这次运行的文件。首选看 `result.json`，需要复盘工具调用时看 `trajectory.jsonl`。启动失败时看 API 响应的 `artifacts.runner_log`，或本次运行的 `prime-stderr.log`。记录默认放在项目的 `runs/`。结束后回到服务窗口按 Ctrl+C，等待正在执行的任务收尾。

在浏览器打开 [任务日志查看器](http://127.0.0.1:8765/logs)。当前任务会更新执行阶段和轨迹，历史任务可切换回看。展开模型消息查看前序对话、工具输出和当前回复，展开工具调用查看参数与结果。轨迹中的图片和任务保存的截图都可以查看，启动错误和标准错误可在诊断页检查。若服务启用了 `--token-env`，按界面提示输入本地 API Token。

只回看已有日志时，运行 `\.\.venv\Scripts\python.exe -m s4_task_agent.api --logs-only --port 8766` 并打开 [只读日志查看器](http://127.0.0.1:8766/logs)。自定义任务目录用同一个 `--run-root`。旧任务显示已有记录，新任务还会保存运行阶段、实际系统提示和模型设置，便于按步骤还原上下文。

使用手动 Meta Agent 与 Excel 评测时，另外准备 Git for Windows，确保 PowerShell 能调用 `git`。启动任务 API 后从日志页进入「接口演进」，下载任务模板并按流程操作。迁移演进历史时，保留 `.runtime/evolution/` 以及对应的 `runs/`。 [操作说明](README.md#手动接口演进)

## 7. 故障排查与交接记录

| 现象 | 排查方式 |
| --- | --- |
| `py` 找不到或解释器版本错误 | 用已安装的 64 位 CPython 3.12 可执行文件重复版本检查，再运行安装脚本 |
| 服务拒绝启动并提示缺少密钥 | 核对所选服务、密钥变量名以及 `.env` 是否位于项目根目录。如果真实密钥还没在目标机设置，报告「凭据待补，真实模型验收未执行」 |
| `GET /health` 无法连接 | 检查服务窗口和端口，确保从同一台电脑使用 `127.0.0.1` 调用 |
| 本地任务 API 返回 `409` | 当前有任务执行。等 `busy` 恢复为假再提交 |
| HTTP `502` 或任务 `failed` | 先根据 `runner_log` 或 `prime-stderr.log` 判断是本地启动失败还是模型服务拒绝了请求 |
| 模型服务返回 `401`、`403` 或模型不可用 | 由操作者核对密钥所属服务、项目访问权限、API 根地址和模型 ID |
| OpenAI 返回 `429 credit_balance_exhausted` | 账户预付额度已用完。报告额度阻塞，等操作者处理账单或更换有额度的授权密钥后重跑 |
| Chrome 找不到或 DevTools 启动超时 | 确认 Chrome 可运行，必要时向验收脚本传 `--chrome` 和真实路径，保留独立测试配置 |
| 浏览器脚本显示 `FAIL` | 记录失败用例名、错误码和本地运行记录。HTTP 响应正常时仍按实际浏览器状态判定 |

额度、组织限额和暂时性限流均可能产生 HTTP 429。按服务返回的具体错误码处理。 [OpenAI 用量和额度排查](https://help.openai.com/en/articles/6614457-troubleshooting-api-usage-and-spend-limits)

验收报告记录安装检查、provider 和模型 ID、`/health` 结果、`read-tab`、`open-tab` 和 `cdp-flow` 各自的通过或阻塞原因，以及可在目标电脑复查的 `run_dir` 或相对路径。需要继续交接时使用源码包和公开模板，本机凭据及执行产物留在本机。
