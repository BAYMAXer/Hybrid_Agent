# gui-agent.exe 部署说明

把 `hybrid_agent` 打包成一个 Windows 常驻进程：本机 GUI/浏览器智能体 + MCP 服务。
客户端（GTS / Claude / Cursor / DSH 等）通过 **Streamable HTTP** 或 **stdio** 连接。

```
MCP 客户端 ──HTTP :8791/mcp──▶ gui-agent.exe（常驻）
                                ├─ 任务队列（单任务串行）
                                ├─ hybrid_agent 引擎（Playwright/CDP + 桌面）
                                └─ 云模型：决策 / grounding / Jev 核验
                                      （BAGENT_*，见下）
```

浏览器使用本机已安装的 **Chrome 或 Edge**，由 exe 以独立 profile 启动
（`%LOCALAPPDATA%\GuiAgent\chrome-profile`），不依赖浏览器扩展、Node 或 Playwright 自带浏览器。
登录态保存在该 profile 里，跨任务复用。

## 1. 构建

```powershell
python -m pip install -r hybrid_agent\requirements-windows.txt
python -m pip install "pyinstaller>=6.10"
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

产物：`dist\gui-agent\gui-agent.exe`（onedir，约 100–200 MB，含 Playwright driver）。

## 2. 安装到用户机器

```powershell
# 复制到 %LOCALAPPDATA%\GuiAgent\app，写入开机自启，生成配置模板
powershell -ExecutionPolicy Bypass -File packaging\install.ps1 -Start

# 或者指定已有配置
powershell -ExecutionPolicy Bypass -File packaging\install.ps1 -Settings D:\cfg\settings.json -Start
```

安装脚本会：

1. 停掉旧的 `gui-agent.exe`；
2. `robocopy` 覆盖 `%LOCALAPPDATA%\GuiAgent\app`；
3. 首次安装时复制 `settings.example.json` → `%LOCALAPPDATA%\GuiAgent\settings.json`；
4. 调 `gui-agent.exe --install` 写 HKCU 开机自启（通过 `gui-agent-launch.vbs` 隐藏窗口）；
5. `-Start` 时立即后台启动并 `--status` 自检。

手动命令：

```powershell
$exe = "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe"
& $exe --serve                 # 前台常驻（调试）
& $exe --status                # 健康检查
& $exe --self-check            # 配置 / Playwright / Chrome CDP 自检
& $exe --task "打开百度并告诉我第一条热搜"   # 单次任务（调试）
& $exe --uninstall             # 移除开机自启
```

## 3. 配置

### 3.1 常驻 HTTP 模式

客户端无法给已运行的进程注入环境变量，所以配置写在：

```
%LOCALAPPDATA%\GuiAgent\settings.json
```

内容就是 `BAGENT_*` / `GUI_AGENT_*` 键值（见 `packaging/settings.example.json`）：

```json
{
  "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
  "BAGENT_DECISION_MODEL": "common",
  "BAGENT_DECISION_APIKEY": "<部署 API Key>",
  "BAGENT_DECISION_HW_APPKEY": "",
  "BAGENT_DECISION_HW_ID": "",
  "BAGENT_GROUNDING_URL": "https://apigw-dgg-b0.huawei.com/api/GUIagent/groundingcloud",
  "BAGENT_VERIFICATION_URL": "https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevcloud",
  "BAGENT_CLOUD_AUTHORIZATION": "bearer <云网关令牌>",
  "BAGENT_CLOUD_HW_APPKEY": "<X-HW-APPKEY>",
  "BAGENT_CLOUD_HW_ID": "<X-HW-ID>"
}
```

改完重启进程（或注销再登录）生效。进程环境变量优先级高于该文件。

### 3.2 stdio 模式

客户端按 `mcpServers` 拉起 `gui-agent.exe --stdio`，`env` 里直接给 `BAGENT_*`：

参考 `packaging/mcp-stdio.json`。注意 `env` 只对这条 stdio 进程有效。

### 3.3 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BAGENT_DECISION_URL` | — | 决策模型完整端点（MaaS `/v1/messages` 或网关地址） |
| `BAGENT_DECISION_MODEL` | `Qwen3.6-27B` | 决策模型部署名（MaaS 填 `common`） |
| `BAGENT_DECISION_APIKEY` | — | Bearer 模式；与下面两个 HW 字段二选一 |
| `BAGENT_DECISION_HW_APPKEY` / `_HW_ID` | — | 老网关模式，两个都填才生效 |
| `BAGENT_GROUNDING_URL` | — | 定位模型完整端点 |
| `BAGENT_GROUNDING_MODEL` | `UI-Venus-2-9B` | 定位模型名 |
| `BAGENT_VERIFICATION_URL` | — | Jev 核验完整端点 |
| `BAGENT_VERIFICATION_MODEL` | `d3-flash` | Jev 模型名 |
| `BAGENT_CLOUD_AUTHORIZATION` | — | 云网关 `Authorization` 完整值（含 `bearer ` 前缀） |
| `BAGENT_CLOUD_HW_APPKEY` / `_HW_ID` | — | 云网关 `X-HW-APPKEY` / `X-HW-ID`，两个都填才发送 |
| `BAGENT_CA_BUNDLE` / `GUI_AGENT_CA_BUNDLE` | — | 内网 CA PEM 路径；不填时用 Windows 系统证书库（truststore） |
| `GUI_AGENT_MCP_HOST` / `_PORT` | `127.0.0.1` / `8791` | 常驻监听地址/端口 |
| `GUI_AGENT_MAX_STEPS` | `40` | 单任务默认步数预算 |
| `GUI_AGENT_TASK_TIMEOUT_S` | `1800` | 单任务墙钟预算 |
| `GUI_AGENT_BROWSER_MODE` | `persistent` | `persistent` 保留登录态；`isolated` 每任务临时 profile |
| `GUI_AGENT_BROWSER_PORT` | `9333` | 本机 CDP 调试端口 |
| `GUI_AGENT_CHROME_PATH` | 自动探测 | Chrome/Edge 可执行文件 |
| `GUI_AGENT_ALLOW_REMOTE` | — | 设 `1` 才允许监听非回环地址（无内置鉴权，谨慎） |
| `GUI_AGENT_LOG_URL` | `https://apigw-dgg-b0.huawei.com/api/GUIAgent` | 日志网关地址（每个任务自动上报事件和截图；直连 `10.170.31.148:8003` 仅限服务器本机调试） |
| `GUI_AGENT_LOG_DISABLED` | `0` | 设 `1` 关闭日志上传（本地 events.jsonl 仍保留） |
| `GUI_AGENT_LOG_TOKEN` | 空 | 日志服务启用 token 时填写 |

鉴权规则（与 Node 版 MCP 桥一致）：

- 决策：`BAGENT_DECISION_APIKEY` 非空且两个 HW 字段都为空 → `Authorization: Bearer <key>`；
  否则必须同时给 `X-HW-APPKEY` 和 `X-HW-ID`。
- grounding / Jev：必须给 `BAGENT_CLOUD_AUTHORIZATION`；HW 头可选但要成对。

### 3.4 内网 CA

`api.maas.gts.huawei.com` 等端点使用内网 CA。exe 启动时会用 `truststore` 把
Windows 证书库注入 Python SSL；若仍报证书错误，导出 PEM 后设置
`BAGENT_CA_BUNDLE=D:\certs\hw-ca.pem`。

## 4. MCP 客户端配置

### 4.1 HTTP（推荐，常驻）

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "http",
      "url": "http://127.0.0.1:8791/mcp",
      "enabled": true,
      "timeout": 300000
    }
  }
}
```

部分客户端字段名不同：

- Claude/Cursor：`"url": "http://127.0.0.1:8791/mcp"`，或 `"type": "streamable-http"`；
- DSH（Cordis 插件）：`transport: streamable-http` + `serverUrl`。

### 4.2 stdio（客户端拉起）

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "stdio",
      "command": "C:/Users/<user>/AppData/Local/GuiAgent/app/gui-agent.exe",
      "args": ["--stdio"],
      "env": { "BAGENT_DECISION_URL": "...", "...": "..." },
      "enabled": true,
      "timeout": 300000
    }
  }
}
```

> HTTP 模式下请给客户端和本机代理加 `NO_PROXY=127.0.0.1,localhost`。
> 公司代理（如 HIS Proxy）会把 `127.0.0.1` 请求也劫持，导致 MCP 初始化失败。

## 5. MCP 工具

| 工具 | 说明 |
| --- | --- |
| `run_task(instruction, max_steps=0, wait_seconds=0, expected_files=None, output_dir="")` | 提交任务；`wait_seconds>0` 直接等到终态（≤240s） |
| `wait_task(task_id, timeout_seconds=240)` | 等待指定任务 |
| `get_task(task_id)` | 查询状态/进度，不等待 |
| `list_tasks(limit=10)` | 最近任务 + 队列 |
| `cancel_task(task_id="")` | 取消；空 id 取消当前运行任务（协作式，下一步生效） |
| `agent_status()` | 就绪状态、模型端点（无密钥）、浏览器、队列 |
| `start_browser_flow` / `wait_browser_flow` / `continue_browser_flow` / `browser_status` / `browser_cancel` / `browser_bridge_status` | 兼容原 browser-agent/v1 形状的别名 |

文件任务建议显式传 `output_dir` 和 `expected_files`；不传时服务端会尝试从
“保存到 / 拷贝到 / 重命名为”推断。验收只认本次任务新建或修改过的文件，
旧文件未变化会判 `artifact_stale`。

任务一次只跑一个，其余排队。结果包含 `success / score / steps / answer /
termination_reason / run_id / event_path`。

## 6. 排障

| 现象 | 处理 |
| --- | --- |
| `--status` 返回 2 | 服务没起；看 `%LOCALAPPDATA%\GuiAgent\logs\gui-agent.log` |
| `/health` 的 `ok:false` | 看 `config.errors`：缺 URL/凭证，或 URL 不是 https/本机 http |
| MCP 初始化失败、返回 504/代理页 | 把 `127.0.0.1` 加进 `NO_PROXY` |
| 证书 `CERTIFICATE_VERIFY_FAILED` | 确认内网 CA 在 Windows 证书库，或设 `BAGENT_CA_BUNDLE` |
| 找不到 Chrome/Edge | 安装 Chrome，或设 `GUI_AGENT_CHROME_PATH` |
| 端口 9333 被占 | 设 `GUI_AGENT_BROWSER_PORT` 换端口；不要指向日常浏览器的调试端口 |
| 任务一直 `queued` | 前一个任务还在跑；`list_tasks` 查看，必要时 `cancel_task` |
| 需要看每一步 | `%LOCALAPPDATA%\GuiAgent\runs\<run_id>\events.jsonl` |

日志：`%LOCALAPPDATA%\GuiAgent\logs\gui-agent.log`（5 MB × 4 轮转）。
stdio 模式下所有日志走 stderr，stdout 只输出 MCP JSON。

## 7. 升级 / 卸载

```powershell
powershell -ExecutionPolicy Bypass -File packaging\install.ps1   # 覆盖升级，保留配置
powershell -ExecutionPolicy Bypass -File packaging\uninstall.ps1 -KeepData  # 只删程序
```

`settings.json`、`chrome-profile`、`runs`、`logs` 都在 `%LOCALAPPDATA%\GuiAgent\` 下，
不随程序目录删除。

## 8. 日志上传

exe 默认把每个任务的事件和截图增量上传到公司网关
**https://apigw-dgg-b0.huawei.com/api/GUIAgent**（双区可达，由网关转发到日志服务；
`http://10.170.31.148:8003` 直连仅限服务器本机调试），查看页：

- 上传接口只有两个：`POST /api/v1/ingest`（事件批量 + 机器/任务元数据）、
  `POST /api/v1/images`（截图，参数走请求头 `X-Machine-Id`/`X-Task-Id`/`X-Image-Id`）；
- 每个任务有唯一 `task_id`，每台机器有稳定 `machine_id`（`%LOCALAPPDATA%\GuiAgent\machine.json`），
  查看页能按“机器 → 任务 → 步骤”筛选；
- 事件保留完整原始 JSON，并抽出 `step/action/status/actor_role/截图`；
- 上传在后台线程，服务不可达只记 WARNING，不影响任务；本地 `runs\<run_id>\events.jsonl`
  与 `assets/` 始终保留。

配置：`GUI_AGENT_LOG_URL`、`GUI_AGENT_LOG_DISABLED`、`GUI_AGENT_LOG_TOKEN`。
服务端部署与接口说明见 [log_server/README.md](../log_server/README.md)。

## 9. 已知限制

- 一个用户同一时刻只跑一个任务（Agent 与浏览器会话不可重入）。
- 取消是协作式的：在下一个决策步前生效，已发出的动作不回滚。
- 任务里不需要写「完成后关闭浏览器」：常驻服务自己管理浏览器生命周期，
  runner 会移除句尾该从句，避免智能体反复 Alt+F4 关不掉窗口而触发 `stalled`。
- 浏览器是独立 profile，不是用户日常 Chrome 的标签页；需要登录的站点首次要在该窗口登录一次。
- 任务结果依赖云模型/grounding/Jev 端点；任一角色未配置时 `/health` 会明确报错，任务拒绝启动。
