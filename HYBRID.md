# S4 单任务 Hybrid 执行与验证

本轮的设备、计时口径、逐项数据及未覆盖范围见 [验证记录](HYBRID_RESULTS.md)。

另一台电脑使用 Qwen3.8 27B API 时，请按 [Windows 网关部署指南](DEPLOYMENT.md) 操作。下面不带 `--configured` 的开发服务和模型测试命令保留本地 2B 对照。`hybrid_dev.py`、`browser_first_step.py`、`hybrid_model_smoke.py` 可显式加 `--configured` 读取目标电脑的网关配置。`hybrid_report.py` 会核对各轮的实际 provider、模型 ID 与推理预算。

## 开发环境

本轮以 `agent_s4_browser@5c3720f714ac3a7fd943de1a39ba17f38b9d07a1` 为对照。原机启用的 `seed@de7a5e985b46` 与该提交在 `_playwright_session.py` 和 `playwright_events.py` 上存在差异。普通任务尊重当前启用版本。切换工作区代码不会刷新旧 seed，也不会自动发布新增的 `browser`、`docs.excel_cell` 或 `cli_ops.extract_zip`。

在项目根目录执行以下命令，使用当前工作区的工具启动独立开发服务。第一次使用时将自动创建开发 seed。服务启动前会将它导出，按文件逐一比对 Python 源码，忽略换行差异。更新工具后先退出开发服务，再次执行相同命令。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py examples\hybrid_dev.py --serve
```

另一个终端可通过 `.\.venv\Scripts\python.exe -m s4_task_agent --port 8876 --task "读取指定的本地文件……"` 提交任务。用 Ctrl+C 停止开发服务。

- 开发根目录为 `.runtime/hybrid-validation`。接口版本按源码摘要存入 `stores/<摘要>`。交互运行使用 `interactive/runs` 和 `interactive/chrome`，各实验另有自己的运行目录与 Profile。
- 检查 `input.json`、`result.json` 的 `interface_commit` 与启动时打印的提交一致。`browser-events.jsonl` 在任务目录中，记录窗口、登录、提交保护和释放事件。它不记录登录凭据、表单字段值、Playwright 连接地址或管道密钥。
- 项目默认 `.runtime/evolution-playwright` 留给原演进机制。开发服务只用于本机验证。若想评测自定义候选，请再选一个独立的 `--evolution-root`，避免改变开发 seed 的启用状态。

## 实施与文件

| 阶段 | 入口与边界 |
| --- | --- |
| 1　对照 | `examples/browser_first_step.py` 从 Git 归档创建对照源码并检查版本。`examples/hybrid_dev.py` 核对实际工具。`examples/hybrid_report.py` 从轨迹复查参数和 Python 错误。 |
| 2　统一执行 | `s4_task_agent/__main__.py` 为普通任务组装通用提示词。`shadow_interface/cli.py` 和 `catalog.py` 从实际导出版本发现可用类别、简要用法及按需签名。普通任务不分类，不强制首轮列页。 |
| 3　按需会话 | `api.py`、`worker.py`、`task_client.py` 保持串行提交。`prime.py` 只配置任务内核和外围超时。`runtime_client.py` 与 `_playwright_session.py` 在首次调用申请连接，并兼容旧版本的会话入口。Prime 核心、消息、REPL 和工具协议保持不变。 |
| 4　常驻实例 | `browser_service.py` 持有单个 Chrome、专用 Profile 和任务窗口。`browser_runtime.py` 共享配置锁和主机识别，保留原评测生命周期。 |
| 5　操作和恢复 | `helpers/browser.py` 合并导航与观察，按页面返回链接和操作提示。`playwright_actions.py` 防重复提交。`playwright_events.py` 修正等待参数。`browser_auth.py`、`runtime_state.py`、`run_logs.py` 与 `dashboard/app.js` 负责应用核验、暂停计时和进度显示。 |
| 6　跨工具验收 | `docs.py` 按工作表、表头和实际行号读取单元格，`cli_ops.py` 用 Python 标准库受限解压到新目录，`atree.py` 校验窗口、焦点、可写性后通过 UIA 写入并回读。下文列出联合验证入口。 |

普通任务从接口清单发现所有可用类别。规则只在提示词中补充显式提及的工具名称、文件扩展名和调用示例，既不筛选工具也不申请资源。模型可以在同一个 Python 内核中随时调用另一类别。没有单独的分类推理请求。

每个普通任务获得一个独立的本机命名管道。浏览器第一次实际使用时才会启动。服务通过 Playwright 管理本机 Chrome 的持久上下文，通过浏览器级 CDP 创建可见独立窗口，使用 Playwright 的绑定连接把操作交给当前任务内核。服务保留一个空白管理页，避免最后一个任务窗口关闭时进程退出。管理窗口尽量隐藏，隐藏失败时可能显示最小化窗口。对应页面从任务工具的页面列表中排除。

每次任务结束撤销绑定，关闭专用实例中的任务页、弹窗与标签。勿在专用实例中手动开展其他工作。此设计共享站点存储，不提供多租户隔离。该内核能执行 Python，不是权限沙箱。仅在可信环境使用。普通任务的 `--mode browser/desktop`、`--headed` 和 `--browser-profile` 仅为向后兼容保留。受控 `--browser-evaluation` 仍按指定起始 URL 启动独立临时上下文，关闭前保存证据，沿用既有评分器。

## 登录和异常处理

通过服务启动前的 PowerShell 环境变量配置站点别名或登录确认条件。下列域名是示例。别名只在模型实际选择浏览器工具后解析。文件正文中的 URL 不会触发规则导航。

```powershell
$env:AGENT_S4_SITES='{"iBuy":"https://orders.example.invalid/"}'
$env:AGENT_S4_LOGIN_CHECKS='{"https://orders.example.invalid":{"selector":"#account","text":"采购测试账号"}}'
.\.venv\Scripts\python.exe -m s4_task_agent.api --login-host login.example.invalid --login-timeout 300
```

- 在已知登录主机上先等待 3 秒供自动重定向。需要人工登录时，原调用等待，`GET /health` 可查看 `waiting_login`。登录等待单独累计，API 和 Prime 外围执行器共享单调时钟。停留期间请在原窗口登录。
- 默认核验原应用的协议、主机、端口与页面就绪状态。指定确认条件后还需可见元素及可选文本匹配。仅凭来源地址无法核对账号。对同域登录、弹窗登录、跨应用跳转和真实企业 SSO 需要按站点适配并验收。
- 登录成功后重新观察页面。无法确认写入结果时不要重复操作。等待到期返回 `login_timeout`。关闭登录窗口可中止等待。HTTP 客户端断开不会撤销已受理的任务。
- 浏览器连接中断后最多重建并重试一次安全导航。可能已经执行写入时不自动重放，返回 `needs_review`。连续丢失连接时返回 `browser_failed`。重复点击同一标准 HTML 表单的提交按钮，若目标和可见业务字段相同，第二次请求会被拦截并要求核验。该保护针对新版 `playwright_actions.click`，不覆盖任意脚本、回车、自定义导出或 GUI 操作。涉及业务副作用时仍须核对服务端记录。
- CLI 与 API 共享任务锁，遇忙返回 HTTP 409。CLI 自动启动的服务在没有显式 `--token-env` 时使用本机随机令牌，保存在忽略目录 `.runtime/service-<端口>.token`。服务维护期间先等待任务完成，再执行 `python -m s4_task_agent --stop-service`。手动启动的 API 使用 Ctrl+C 停止。不要向外网转发服务。

## 验证命令

下列脚本使用测试页、合成订单和专用测试窗口。请保持 Windows 桌面解锁。固定响应测试使用本机生成的工具调用，通过真实 Prime、Python 和 Chrome 执行，不用于计算模型成功率。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m examples.hybrid_unit
& $py -m examples.browser_helpers_smoke
& $py examples\hybrid_cli_smoke.py
& $py examples\hybrid_compat_smoke.py
& $py examples\hybrid_recovery_smoke.py
& $py examples\hybrid_order_smoke.py
$env:S4_TEST_LOGIN_DELAY = "76"
& $py examples\hybrid_smoke.py
Remove-Item Env:\S4_TEST_LOGIN_DELAY
```

`hybrid_compat_smoke.py` 复制原工具仓库和 SQLite 后仅在副本生成候选。原库存在时请在空闲状态运行。`hybrid_order_smoke.py` 用测试应用验证订单 `000123`、异步导出、下载、解压、回到原网页、桌面写入及焦点不符时拒写。`hybrid_smoke.py` 检查同一任务 ID、内核进程和随机变量、历史工具消息、未提交草稿、Cookie、独立窗口及登录超时。`hybrid_recovery_smoke.py` 在测试实例上主动断开浏览器连接，检查一次重建、第二次中止和写入后不重试。

本地模型测试应串行执行。使用 `bootstrap.py` 固定的 Qwen3.5-2B Q4_K_M、mmproj-F16 和 llama.cpp b12648，使用同一个预热进程。若未运行服务，可以在单独的 PowerShell 窗口启动它。

```powershell
$dir = ".\.runtime\local-model"
& "$dir\llama-server.exe" -m "$dir\Qwen3.5-2B-Q4_K_M.gguf" --mmproj "$dir\mmproj-F16.gguf" --no-mmproj-offload --alias qwen3.5-2b --host 127.0.0.1 --port 18765 --jinja --reasoning off --temp 0.3 -c 24576 -np 1 -t 8 -tb 12
```

在另一终端执行。每次用未使用过的标签保存结果。脚本默认每类预热一次，再运行 10 轮。`--rounds 2` 可复测本轮小样本。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py examples\browser_first_step.py --baseline --label base-check --rounds 2
& $py examples\browser_first_step.py --label current-check --rounds 2
& $py examples\hybrid_report.py base-check current-check
& $py examples\hybrid_model_smoke.py
& $py examples\hybrid_model_smoke.py --guided
```

最后两条命令分别验证自然语言多步任务、带方法和返回类型提示的多步任务。后者保存在独立的 `guided-*` 目录。`outcome_verified` 记录结果核验，`success` 还要求全程无 Python 工具错误。

## 发布与回退

保留旧部署文件和已启用接口版本。先在开发服务确认新接口与模型样例，再在独立副本验证选定候选。发布前重新核对站点登录规则、下载目录、目标账号与接口提交。需要回退时，在任务结束后停止新服务，切回先前部署及原版本库。候选可由演进页切回已启用版本。避免删除或覆盖原数据库、配置目录和已下载文件，也不要重跑结果未知的业务步骤。本轮未修改原库的启用记录，未回退项目 Git 历史。
