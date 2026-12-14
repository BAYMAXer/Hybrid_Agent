# 在另一台 Windows 电脑部署 S4 Hybrid 并验证 Qwen3.8 27B

## 交给目标机 Agent 的任务

> 请在本机部署 `BAYMAXer/Hybrid_Agent` 的 `hybrid` 分支，按本文从环境检查执行到验收报告。使用现有 Qwen3.8 27B 网关，跳过本地模型下载。先做离线测试，再确认实际模型 ID，最后用合成任务验证真实模型。保护已有的 `.env`、接口演进历史、浏览器 Profile 和用户文件。缺少地址、模型 ID 或凭据时先完成离线部分，明确记录阻塞项。不要猜地址、打印密钥或悄悄改用其他模型。不要把固定响应的测试结果计入模型成绩。

本次改动在 `5c3720f` 上实施。普通任务使用一个 Prime 对话和持久 Python 内核，可在文件、文档、浏览器、Python、CLI、GUI、Windows UI Automation 之间切换。API 和命令行共享串行服务。Chrome 在首次浏览器调用时按需启动，每项任务使用新窗口，结束时关闭任务页，保留专用配置和进程。登录等待与浏览器恢复由运行时处理。

[实现边界、目录与回退](HYBRID.md) · [2B 测试记录和已知失败](HYBRID_RESULTS.md) · [Qwen 配置模板](.env.qwen.example)

**此次重点验收跨工具任务。** 本机 2B 版本在六个纯网页样本中全部通过，四次自然语言跨工具尝试均超时。27B 验证要独立核对文件内容、原网页复用和桌面查询。不要用模型自报完成或 `completed` 代替验收。

## 1. 取得源码并检查 Windows

使用 Windows x64、64 位 CPython 3.12、Git for Windows 和本机 Google Chrome。以交互式普通用户运行 PowerShell，保持桌面解锁。桌面测试会临时打开测试应用并切换焦点。不要在使用者正在编辑文档的桌面上跑自动化。

在新的工作目录克隆，保留历史供 `5c3720f` 基线对照使用。

```powershell
git clone --branch hybrid --single-branch https://github.com/BAYMAXer/Hybrid_Agent.git S4-Hybrid
Set-Location -LiteralPath .\S4-Hybrid
git branch --show-current
git rev-parse HEAD
git status --short
```

也可解压本次提供的源代码 ZIP，进入包含 `bootstrap.py` 的目录。ZIP 不含 Git 历史，可执行当前版本验收。即便使用 ZIP，工具版本库仍需要本机能执行 `git`。不要把本机的 `.venv`、`.runtime`、Chrome Profile、日志或凭据复制到目标机。

```powershell
Get-Item -LiteralPath .\bootstrap.py, .\.env.qwen.example, .\examples\hybrid_dev.py
git --version
py -3.12 -c "import platform,struct,sys; print(platform.python_implementation(),sys.version,platform.machine(),struct.calcsize('P')*8)"
```

若没有 `py`，使用已验证的 64 位 CPython 3.12 的 `python.exe` 替换后续 `py -3.12`。安装和模型推理是两条网络路径，分别确认目标机能访问依赖源、Prime 安装包、Playwright 浏览器资源以及获授权的模型网关。

## 2. 安装并进行离线验收

以下命令均在项目根目录执行。不同 PowerShell 窗口需各自定义 `$py`。

```powershell
py -3.12 bootstrap.py --skip-local-model
if ($LASTEXITCODE -ne 0) { throw "bootstrap failed" }
$py = ".\.venv\Scripts\python.exe"
& $py -m pip check
& .\.runtime\prime-agent\prime-agent.exe --version
& $py -X utf8 -m shadow_interface capabilities --summary
& $py -X utf8 -m examples.hybrid_unit
& $py -X utf8 examples\hybrid_gateway_smoke.py
& $py -X utf8 -m examples.browser_helpers_smoke
& $py -X utf8 examples\hybrid_smoke.py
& $py -X utf8 examples\hybrid_order_smoke.py
```

- 安装会准备 Python 环境、Prime Agent 0.10.5 和评测用 Chromium。不会下载 Qwen 权重或启动 llama.cpp。普通 Hybrid 任务默认使用已安装的本机 Chrome。
- 检查每个命令的退出码。`hybrid_gateway_smoke.py` 用本机临时网关验证 Bearer、流式工具调用、工具结果回传和参数，不接触真实 27B。`hybrid_smoke.py` 检查跨工具会话、登录暂停和超时。`hybrid_order_smoke.py` 核验合成订单、ZIP、原页、桌面回读和重复提交拦截。
- 若需进一步复核，执行 `examples\hybrid_cli_smoke.py`、`examples\hybrid_recovery_smoke.py` 和 `examples\hybrid_compat_smoke.py`。最后一项会复制已有接口库到隔离目录，请在原服务空闲时运行。

## 3. 配置 Qwen3.8 27B 网关

本项目已保留两种传输协议。默认按目标网关提供 OpenAI 兼容 Chat Completions 来部署。若实际网关协议不同，请先确认接口契约。这里的「Qwen3.8 27B」是部署目标名称，**不能据此推断网关的精确模型 ID、上下文上限或视觉支持**。

```powershell
if (-not (Test-Path -LiteralPath .\.env)) {
    Copy-Item -LiteralPath .\.env.qwen.example -Destination .\.env
}
Get-ChildItem Env: | Where-Object Name -like 'S4_MODEL_*' | Select-Object Name
```

请由操作者在目标机本地填写 `.env` 或配置当前进程环境变量。已有 `.env` 时保留其他配置，只处理下表列出的项。进程环境变量优先于文件。不要把真实密钥放入聊天、提交、启动参数或报告。

| 变量 | 填法 |
| --- | --- |
| `S4_MODEL_PROVIDER` | 兼容 Chat Completions 时填 `compatible`。只在网关确实提供 Responses API 时选择 `openai`。 |
| `S4_MODEL_BASE_URL` | 填网关给出的 API 根地址，含其真实路径前缀，例如 `https://gateway.example.invalid/v1`。示例地址不可用。不要附加 `/chat/completions`、`/responses`、查询参数或密钥。 |
| `S4_MODEL_ID` | 填网关指定的 Qwen3.8 27B 部署 ID 或别名，保留大小写、斜杠和版本后缀。可向网关管理员确认，或使用该服务已授权的模型清单。 |
| `S4_MODEL_API_KEY_ENV` | 填存放密钥的变量名，建议 `S4_MODEL_API_KEY`。不要在这里填密钥本身。 |
| `S4_MODEL_API_KEY` | 填本机专用密钥，或通过同名环境变量提供。只有确认网关允许匿名调用时才同时清空此项和上一项。 |

兼容接口请求会发到 `<BASE_URL>/chat/completions`。网关需要支持流式响应、`tools`、流式 `tool_calls`、`tool_call_id` 与工具结果回传，并接受 `max_tokens`。需要截图理解或视觉定位时另测图像输入。如果网关只提供文本能力，先测试结构化浏览器、文件和 AX；不要据此报告视觉验收通过。

### 推理参数和入口

| 入口 | 模型来源与用途 |
| --- | --- |
| `examples\hybrid_dev.py --configured --serve` | 本轮推荐。加载显式网关配置并锁定工作区接口。默认端口 8876。 |
| `examples\hybrid_dev.py --serve` | 保留原 2B 本地对照，端口 18765，需已安装本地模型。**目标机调用 27B 时务必加 `--configured`。** |
| `python -m s4_task_agent.api` | 通用 API，读取环境和 `.env`，默认端口 8765，尊重原有演进库启用版本。支持显式 `--provider`、`--base-url`、`--model`、`--api-key-env` 以及推理参数。 |
| `.env.example` | 保留既有 Responses API 模板。通过 `--provider openai` 使用原接口。 |

为了与 2B 对照保持一致，`--configured` 验证入口固定上下文 24576、最大输出 2048、Prime 的 `thinking=off`、任务执行预算 120 秒。这是客户端请求配置，服务端真实模型版本、采样、上下文和思考策略需要由网关确认。网关容量不足时，可在通用 API 单独实验其他参数，另行记录，避免混入固定条件对照。

## 4. 预检和启动服务

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 examples\hybrid_dev.py --configured
if ($LASTEXITCODE -ne 0) { throw "Check gateway settings before starting S4" }
& $py -X utf8 examples\hybrid_dev.py --configured --serve --port 8876
```

第一条 Python 命令只检查配置、导出接口并比对 Python 源码，不向网关发请求。确认打印的 provider、模型 ID、推理参数和 `Pinned` 提交符合预期。不同电脑首次创建的 seed 提交哈希可能不同，以本机比对通过的导出内容和实际运行记录为准。第二条命令保持前台运行。

- 工具版本在 `.runtime/hybrid-validation/stores/<摘要>`，任务与专用 Chrome 配置在 `.runtime/hybrid-validation/configured/`。原 `.runtime/evolution-playwright` 不切换版本。
- 内网应用可在启动命令后增加 `--login-host 实际登录主机名 --login-timeout 300`。首次访问请在专用任务窗口人工登录。确认账号后再执行真实业务。身份核验配置见 [登录和异常处理](HYBRID.md#登录和异常处理)。
- S4 仅监听回环地址。如需给本机任务 API 加鉴权，可在服务和客户端进程中分别设置 `S4_TASK_API_TOKEN`，启动服务加 `--token-env S4_TASK_API_TOKEN`。这是本机任务令牌，与模型网关密钥分开使用。

## 5. 验收真实模型

另开 PowerShell，回到项目根目录。先检查服务连通性，再发送只含合成数据的模型任务。工具调用可能把提示词、测试页内容、文件路径、前台标题或图像发送给配置的模型服务。请使用已授权的网关和无敏感信息的测试桌面。

```powershell
$py = ".\.venv\Scripts\python.exe"
$base = "http://127.0.0.1:8876"
Invoke-RestMethod -Uri "$base/health"
$headers = @{}
if ($env:S4_TASK_API_TOKEN) { $headers.Authorization = "Bearer $env:S4_TASK_API_TOKEN" }
$body = @{task='Use the files helper to write the text S4-API-OK to check.txt in the task folder, read it back and report it.'} | ConvertTo-Json -Compress
$r = Invoke-RestMethod -Uri "$base/tasks" -Method Post -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 600
$r.result | Select-Object status, provider, model, interface_commit, tool_calls, tool_errors, elapsed_seconds
$r.run_dir
if ($r.result.status -ne 'completed' -or $r.result.tool_calls -lt 1) { throw 'Model or tool call failed' }
if ((Get-Content -LiteralPath (Join-Path $r.run_dir 'check.txt') -Raw -Encoding UTF8).Trim() -ne 'S4-API-OK') { throw 'Wrong file content' }
& $py -X utf8 -m examples.browser_api_smoke --api-port 8876 --timeout 600
```

`GET /health` 只说明本地服务状态。检查第一项真实任务的 `model` 与所要求的部署 ID 完全相符，`interface_commit` 与预检的 `Pinned` 一致。检查 `check.txt` 是实际文件，并确认没有浏览器任务窗口。接着核对网页读取、详情新标签和表单三项。可在 [本机任务日志](http://127.0.0.1:8876/logs) 查看进度。

CLI 同样支持 `.\.venv\Scripts\python.exe -m s4_task_agent --port 8876 --task "任务内容"`。若有本地鉴权，附加 `--token-env S4_TASK_API_TOKEN`。先确认 8876 服务正在运行，避免 CLI 自动启动另一套默认配置。

### 跨工具任务与可复测的网页对照

结束上面的任务后，用 Ctrl+C 关闭开发服务。下面的脚本各自启动临时 S4 服务，在独立目录中执行，模型仍由 `--configured` 选择。每项会消耗真实模型额度，按顺序执行。先看自然语言任务，再单列带提示的结果。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 examples\hybrid_model_smoke.py --configured
& $py -X utf8 examples\hybrid_model_smoke.py --configured --guided
$label = "qwen27-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
& $py -X utf8 examples\browser_first_step.py --configured --label $label --rounds 2
& $py -X utf8 examples\hybrid_report.py $label
```

- `hybrid_model_smoke.py` 检查纯文件和 Files → Browser → Files → 原网页 → GUI。核对 `outcome_verified` 与 `success`。后者还要求零工具错误。记录失败位置及实际产物。脚本正常退出也可能含失败样本。
- `browser_first_step.py` 每类先预热一次，再按 `--rounds` 运行。两轮共 9 次任务，正式样本 6 个。检查摘要、每个 `results.jsonl`、`browser-events.jsonl` 和必要的 `trajectory.jsonl`。网页总分以实际内容、两页共存和提交次数为据。
- 需要严格回归时，在同一台机器同一网关执行 `& $py examples\browser_first_step.py --configured --baseline --label "$label-base" --rounds 2`，然后执行 `& $py examples\hybrid_report.py "$label-base" $label`。对照需要 Git 历史中的 `5c3720f`。原始提交的持久浏览器配置位于专用归档目录，跨次比较请记录冷启动和登录条件。不要直接用另一台机器的 2B 耗时推断代码改动收益。

## 6. 排障和交接

| 现象 | 处理 |
| --- | --- |
| 启动行显示 `qwen3.5-2b` 或进入本地模型启动 | 检查 `--configured`、当前进程的旧环境变量、服务端口和实际 `input.json`。修改配置后重启服务。 |
| 模型服务 401、403 或 404 | 核对鉴权变量名、部署访问权限、网关根地址、协议和模型 ID。不要回显完整请求头。 |
| 400、422 或生成文本但没有工具调用 | 核对流式 Chat Completions 工具参数、模型工具调用能力、`max_tokens` 和上下文限制。文本探测成功不足以确认工具协议可用。 |
| 429、超时、证书或网络故障 | 检查配额、服务负载、目标机网关连通性和企业证书链。保留原始失败样本。 |
| S4 409、`waiting_login`、`needs_review` | 服务正在执行另一任务、等待原窗口登录或需要人工核对业务结果。提交状态未知时先查记录。 |
| 找不到 Chrome 或 Profile 被锁定 | 检查本机 Chrome、交互桌面和专用配置占用。预装的 Chromium 可用于原受控评测。 |

交接报告列出源码提交、Python/Prime/Chrome 版本、接口摘要、实际 provider 和模型 ID、参数、各项通过数、首次有效操作耗时中位数、总耗时、工具错误、失败原因及可复核的本地运行目录。区分固定响应测试、自然语言真实模型任务和带提示任务。不要附带密钥、Cookie、内部页面截图或整份原始日志。
