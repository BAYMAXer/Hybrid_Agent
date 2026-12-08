# GUI Agent（gui-agent）项目说明

> 面向接手者的总入口。目标：读完这一份，就能知道系统怎么设计、怎么跑、怎么调 MCP、怎么部署日志、怎么快速验证、现在卡在哪里。
>
> 更细的引擎说明见 [`hybrid_agent/README.md`](hybrid_agent/README.md)；打包/安装细节见 [`packaging/README.md`](packaging/README.md)；日志服务接口见 [`log_server/README.md`](log_server/README.md)；样例跑批见 [`samples/README.md`](samples/README.md)。

---

## 1. 这是什么

`gui-agent` 是一个 Windows 上的**常驻 GUI/浏览器智能体**：

- 用自然语言接收任务；
- 通过本机 Chrome/Edge（CDP + Playwright）执行点击、输入、滚动、下载、CLI、文件操作；
- 由云端模型完成规划、决策、视觉定位、逐步核查；
- 通过 **MCP（Streamable HTTP / stdio）** 暴露给其他 Agent 使用；
- 每个任务的步骤、动作、截图、模型输入输出会增量上传到中央日志服务，供排查和优化。

当前版本：`1.1.1`。
当前分支：`dev_exe`。
当前代码提交：以 `git log -1` 为准。

### 分发体系（2026-12-08 定稿）

**对外分发的唯一通道是发布网关**（代码仓只是源头，用户不接触）：

```text
发版（开发机，30 秒）：
  uv build → curl 上传 148:8003（X-Log-Token 认证）
  → 用户侧自动生效（索引无版本号，uv 解析最新）

外部用户接入（黄区/绿区同一个 URL）：
  uvx --system-certs --index https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/ gui-agent
  → 免鉴权（uvx 无头直拉）·无版本号（自动升级）·无需 git/CodeHub 凭证
  → MCP 配置见 7.1.1，用户唯一要填的值是 BAGENT_DECISION_APIKEY（决策 token）

历史形态（按出现顺序）：
  ① exe zip（PyInstaller，85MB）        —— 保留兜底，见第 5 节，不再对外
  ② git+CodeHub（凭证嵌 URL）            —— 已验证可用，作为网关不可达时的备份
  ③ 发布网关（knowledge-a-net，现行）     —— 推荐，分发与升级零成本
```

### 核心能力（2026-12 全量验证）

- **16 条浏览器用例 16/16 纯 Agent 通过**（3ms/wiki/DTS/稼先/DBox/iBUY/GDEMate/CloudTest，
  覆盖附件下载、多格式导出、iframe 嵌套、遮挡层、异步导出、批量下载）；
- **跨 iframe 操作**：`inspect_frames` 列出所有 frame 的可点击元素（含 tooltip/selector），
  `click_frame` 在任意 frame 内 trusted click + DOM 兜底 + 点击后状态校验；
- **文件验收契约**：任务声明 `expected_files` 后，文件存在性是权威判定；
  全部落盘立即自动结束（不拖预算），结局/状态/书面结果三处一致；
- **权威书面结果**：每个任务返回“任务完成。验收文件已存入：xxx（N 字节），保存目录：...”，
  MCP 返回与看板展示一致，不依赖模型散文；
- **并发执行**（2026-12-03 实测通过）：MCP 服务 `GUI_AGENT_WORKERS=N` 启用 worker 池，
  每任务一个隔离子进程（独立 home/浏览器端口/profile），多 Chrome 实例并行互不干扰；
  Python 直跑 `run_cases.py --jobs N` 同构并行；
- **效率报告**：`samples/make_report.py` 一键生成 Excel（步数/耗时/输入输出 tokens/基线对比）。

### 当前运行形态（本机）

```text
MCP 客户端（其他 Agent）
        │  HTTP 127.0.0.1:8791/mcp
        ▼
gui-agent.exe --serve（常驻；GUI_AGENT_WORKERS=1 串行 / >1 并发 worker 池）
        ├─ hybrid_agent 引擎
        │    ├─ 规划 → 决策（/v1/messages）→ 定位（UI-Venus-2-9B）→ 执行 → Jev 核查
        │    └─ inspect_frames / click_frame / run_browser_js / cli …
        ├─ Chrome persistent profile（1920×1200 全屏，--start-maximized）
        │    %LOCALAPPDATA%\GuiAgent\chrome-profile
        │    （并发时每 worker 独立 home/profile/端口，见 3.7）
        └─ 云模型：决策 / 定位 / Jev 核查
                 │
                 ▼
        日志网关 apigw-dgg-b0.huawei.com/api/GUIAgent（ingest/images）
                 └─ 看板 http://10.170.31.148:8003/dashboard
```

---

## 2. 快速接手（TL;DR）

### 2.1 看服务是否活着

```powershell
Invoke-WebRequest http://127.0.0.1:8791/health -UseBasicParsing
```

正常返回 `ok: true`，并带 `version / config / queue`。

或：

```powershell
& "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe" --status --port 8791
```

### 2.2 起服务

```powershell
# 前台调试（能看到日志）
& "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe" --serve --port 8791 --log-level INFO

# 后台/开机自启（隐藏窗口）
wscript.exe //B //Nologo "$env:LOCALAPPDATA\GuiAgent\gui-agent-launch.vbs"
```

### 2.3 停服务

```powershell
Get-Process gui-agent | Stop-Process -Force
```

### 2.4 MCP 配置

**外部用户（推荐）**：uvx + 发布网关，见 7.1——用户只需填决策 token。

**本机常驻（HTTP）**：

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "http",
      "url": "http://127.0.0.1:8791/mcp",
      "timeout": 300000
    }
  }
}
```

客户端进程必须加：

```text
NO_PROXY=127.0.0.1,localhost
```

否则公司代理会把本地 MCP 请求劫持成 504。

### 2.5 跑一条任务

MCP 工具调用（Python 示例，与 `samples/mcp_answer_probe.py` 一致，已实测）：

```python
import asyncio, os
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client("http://127.0.0.1:8791/mcp") as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("run_task", {
                "instruction": "打开 https://example.com，读出页面标题",
                "wait_seconds": 240,
                "output_dir": r"D:\work\out",
                "expected_files": [r"D:\work\out\result.txt"],
            })
            print(result.structured_content["result"])

asyncio.run(main())
```

或者直接命令行：

```powershell
& "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe" --task "打开 https://example.com，读出页面标题"
```

### 2.6 看日志

- 中央看板：<http://10.170.31.148:8003/dashboard>（任务列表/轨迹/最终结果卡片；
  旧 `/` 已 302 重定向到 /dashboard）
- 本机完整轨迹：`%LOCALAPPDATA%\GuiAgent\runs\<run_id>\events.jsonl`
- 本机运行日志：`%LOCALAPPDATA%\GuiAgent\logs\gui-agent.log`

---

## 3. 系统设计

### 3.1 分层

| 层 | 代码 | 职责 |
|---|---|---|
| MCP 服务 | `hybrid_agent/mcp_service/server.py` | 工具定义、参数校验、HTTP/stdio 绑定 |
| 任务队列 | `hybrid_agent/mcp_service/tasks.py` | N worker 队列、状态机、取消、最近任务、产物契约推断 |
| 并发池 | `hybrid_agent/mcp_service/pool.py` | `GUI_AGENT_WORKERS>1` 时每任务一个隔离子进程（见 3.7） |
| 任务执行器 | `hybrid_agent/mcp_service/runner.py` | 拉起浏览器、构建模型、执行 Agent、等待下载、文件验收、日志上传 |
| 智能体引擎 | `hybrid_agent/pipeline.py`、`agent.py` | 规划 → 决策 → 执行 → 逐步核查 → 完成判定 |
| 浏览器/环境 | `hybrid_agent/browser_session.py`、`adapters/windows_env.py` | CDP、Playwright、截图、DOM/AX、下载、CLI |
| 模型适配 | `hybrid_agent/model/`、`adapters/uivenus2_grounding.py` | 决策（MaaS full endpoint）、定位、Jev |
| 日志客户端 | `hybrid_agent/remote_logs.py` | 事件批量、截图上传、机器身份 |
| 日志服务 | `log_server/agent_log_server.py`、`viewer.html` | 接收、SQLite、查看页 |

### 3.2 任务生命周期

```text
queued
  → running
      → succeeded
      → failed
      → cancelled
```

- **默认单 worker 串行**（`GUI_AGENT_WORKERS=1`）；设置 `GUI_AGENT_WORKERS=N>1` 启用并发：
  N 个 worker 线程共享同一队列，每个任务在**隔离子进程**中执行（见 3.7 并发执行）。
- **队列深度上限 32**：排队任务过多时 `run_task` 直接报错（fail-fast），
  而不是排几个小时让调用方全部超时。
- **验收文件冲突防护**：新任务的 `expected_files` 与排队/运行中任务重叠会被拒绝
  （并发写同一批文件会互相污染基线与验收）；相同 `output_dir` 放行但返回显式 `warnings`。
- 取消：串行模式协作式（下一个决策步前检查）；并发模式直接结束 worker 进程树
  （含其 Chrome）。已发出的动作不回滚。
- 任务状态与结果通过 `get_task` / `wait_task` / `list_tasks` 查询。

### 3.3 执行流水线

```text
任务指令
  → 规划（planner）：拆步骤
  → 决策（decision）：每一步输出一个动作 JSON
  → 定位（grounding）：需要视觉坐标时调用 UI-Venus
  → 执行（execution）：浏览器 DOM / 视觉坐标 / CLI
  → 逐步核查（verifier/Jev）：判断这一步是否完成
  → 完成判定：语义核查 + 文件系统契约
```

关键设计：

- 决策模型走 MaaS 完整端点 `/v1/messages`，请求是 OpenAI 形状，响应按 Anthropic 形状归一化；**不发送 `response_format`**（MaaS Anthropic 协议不接受）。
- grounding / Jev 使用云网关头（`BAGENT_CLOUD_AUTHORIZATION` + 可选 `X-HW-APPKEY`/`X-HW-ID`）。
- 截图来自 CDP；Chrome 加了抗遮挡/后台节流参数，避免窗口被遮挡时截出纯白图。
- 下载统一落到任务 `output_dir`；固定目录时**不再追加日期子目录**。
- 任务结束最多等 20 秒让仍在传输的下载落盘，再做验收。

### 3.4 完成判定与产物验收

这是最容易误解的部分。

**成功需要证据**：

1. 语义核查通过；或
2. 文件系统契约通过。

文件契约来自两个地方：

- 调用方显式传 `output_dir` / `expected_files`；
- 或服务端从指令里自动推断（`hybrid_agent/artifact_contract.py`）：
  - “保存到 / 拷贝到 `D:\...\output` 目录”
  - “重命名为 / 命名为 `xxx.xlsx`”

验收规则：

- 文件必须存在；
- 且必须是**本次任务新建或修改过**的（任务开始前记录 `mtime + size`）；
- 旧文件没变化 → `artifact_stale`，不会把历史产物算成本次成果；
- 缺文件 → `artifact_missing`；
- 通过 → `files_verified`。

两条加强（2026-12）：

- **自动结束**：任务开始时快照“初始缺失”的验收文件；每步执行后检查，
  全部补齐 → 立即 `files_verified` 结束，不再拖满步数预算（旧文件不会误触发）。
- **权威书面结果**：文件验收通过时，结果文案由框架生成——
  `任务完成。验收文件已存入：xxx（N 字节），保存目录：...，共 N 个文件，全部核实存在。`
  模型 answer 为空或与文件事实矛盾（“未成功/不存在”等）时以框架结果为准；
  正常时框架结果在前、模型补充在后。MCP 返回与看板展示一致。

常见终止原因：

| termination_reason | 含义 |
|---|---|
| `files_verified` | 文件契约通过 |
| `artifact_missing` | 声明的文件缺失 |
| `artifact_stale` | 文件存在但任务前后没变化 |
| `completion_inconclusive` | 没有确定性契约，语义核查也不确定 |
| `stalled` | 连续无进展 |
| `cancelled` | 用户取消 |
| `permission_required` / 登录页 | 权限或零信任阻塞（当前未单独实现状态，按 failed 记录） |
| `task_error` | 启动/运行异常 |

> 文件生成了但显示 failed，先看是不是 `completion_inconclusive`：调用方没给 `expected_files`，或指令里没有可推断的目录/文件名。

### 3.5 浏览器模式

- `persistent`（默认）：固定 profile `%LOCALAPPDATA%\GuiAgent\chrome-profile`，登录态跨任务复用；Chrome 在服务生命周期内常驻。
- `isolated`：每个任务临时 profile，结束关闭；不适合需要登录态的内网站点。

本机 CDP 端口默认 `9333`。多个进程同时用同一个 persistent profile 会冲突，报“固定浏览器端口/配置被占用”。

### 3.7 并发执行（worker 池，2026-12-03 实测）

`GUI_AGENT_WORKERS=N`（settings.json 或环境变量，默认 1=串行）启用后：

```text
MCP 服务（常驻 exe）
  ├─ TaskManager：N 个 worker 线程，共享同一任务队列
  └─ WorkerPool：每个任务派发到一个隔离子进程
       ├─ GUI_AGENT_HOME=<data>/workers/w<k>     独立 settings/runs/Chrome profile
       ├─ GUI_AGENT_BROWSER_PORT=<base+k>          独立 CDP 端口（默认 base 9500）
       ├─ exe --worker --spec <task.json>          子进程入口
       └─ 复用 GuiAgentRunner：文件验收+权威结果+日志上报全保留
```

关键设计：

- **隔离边界是环境变量**：`GUI_AGENT_HOME` 决定 settings/runs/profile，
  `GUI_AGENT_BROWSER_PORT` 决定浏览器端口；子进程间零共享。
- **浏览器动作全走 CDP**（Input.dispatchMouseEvent），不占用物理鼠标/键盘，
  多个 Chrome 实例并行互不干扰（窗口重叠不影响，截图是每页独立 CDP 捕获）。
- **slot 预热**：服务启动时为每个 worker 准备 home——复制 `settings.json`、
  **强制同步** `machine.json`（共享物理机身份，看板不会出现重复机器；
  覆盖式同步可纠正旧版本残留的错误身份）、
  播种 `chrome-profile`（保留 W3 登录态；被锁文件跳过，SSO 自动登录兜底）。
- **进度/取消**：子进程 stdout 输出 JSON 行（`{"progress":...}` / `{"result":...}`），
  父进程转发给 TaskManager；取消时**结束 worker 进程树**（`taskkill /T /F`，
  连同其 Chrome；只杀主进程会留下孤儿浏览器）。服务退出时 `pool.shutdown()`
  结束仍在运行的 worker 并回收各 slot 的常驻 Chrome（启动 worker 早已退出，
  只有池能按端口/配置归属代为关闭）。
- **实测**：2 任务 0.1 秒内同时启动、各自独立 Chrome 执行、2/2 通过
  （`samples/mcp_concurrent_probe.py` 可复测）。

Python 直跑同构：`run_cases.py --jobs N`，每 slot 独立 home/端口
（`<测试home>/job<k>`、`9340+k`），ThreadPoolExecutor 并行。

并发数建议：单机 2–3 为宜；更高会抢 CPU，异步导出类任务（wiki/CloudTest）变慢，
失败可重跑。改 `GUI_AGENT_WORKERS` 后重启服务生效。

### 3.6 run_mode：本地测试 vs 用户任务

- MCP `--serve` 默认 `production`；
- `--task` 默认 `local`；
- 样例脚本显式 `--run-mode local`。

日志中心任务卡片会显示：

- `本地测试`（紫色）
- `用户任务`（蓝色）
- `exe 1.0.0`

每个任务记录产生它的 exe 版本，不是“机器最新版本”。

---

## 4. 目录结构

```text
gui_agent/
├─ hybrid_agent/                 # 引擎 + MCP 服务
│  ├─ exe_main.py                # exe 入口（serve/stdio/task/status/install/--worker）
│  ├─ mcp_service/
│  │  ├─ server.py               # MCP 工具
│  │  ├─ tasks.py                # 任务队列/状态/契约推断（N worker 线程）
│  │  ├─ runner.py               # 任务执行、浏览器、验收、权威结果、日志
│  │  ├─ pool.py                 # 并发 WorkerPool（子进程隔离，见 3.7）
│  │  └─ worker_main.py          # worker 子进程入口（--worker --spec）
│  ├─ pipeline.py                # 主流程
│  ├─ decision_context.py        # 决策提示与动作范围
│  ├─ browser_session.py         # 浏览器会话（inspect_frames/click_frame 等）
│  ├─ adapters/windows_env.py    # Windows 环境
│  ├─ cli_executor.py            # CLI 动作（含 Windows cmd 兼容）
│  ├─ remote_logs.py             # 日志上传
│  ├─ artifact_contract.py       # 从指令推断产物契约
│  └─ README.md                  # 引擎细节（很长）
├─ log_server/
│  ├─ agent_log_server.py        # 中央日志服务
│  ├─ dashboard.html             # 看板（唯一前端，/ 重定向到 /dashboard）
│  └─ README.md
├─ packaging/
│  ├─ gui_agent.spec             # PyInstaller
│  ├─ build.ps1 / install.ps1    # 构建/安装
│  ├─ settings.example.json      # 配置模板
│  └─ README.md
├─ samples/
│  ├─ run_cases.py               # 样例跑批（--jobs N 并行）
│  ├─ mcp_run_cases.py           # MCP 全量回归（模拟用户）
│  ├─ mcp_concurrent_probe.py    # 并发验证探针
│  ├─ make_report.py             # 效率 Excel 报告生成器
│  ├─ cases.json                 # 用例定义
│  └─ README.md
├─ tests/                        # pytest
└─ dist/gui-agent-1.0.0-win64.zip
```

---

## 5. 构建与发布

**现行发布流程（网关形态，2026-12-08 起对外唯一通道）**：

### 5.1 发版（开发机，约 30 秒）

```powershell
# ① 测试全绿（98 项）
python -m pytest tests -q
# ② 构建 wheel（产物 ~600KB，在 dist/）
uv build
# ③ 上传到发布服务（148:8003，token 认证）
$token = "bb04152fb8a42e9aec97a5d099740b986384425f4599379e"
$whl = (Get-ChildItem dist\*.whl | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
Invoke-RestMethod -Method Post -Uri "http://10.170.31.148:8003/api/v1/release/upload?filename=$(Split-Path $whl -Leaf)" -Headers @{"X-Log-Token"=$token} -InFile $whl
# ④ 验收（应输出最新版本号）
uvx --system-certs --index "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/" gui-agent --version
```

发版即生效：用户的 `--index` 无版本号，uv 每次解析最新，**无需通知用户升级**。
上传前把 `hybrid_agent/VERSION` 和 `pyproject.toml` 的 version 更新一致。

### 5.2 发布服务（148:8003，已在线）

日志服务（`log_server/agent_log_server.py`，v2.1.0）内置的 release 端点：

| 端点 | 方法 | 认证 | 用途 |
|---|---|---|---|
| `/api/v1/release/upload?filename=x.whl` | POST | X-Log-Token | 发版上传（≤200MB，wheel/zip） |
| `/api/v1/release/index/`（含 `indexall` 网关别名） | GET | 无 | PEP 503 索引，uv 解析最新版 |
| `/api/v1/release/download/<file>` | GET/HEAD | 无 | 下载制品（HEAD 是 uv 前置探测，必须支持） |
| `/api/v1/release/list` / `latest` | GET | 无 | 制品清单（调试用） |

网关路由（`knowledge-a-net.his.huawei.com/GUIAgent/*` → 148:8003）：三条
`${value}` 单段通配（`indexall/${pkg}`、`indexall/${pkg}/`、`download/${file}`），
免鉴权。**索引页里下载链接写死网关完整域名**（`RELEASE_DOWNLOAD_BASE`），
否则相对路径拼错域名 404。

部署/验证脚本：`log_server/deploy_release.py`（部署+健康+传包）、
`log_server/verify_release_multi*.py`（8 轮验证：新机器模拟/并发/鉴权/sha256）。

### 5.3 备份形态（网关不可达时）

**git+CodeHub**（已端到端验证）：`uvx --from git+https://工号:密码@codehub-y.huawei.com/r30040076/GTSLLM_gui_agent.git@v1.1.1`（绿区仓 `codehub-g.huawei.com/g00943168/...`）。凭证嵌 URL，CodeHub 需认证。

**exe zip**（内部兜底，不再对外）：完整流程保留如下。

### 5.4 exe 构建流程（兜底，仅无法装 uv 的机器）

```text
① 环境准备 → ② 依赖安装 → ③ 单元测试 → ④ PyInstaller 打包
→ ⑤ 产物自检 → ⑥ 安装到 %LOCALAPPDATA%\GuiAgent\app
→ ⑦ 开机自启 + 启动 → ⑧ 服务健康验证 → ⑨ MCP 冒烟
→ ⑩ 打 zip 分发包 → ⑪ git 提交推送
```

### 5.5 ① 环境准备

- Windows 10/11 x64，Python 3.11（`python --version` 确认）；
- 本机 Chrome（CDP 自动拉起，路径自动探测 `C:\Program Files\Google\Chrome\Application\chrome.exe`）；
- 能访问云端模型端点（决策 `/v1/messages`、定位 `UI-Venus-2-9B`、核查 `d3-flash`）。

### 5.6 ② 依赖安装

```powershell
python -m pip install -r hybrid_agent\requirements-windows.txt
python -m pip install "pyinstaller>=6.10"
```

关键依赖：`playwright`（浏览器驱动）、`mcp`（MCP 服务）、`uvicorn`（HTTP 常驻）、
`httpx`、`pyautogui`（桌面输入）、`openpyxl`（效率报告）。

### 5.7 ③ 单元测试（打包前必须全绿）

```powershell
python -m pytest tests -q
```

当前 98 个测试，全部通过才继续。改了 `hybrid_agent/**` 后必须重跑。

### 5.8 ④ PyInstaller 打包

```powershell
python -m PyInstaller --noconfirm --clean packaging\gui_agent.spec
```

`gui_agent.spec` 关键点（改打包内容只改这个文件）：

- **入口**：`packaging/entrypoint.py` → `gui-agent.exe`（支持 `--serve/--status/--task/--stdio`）；
- **onedir 模式**：产物是 `dist\gui-agent\gui-agent.exe + _internal\`（约 2200 个文件），
  不做单文件（Playwright driver 是目录树，单文件会解压到临时目录、启动慢且易被杀软误报）；
- **数据文件**：`hybrid_agent/VERSION`、`config/action.yaml`（动作注册表）、
  `config/skills.yaml`、`config/model_presets.yaml`、`completion_example.json`；
- **Playwright 全量收集**：`collect_all("playwright")` 把 driver（node.exe + 浏览器驱动 JS）
  打进 `_internal`，离线可用；
- **hiddenimports**：uvicorn 各协议实现、websockets/wsproto/h11、mcp 全模块（除 CLI）、
  pyautogui 家族——这些都是运行时动态 import，PyInstaller 静态分析看不到；
- **excludes**：显式排除 matplotlib/pandas/numpy/torch 等大件，控制体积。

### 5.9 ⑤ 产物自检

```powershell
dist\gui-agent\gui-agent.exe --version
```

能打印版本即入口/依赖收集完整。

### 5.10 ⑥ 安装

```powershell
powershell -ExecutionPolicy Bypass -File packaging\install.ps1 -Port 8791 -Start
```

安装脚本做五件事：停旧进程 → 复制到 `%LOCALAPPDATA%\GuiAgent\app` →
首次生成 `settings.json`（模型端点/网关 token/端口）→ 写 HKCU 开机自启
（`gui-agent-launch.vbs`）→ 启动并自检。

手动等价（自检卡住时）：

```powershell
Get-Process gui-agent -ErrorAction SilentlyContinue | Stop-Process -Force
xcopy dist\gui-agent "$env:LOCALAPPDATA\GuiAgent\app" /E /I /Y
```

**验证安装的就是刚构建的**（hash 必须一致）：

```powershell
Get-FileHash dist\gui-agent\gui-agent.exe, "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe"
```

### 5.11 ⑦ 启动

```powershell
# 后台/开机自启（隐藏窗口）
wscript.exe //B //Nologo "$env:LOCALAPPDATA\GuiAgent\gui-agent-launch.vbs"

# 前台调试（能看日志）
& "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe" --serve --port 8791 --log-level INFO
```

### 5.12 ⑧ 服务健康验证

```powershell
Invoke-WebRequest http://127.0.0.1:8791/health -UseBasicParsing
```

确认 `ok=true`、`version=1.0.0`、`queue.queue_depth=0`、`config.ready=true`、
`config.max_steps`（当前默认 40；调整用 settings 的 `GUI_AGENT_MAX_STEPS`，
MCP 调用方不再传步数预算）。

### 5.13 ⑨ MCP 冒烟（一条真实任务）

```powershell
$env:NO_PROXY='127.0.0.1,localhost'
python samples\mcp_answer_probe.py
```

预期返回：`STATUS: succeeded` + `ANSWER: 任务完成。验收文件已存入：...`。
同时看板（`http://10.170.31.148:8003/dashboard`）应出现该任务且 `issues` 为空。

### 5.14 ⑩ 打 zip 分发包

```powershell
Compress-Archive -Path .\dist\gui-agent -DestinationPath .\dist\gui-agent-1.0.0-win64.zip
```

### 5.15 ⑪ 提交推送

```powershell
git add -A
git commit -m "release: <说明>"
git push origin dev_exe
```

### 5.16 数据目录（安装后都在这里）

```text
%LOCALAPPDATA%\GuiAgent\
    app\                    程序（gui-agent.exe + _internal）
    settings.json           配置（模型端点、网关 token、端口、max_steps）
    machine.json            机器身份（日志上报用）
    chrome-profile\         Chrome 固定配置（登录态保留，勿删）
    runs\<run_id>\          每任务事件流 events.jsonl + 截图 assets\
    gui-agent-launch.vbs    开机自启脚本
```

### 5.17 卸载

```powershell
powershell -ExecutionPolicy Bypass -File packaging\uninstall.ps1 -KeepData
```

`settings.json`、`chrome-profile`、`runs`、`logs` 都在 `%LOCALAPPDATA%\GuiAgent\`，不会随程序删除。

---

## 6. 配置

### 6.1 配置文件

```text
%LOCALAPPDATA%\GuiAgent\settings.json
```

进程环境变量优先级高于文件。HTTP 常驻模式下，**客户端的 `env` 不会传给已运行的服务**，模型参数必须写在这里（或服务启动环境）。

### 6.2 模型参数（BAGENT_*）

| 键 | 说明 |
|---|---|
| `BAGENT_DECISION_URL` | 决策模型完整端点（MaaS `/v1/messages`） |
| `BAGENT_DECISION_MODEL` | 决策模型名，MaaS 用 `common` |
| `BAGENT_DECISION_APIKEY` | Bearer 模式 key |
| `BAGENT_DECISION_HW_APPKEY` / `_HW_ID` | 老网关模式；两个都填才生效 |
| `BAGENT_GROUNDING_URL` | 定位模型端点 |
| `BAGENT_GROUNDING_MODEL` | 默认 `UI-Venus-2-9B` |
| `BAGENT_VERIFICATION_URL` | Jev 核查端点 |
| `BAGENT_VERIFICATION_MODEL` | 默认 `d3-flash` |
| `BAGENT_CLOUD_AUTHORIZATION` | 云网关 Authorization（含 `bearer `） |
| `BAGENT_CLOUD_HW_APPKEY` / `_HW_ID` | 云网关 HW 头，成对使用 |
| `BAGENT_CA_BUNDLE` / `GUI_AGENT_CA_BUNDLE` | 内网 CA PEM；不填用 Windows 证书库 |

鉴权选择：

- 决策：`BAGENT_DECISION_APIKEY` 非空且两个 HW 字段都为空 → Bearer；否则必须给 `X-HW-APPKEY` + `X-HW-ID`。
- grounding / Jev：必须给 `BAGENT_CLOUD_AUTHORIZATION`；HW 头可选但要成对。

### 6.3 运行参数（GUI_AGENT_*）

| 变量 | 默认 | 说明 |
|---|---|---|
| `GUI_AGENT_MCP_HOST` / `_PORT` | `127.0.0.1` / `8791` | MCP 监听 |
| `GUI_AGENT_HOME` | `%LOCALAPPDATA%\GuiAgent` | 数据目录（可用于隔离测试） |
| `GUI_AGENT_MAX_STEPS` | `40` | 单任务默认步数 |
| `GUI_AGENT_TASK_TIMEOUT_S` | `1800` | 单任务墙钟 |
| `GUI_AGENT_BROWSER_MODE` | `persistent` | `persistent` / `isolated` |
| `GUI_AGENT_BROWSER_LIFECYCLE` | `service` | `service`：浏览器随服务常驻（登录态保温，任务结束进程仍在——设计行为）；`task`：浏览器随任务关闭（进程干净，每任务冷启动 +2~5s、可能触发 SSO 自动重登） |
| `GUI_AGENT_BROWSER_PORT` | `9333` | CDP 端口 |
| `GUI_AGENT_WORKERS` | `1` | 并发 worker 数；>1 启用任务级隔离子进程（见 3.7） |
| `GUI_AGENT_WORKER_BASE_PORT` | `9500` | 并发 worker 的浏览器端口基数（w1=9500, w2=9501…） |
| `GUI_AGENT_CHROME_PATH` | 自动探测 | Chrome/Edge |
| `GUI_AGENT_LOG_URL` | `https://apigw-dgg-b0.huawei.com/api/GUIAgent` | 日志网关（ingest/images） |
| `GUI_AGENT_LOG_DISABLED` | `0` | 1 关闭上传 |
| `GUI_AGENT_LOG_TOKEN` | 内置 | 网关 `X-Log-Token` |
| `GUI_AGENT_LOG_HW_APPKEY` / `_HW_ID` | 内置 | 网关 `X-HW-APPKEY` / `X-HW-ID` |
| `GUI_AGENT_LOG_REQUESTER` | 内置 | 申请人工单信息（仅记录，不发送） |
| `GUI_AGENT_ALLOW_REMOTE` | 未设置 | 设 `1` 才允许非回环监听（无鉴权，慎用） |

### 6.4 安全

- 模型密钥（`BAGENT_*`）不要提交到仓库；仓库只放占位符。
- 日志网关凭证（`GUI_AGENT_LOG_*`）按业务需求已内置为代码默认值，可用 settings 覆盖。
- MCP 默认只监听 `127.0.0.1`。
- 日志服务 8003 当前内网开放；需要时加 `--token` 和客户端 `GUI_AGENT_LOG_TOKEN`。
- Agent 任务不应要求输入/回显密码；需要登录时依赖已保存 profile。

---

## 7. MCP 使用

### 7.1 uvx + 发布网关（外部用户推荐，零安装）

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--system-certs",
        "--index", "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/",
        "gui-agent", "--stdio"
      ],
      "env": {
        "no_proxy": "127.0.0.1,localhost,.huawei.com",
        "NO_PROXY": "127.0.0.1,localhost,.huawei.com",
        "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
        "BAGENT_DECISION_MODEL": "common",
        "BAGENT_DECISION_APIKEY": "用户的决策模型token"
      }
    }
  }
}
```

要点：

- 前置仅需 `pip install uv`；
- `--system-certs` 必须保留：发布域名是公司自签证书，需要系统证书库；
- `--index` 无版本号：发新版后用户**自动升级**（uv 按内容解析最新）；
  需要锁版本改用 `--from https://.../release/download/gui_agent-1.1.1-py3-none-any.whl`；
- 用户唯一要填的值是 `BAGENT_DECISION_APIKEY`（端点/云网关凭证/日志上报已内置默认）；
- 黄区/绿区用**同一个 URL**；
- 完整接入指南与 FAQ 见 [`uvx-guide.md`](uvx-guide.md)，配置模板见
  [`packaging/mcp-config.example.json`](packaging/mcp-config.example.json)。

### 7.2 HTTP（本机常驻服务）

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "http",
      "url": "http://127.0.0.1:8791/mcp",
      "timeout": 300000
    }
  }
}
```

客户端变体：

- `type: "streamable-http"` 也可以；
- DSH/Cordis 用 `transport: streamable-http` + `serverUrl`；
- 必须设置 `NO_PROXY=127.0.0.1,localhost`。

常驻服务启动（本机已迁移到 uv tool 安装，exe 保留兜底）：

```powershell
uvx --system-certs --index "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/" gui-agent --serve --port 8791
```

### 7.3 stdio（exe 直起，兜底）

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "stdio",
      "command": "C:/Users/<user>/AppData/Local/GuiAgent/app/gui-agent.exe",
      "args": ["--stdio"],
      "env": {
        "BAGENT_DECISION_URL": "...",
        "BAGENT_DECISION_MODEL": "common",
        "BAGENT_DECISION_APIKEY": "...",
        "NO_PROXY": "127.0.0.1,localhost"
      },
      "timeout": 300000
    }
  }
}
```

注意：

- 端点与云网关凭证已内置默认，env 里最少只需 `BAGENT_DECISION_APIKEY` + `NO_PROXY`；
- `env` 只对 stdio 子进程有效；HTTP 配置里的 `env` 会被忽略。
- stdio 每个客户端一个进程，多个客户端并发会争 Chrome 端口/profile；生产共享建议 HTTP。
- `NODE_OPTIONS` 对 Python exe 无效。

### 7.4 工具

对外只暴露 6 个核心工具（browser-agent/v1 兼容别名默认关闭，
`GUI_AGENT_LEGACY_TOOLS=1` 开启——别名会让工具列表翻倍、诱导 LLM 选错工具）：

| 工具 | 参数 | 说明 |
|---|---|---|
| `run_task` | `instruction, wait_seconds=0, expected_files=None, output_dir=""` | 提交任务；`wait_seconds>0` 最多等 240s。步数预算不暴露（服务端默认+墙钟+自动结束足够，调用方乱猜步数会浪费整次任务） |
| `wait_task` | `task_id, timeout_seconds=240` | 等终态 |
| `get_task` | `task_id` | 查状态/进度 |
| `list_tasks` | `limit=10` | 最近任务 + 队列 |
| `cancel_task` | `task_id=""` | 空 id 取消当前任务；多任务并发运行时返回 `ambiguous_multiple_running` 要求带 id |
| `agent_status` | — | 就绪、模型端点、浏览器、队列 |

兼容别名（需 `GUI_AGENT_LEGACY_TOOLS=1`）：`start_browser_flow` / `wait_browser_flow` /
`continue_browser_flow` / `browser_status` / `browser_cancel` / `browser_bridge_status`。

### 7.4 推荐调用方式

```text
run_task(instruction, output_dir, expected_files)
  → task_id
wait_task(task_id, timeout_seconds=240)
  → 状态
```

不要：

- 用 `continue_browser_flow` 去“接”一个已经结束的任务；
- 传 `output_dir` 却不给 `expected_files`（能推断，但不稳）；
- 用 HTTP 配置里的 `env` 传模型参数；
- 在任务里写“完成后关闭浏览器”（runner 会移除，但不需要）。

### 7.5 结果语义

```json
{
  "task_id": "...",
  "status": "succeeded",
  "success": true,
  "termination_reason": "files_verified",
  "steps": 10,
  "answer": "...",
  "output_dir": "...",
  "expected_files": ["..."],
  "resolved_files": ["..."],
  "missing_files": []
}
```

- `status=succeeded` 等价 `success=true`；
- `status=failed` 时看 `termination_reason` / `error` / `verification`；
- 文件任务优先看 `resolved_files`，不要只看 `answer`；
- `answer` 是权威书面结果（文件验收通过时由框架生成，格式固定：
  “任务完成。验收文件已存入：xxx（N 字节），保存目录：...”），可直接展示给用户。

---

## 8. 快速验证

### 8.1 直接用源码跑（最快，不打包）

```powershell
# 简单用例（附件/导出类）
python samples\run_cases.py browser-008 --runner python --max-steps 25 --wait 600
# 长流程用例（015 GDEMate / 016 CloudTest）
python samples\run_cases.py browser-015 --runner python --max-steps 70 --wait 1300
```

- `--runner python`：`python -m hybrid_agent.exe_main`，改代码立即生效；
- `--runner exe`：用 `dist\gui-agent\gui-agent.exe`，验证打包产物；
- `--wait`：单条任务硬超时，到点结束并记录结果；
- 预算参考：简单用例 25 步/600s，015/016 用 70 步/1300s。

### 8.2 跑批（支持并行）

```powershell
# 全量串行（推荐预算）
python samples\run_cases.py --all --runner python --max-steps 70 --wait 1300

# 全量并行 3 路（每任务独立 home/浏览器端口，与 MCP worker 池同构）
python samples\run_cases.py --all --runner python --max-steps 70 --wait 1300 --jobs 3
```

`--jobs N`：N>1 时每 slot 独立 `GUI_AGENT_HOME`（`<测试home>/job<k>`）和
`GUI_AGENT_BROWSER_PORT`（`9340+k`），并行执行互不干扰；
子进程内部强制单 worker（`GUI_AGENT_WORKERS=1`），不会嵌套池。

结果：

- `samples\summary.json` 增量写入；
- 每条用例的 stdout 有完整 `task_id`；
- 中央日志看板可按 `run_mode=local` 过滤。

### 8.3 与常驻 MCP 服务隔离测试

常驻服务用 `9333` 和 `%LOCALAPPDATA%\GuiAgent\chrome-profile` 时，测试进程不能再用同一个 profile。

推荐做法（已实测）：

```powershell
# 1) 停服务，复制一份测试 home（settings + machine + chrome-profile）
Get-Process gui-agent | Stop-Process -Force
$src="$env:LOCALAPPDATA\GuiAgent"; $dst="D:\gui_agent_test_home"
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item "$src\settings.json" "$dst\settings.json" -Force
Copy-Item "$src\machine.json" "$dst\machine.json" -Force
xcopy "$src\chrome-profile" "$dst\chrome-profile" /E /I /Y /Q

# 2) 重启生产服务
wscript.exe //B //Nologo "$env:LOCALAPPDATA\GuiAgent\gui-agent-launch.vbs"

# 3) 测试用独立 home/端口
$env:GUI_AGENT_HOME="D:\gui_agent_test_home"
$env:GUI_AGENT_BROWSER_PORT="9340"
python samples\run_cases.py --all --runner python --max-steps 70 --wait 1300
```

这样生产 MCP 用 9333，测试用 9340，互不抢 profile。

### 8.4 全量回归（16 条，2026-12-03 实测 16/16）

```powershell
# Python 直跑（测试 home + 9340 端口，与生产隔离）
$env:GUI_AGENT_HOME="D:\gui_agent_test_home"; $env:GUI_AGENT_BROWSER_PORT="9340"
python samples\run_cases.py --all --runner python --max-steps 70 --wait 1300

# 模拟用户：全部走常驻 MCP（生产 exe，127.0.0.1:8791）
$env:NO_PROXY='127.0.0.1,localhost'
python samples\mcp_run_cases.py

# 生成效率 Excel（步数/耗时/输入输出 tokens/基线对比）
python samples\make_report.py
```

当前结果（纯 Agent，无确定性脚本）：

| 用例 | 场景 | 结果 | 步数 |
|---|---|---|---|
| 001–005 | 3ms 附件 / wiki 导出 md/word/pdf | ✅ | 2–7 |
| 006–007 | DTS 问题单导出 / 高级导出 | ✅ | 9–14 |
| 008 | 稼先 4 附件批量下载 | ✅ | 4–5 |
| 009–010 | DBox 单/多文档（含解压） | ✅ | 5–15 |
| 011–014 | iBUY PO 查询 / 验收报告 | ✅ | 10–16 |
| 015 | GDEMate 测试策略导出（iframe+遮挡层） | ✅ | 15–18 |
| 016 | CloudTest 测试用例导出 | ✅ | 29 |

效率报告：`samples/browser用户用例效率报告.xlsx`（每条步数/耗时/输入输出 tokens/
模型调用次数/基线对比，汇总行含平均步数、平均耗时、总 tokens）。

### 8.5 加一条新用例

1. 在仓库根目录 `cases.json` 增加：用例编号、名称、`prompt.txt`、`expected_files`；
2. 运行：
   ```powershell
   python samples\run_cases.py browser-0xx --runner python --max-steps 70 --wait 1300
   ```
3. 看 `samples\browser-0xx\summary.json` 和中央日志。

### 8.6 测试套件

```powershell
python -m pytest tests -q
```

当前 81 项通过。覆盖：全端点请求、日志服务、上传器（含网关路径）、CLI shell、
产物验收、导出浮层、MCP 任务、契约推断、frame 点击、并发防护、机器身份、
决策效率守卫（frame 提示/视觉目标/JSON 反馈/压缩包删除顺序）等。

### 8.7 效率基线与瓶颈（2026-12-03 实测，16 条 MCP 全量）

模型调用占任务墙钟时间的 **74–90%**，是第一瓶颈。分解（以 browser-012 为例，631s）：

| 环节 | 次数 | 平均延迟 | 占比 |
|---|---|---|---|
| 决策（含格式重试） | 36 | ~10s | 57% |
| Jev 核查（每步固定 3 次） | 73 | ~2.5s | 29% |
| 规划 | 2 | ~14s | 4% |

Jev 每步 3 次调用：`mode_selection`（~0.6s）+ `action_transition`（~3.9s）+ `step_review`（~3.1s）。
grounding（UI-Venus）按需触发，单次 4–12s（端点侧延迟，重试 3 次）。

**最大的浪费是决策格式重试**（16 条共 42 次 ≈ 456s + ~190K tokens），三类已修复：

| 浪费类型 | 实测 | 修复 |
|---|---|---|
| `click_frame_required` | 015 连续 8 次：模型每次先提 inspect_frames 被拒再重试 | 决策上下文动态提示“inspect_frames 已完成，直接 click_frame”（`current_brief`）+ CORE_PROMPT 措辞收紧 |
| `missing_dom_reference` | 012/013 共 13 次：模型按指引写视觉 target（如“行左侧复选框方框”，AX 未暴露该元素），守卫却因“AX 有其他元素”反复拒绝 | 守卫只在 target 与已暴露元素名**完全一致**（懒惰缺 ref）时才要求补 ref；目标不在 AX 时按提示词指引走视觉定位 |
| `invalid_json` | 012 共 5 次：缺冒号/JS 双引号未转义，重试反馈太笼统导致原样重错 | 反馈带 JSON 解析错误行列位置 + 常见坏法提示（键值对冒号、js 字段用单引号） |
| 过早删除下载压缩包 | 002 实测：下载慢先报 no_signal、随后完成，模型没解压就删了唯一来源，之后 12 步空转 | `premature_archive_delete` 守卫：验收文件未生成时拒绝删除本次下载的压缩包，引导先解压 |

分析工具（对着中央日志的 events 流）：
`samples/analyze_efficiency.py`（用例级）、`analyze_time.py`（角色/耗时分解）、
`analyze_retries.py`（格式重试分布）、`trace_steps.py`（逐步轨迹）、
`compare_runs.py`（优化前后对比）。

---

## 9. 日志中心

### 9.1 架构

```text
gui-agent（每台机器）
  ├─ events.jsonl（本地完整轨迹）
  └─ RemoteLogUploader
        ├─ POST /api/GUIAgent/ingest            机器 + 任务 + 事件批量（网关）
        └─ POST /api/GUIAgent/images            截图原始字节（网关）
                     │  X-Log-Token / X-HW-APPKEY / X-HW-ID
                     ▼
        API 网关 https://apigw-dgg-b0.huawei.com/api/GUIAgent
                     │  转发
                     ▼
        10.170.31.148:8003（EulerOS + systemd）
        ├─ SQLite /data/gui_agent_logs/data/logs.db
        ├─ 图片   /data/gui_agent_logs/data/images/<machine>/<task>/
        └─ 看板   http://10.170.31.148:8003/dashboard
```

- 生产 exe 默认走**网关**（`GUI_AGENT_LOG_URL=https://apigw-dgg-b0.huawei.com/api/GUIAgent`），
  网关凭证已内置，也可用 `GUI_AGENT_LOG_*` 覆盖；
- 日志服务本身仍接受直连 `/api/v1/ingest`、`/api/v1/images`（服务器本机调试用）；
- 网关对超大请求返回 413，上传器已按批拆分事件。

### 9.2 上传接口（只有两个）

生产 exe 走网关：`https://apigw-dgg-b0.huawei.com/api/GUIAgent/ingest|images`，
必须带 `X-Log-Token` + `X-HW-APPKEY` + `X-HW-ID`（已内置默认值）。
日志服务本机直连用 `/api/v1/ingest|images`（下述格式，网关转发时路径前缀不同、body 相同）。

**事件批量**

```http
POST /api/v1/ingest
Content-Type: application/json
X-Log-Token: <可选>

{
  "machine": {"machine_id": "...", "name": "...", "user": "...", "os": "...", "version": "1.0.0"},
  "task": {
    "task_id": "...", "run_id": "...", "instruction": "...",
    "status": "running", "success": null, "answer": "",
    "steps": 0, "model": "common", "exe_version": "1.0.0",
    "run_mode": "production", "started_at": 0, "updated_at": 0,
    "meta": {}
  },
  "events": [{"event_id": "...", "event_type": "...", "...": "..."}]
}
```

- 按 `event_id` 幂等；
- 单次 body 上限 32 MB；
- 必须带 `Content-Length`，不要 chunked。

**截图**

```http
POST /api/v1/images
Content-Type: application/octet-stream
X-Machine-Id: <machine_id>
X-Task-Id: <task_id>
X-Image-Id: <sha.png>
X-Log-Token: <可选>

<PNG/JPG 原始字节>
```

- 单张上限 16 MB；
- 按 `(machine_id, task_id, image_id)` 幂等；
- 兼容 query 和旧路径，但 exe 只用上面这种。

### 9.3 查看/查询接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/health` | 健康 + 版本 |
| GET | `/api/v1/machines` | 机器列表 |
| GET | `/api/v1/tasks?machine_id=&status=&run_mode=&q=&brief=&limit=&offset=` | 任务列表（`brief=1` 为看板精简版） |
| GET | `/api/v1/tasks/{task_id}?step=&limit=&include_raw=0` | 详情 + 事件；默认不带 raw |
| GET | `/api/v1/tasks/{task_id}/insight` | 新看板：按步骤聚合的轨迹 + 模型调用 + 问题清单 |
| GET | `/api/v1/tasks/{task_id}/events?step=&limit=&offset=` | 紧凑事件列表（不含 raw） |
| GET | `/api/v1/tasks/{task_id}/events/{event_id}?raw=0` | 单条事件完整 io；`raw=1` 才带原始 JSON |
| GET | `/api/v1/overview?days=7` | 总览：成功率、趋势、失败原因、模型用量 |
| GET | `/api/v1/issues?days=30&limit=100` | 失败 / 取消 / “假成功”任务清单 |
| GET | `/api/v1/images/...` | 截图 |
| GET | `/dashboard` | 日志中心（唯一入口） |
| GET | `/` | 302 重定向到 `/dashboard`（旧 viewer 已下线） |

### 9.4 看板能力

新版看板 `http://10.170.31.148:8003/dashboard`：

- **总览**：成功率（按 episode 结论修正，暴露“客户端标成功但未验收”的假成功）、
  平均耗时、模型调用/Token、每日趋势、失败原因排行、模型角色用量、机器、
  需要关注（长时间无更新 + 最近失败）；
- **任务轨迹**：按步骤聚合，不再平铺几百条事件；每步直接显示“模型意图”（决策输出的
  `summary`）、动作/目标、核查结论、耗时、截图；
- **模型**：按角色/模型统计并在表格中查看每次调用的输入输出、token、延迟；
- **问题**：自动识别格式重试、步骤停滞、疑似原地打转、验证器错误，并一键定位到步骤；
- **事件**：完整事件流按需加载，单条可展开原始 JSON，全程不把 1.4 GB raw 塞给浏览器；
- **指令**：展示用户原始指令（可展开全文/复制）；MCP 执行前会移除句尾“关闭浏览器”从句，
  轨迹里没有关闭动作属预期，详见 [`log_server/README.md`](log_server/README.md)。

旧看板 `/` 保留原有能力（任务卡片、步骤表、截图、模型 IO 按钮），两套页面共用同一套读接口。

传输优化（两台看板都受益）：JSON 自动 gzip（任务 insight 175 KB → 约 20 KB）、
HTTP/1.1 长连接、ETag/304、服务端短缓存；原始 JSON 与完整 io 一律按需取。

### 9.5 部署（服务器）

```bash
mkdir -p /data/gui_agent_logs/server /data/gui_agent_logs/data
# 上传 agent_log_server.py、dashboard.html 到 server/
systemctl daemon-reload
systemctl enable --now gui-agent-logs
systemctl status gui-agent-logs
```

`/etc/systemd/system/gui-agent-logs.service`：

```ini
[Unit]
Description=GUI Agent Central Log Service
After=network.target

[Service]
Type=simple
WorkingDirectory=/data/gui_agent_logs/server
ExecStart=/usr/bin/python3 /data/gui_agent_logs/server/agent_log_server.py \
  --host 0.0.0.0 --port 8003 --data /data/gui_agent_logs/data
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

部署脚本 `log_server/deploy.py`（本机开发用，SFTP 上传 `agent_log_server.py` + `dashboard.html`，
自动备份远端旧文件、重启 `gui-agent-logs` 并做健康检查）：

```bash
python log_server/deploy.py --host 10.170.31.148 --user root --password <pw>
```

### 9.6 清空日志

```bash
systemctl stop gui-agent-logs
rm -f /data/gui_agent_logs/data/logs.db /data/gui_agent_logs/data/logs.db-wal /data/gui_agent_logs/data/logs.db-shm
rm -rf /data/gui_agent_logs/data/images
systemctl start gui-agent-logs
```

### 9.7 鉴权与安全

当前 8003 内网开放。需要收紧：

```bash
# systemd ExecStart 末尾加 --token <secret>
# 客户端 settings.json 加 "GUI_AGENT_LOG_TOKEN": "<secret>"
```

---

## 10. 稳定性与已知问题

### 10.1 已验证修复

| 问题 | 修复 |
|---|---|
| 截图为纯白 | Chrome 抗遮挡/后台节流参数；新截图亮度正常 |
| 完成后关闭浏览器导致 Alt+F4 循环 | runner 移除句尾关闭从句 |
| 下载落在日期子目录 | 固定 `output_dir` 时 flat，不加日期 |
| 第 4 个附件下载没完成就结束 | 结束后等 expected_files 最多 20s |
| 导出浮层“导出查询”被当“确定” | 识别浮层，禁止点确定，引导点导出查询/我的导出 |
| 附件图标不在 AX 被强求 DOM ref | 附件目标允许视觉定位 |
| `if not exist ... && copy` 目录已存在跳过 copy | cmd 规范化 + shell 字符串执行 |
| 大页面 AX 超预算中止 | 提高 MCP 上下文预算 |
| 文件生成但 completion_inconclusive | 从指令推断 output_dir/expected_files |
| 旧文件被当成本次成果 | 记录 baseline，未变化判 artifact_stale |
| `browser_status()` 空 id 返回 idle | 返回最近任务 |
| `continue_browser_flow()` 无 id 新建空白任务 | 恢复最近任务或返回 no_running_task |
| 日志详情大任务卡顿 | 默认不返回 raw，按需取单事件 |
| iframe 元素点不到/点偏 | `inspect_frames` + `click_frame`（trusted click + DOM 兜底 + 点击后状态校验 + 防重复） |
| 同一 iframe 按钮反复点击转圈 | found+clicked+无变化 → 拒绝重复并引导下一步 |
| 批量附件同步连点只下一个 | `setTimeout` 延时分批点击全部下载图标 |
| 文件已齐任务不结束（拖满预算） | 初始缺失全部补齐 → 立即 `files_verified` 自动结束 |
| 结果文案为空/与事实矛盾 | 文件验收生成权威书面结果，MCP 与看板一致 |
| 看板报“状态与结果不一致” | episode 结局与文件验收对齐（success/termination/verification） |
| 看板出现重复机器 | worker/job home 复制 `machine.json`，共享物理机身份 |
| 并发后看板仍出现重复机器（w1/w2/job 各自新 ID） | `machine_identity` 回退规范位置 `%LOCALAPPDATA%\GuiAgent\machine.json` + 并发先到先得；pool/run_cases 改为强制同步（自愈旧错数据）；服务端已合并历史重复行 |
| 并发模式取消失效（只盯 5 秒） | cancel_watcher 全程盯取消事件，超时即结束 worker 进程树（taskkill /T） |
| 杀 worker 留下孤儿 Chrome（锁 profile/DLL） | 进程树击杀；服务退出 `pool.shutdown()` 回收 slot 常驻 Chrome |
| 外部 agent 并发写同一批验收文件互相污染 | `expected_files` 与排队/运行任务重叠直接拒绝；相同 `output_dir` 返回 warnings |
| 任务灌满队列无 backpressure | 队列深度上限 32，超出 fail-fast 报错 |
| 100+ 活跃任务时 worker 线程 KeyError 死亡 | done 事件先 set 再 trim（同锁内） |
| worker 子进程连不上决策模型（SSL） | worker_main 启动时注入企业 CA（与主进程一致） |
| `--task` 模式嵌套派发 | run_cases 子进程强制 `GUI_AGENT_WORKERS=1`，并行只在 runner 层 |

### 10.2 当前阻塞/限制

- **默认单任务串行**：`GUI_AGENT_WORKERS=1` 时一次一个任务；启用并发见 3.7。
- **persistent profile 独占**：测试必须用独立 home/端口，否则报端口/profile 占用。
- **取消语义**：串行模式协作式（下一步前检查）；并发模式杀进程树，进行中的动作立即中断，不回滚。
- **硬停（Stop-Process）不走清理路径**：slot 常驻 Chrome 会存活（下次启动按端口+profile 复用，不会重复堆积）；要彻底干净用 `Get-Process gui-agent | Stop-Process` 后手动关掉 GuiAgent 的 Chrome 窗口或重启服务再停。
- **MCP 无内置鉴权**：只监听回环；跨机必须加 `GUI_AGENT_ALLOW_REMOTE=1` 并自行加防护。
- **日志网关 413**：单批事件过大时网关拒绝；上传器已拆批，超大截图仍可能触发。
- **跨域 iframe 截图**：OOPIF 内容在主页面截图中可能空白；此类操作走 frame DOM（`click_frame`），不依赖截图。
- **复杂用例步数波动**：015/016 偶发多绕几步（如误点下拉后自我纠正），预算 70 步内可收敛。

### 10.3 常见排障

| 现象 | 处理 |
|---|---|
| MCP 初始化 504/代理页 | `NO_PROXY=127.0.0.1,localhost` |
| `--status` 返回 2 | 服务没起，看 `%LOCALAPPDATA%\GuiAgent\logs\gui-agent.log` |
| `/health ok:false` | 看 `config.errors`：缺 URL/凭证，或 URL 协议不对 |
| 证书 `CERTIFICATE_VERIFY_FAILED` | 内网 CA 进 Windows 证书库，或设 `BAGENT_CA_BUNDLE` |
| 端口 9333 被占 | 换 `GUI_AGENT_BROWSER_PORT`；不要指向日常 Chrome |
| 固定浏览器端口/profile 占用 | 停常驻服务，或使用独立 `GUI_AGENT_HOME` + 端口 |
| 任务一直 queued | 前一个任务在跑；`list_tasks` / `cancel_task` |
| 文件任务 failed | 看 `termination_reason`；补 `expected_files` / 清理旧产物 |
| 截图缺失 | 看事件 `screenshot_url`；确认 Chrome 未被遮挡/崩溃 |
| 需要每一步 | `runs\<run_id>\events.jsonl` + 日志看板 |

---

## 11. 运维命令

```powershell
# 健康
Invoke-WebRequest http://127.0.0.1:8791/health -UseBasicParsing

# 状态
& "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe" --status --port 8791

# 自检
& "$env:LOCALAPPDATA\GuiAgent\app\gui-agent.exe" --self-check

# 看日志
Get-Content "$env:LOCALAPPDATA\GuiAgent\logs\gui-agent.log" -Tail 100

# 重启
Get-Process gui-agent | Stop-Process -Force
wscript.exe //B //Nologo "$env:LOCALAPPDATA\GuiAgent\gui-agent-launch.vbs"

# 清理测试 home
Remove-Item D:\gui_agent_test_home -Recurse -Force
```

升级（本机常驻服务已迁移到 uv tool 安装，exe 保留为兜底不再启动）：

```powershell
# 1) 升级到新 tag（持久化安装，启动零网络依赖）
uv tool install --from "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.2.0" gui-agent --reinstall
# 2) 重启
Get-Process gui-agent | Stop-Process -Force
wscript.exe //B //Nologo "$env:LOCALAPPDATA\GuiAgent\gui-agent-launch.vbs"
```

> 自启动 VBS 启动的是 `%USERPROFILE%\.local\bin\gui-agent.exe`（uv tool 安装的 shim）。
> VBS 必须是纯 ASCII——中文注释会被 wscript 按 ANSI 解析导致整个脚本失效。
> exe 构建链（PyInstaller spec / install.ps1 / zip）完整保留在仓库，
> 仅在目标机器无法安装 uv 时启用。

升级（exe 兜底路径，仅无法装 uv 的机器）：

---

## 12. 交接检查清单

接手后按顺序确认：

1. `git log -1` 是否是最新提交；
2. 发布链路是否健康：
   `uvx --system-certs --index "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/" gui-agent --version`
   （应输出当前版本号）；
3. `/health` 是否 `ok=true`；
4. `settings.json` 的 `BAGENT_DECISION_APIKEY` 是否有效（不要打印 key 到日志）；
5. `agent_status` 的 decision/grounding/verification 是否 ready；
6. 跑一条最小任务验证 MCP（`samples/mcp_answer_probe.py`）；
7. 跑一条文件任务验证 `expected_files` 与权威书面结果；
8. 看日志看板是否有本次任务、截图、模型 IO，且 `issues` 为空；
9. 全量回归 16 条（`run_cases.py --all` / `mcp_run_cases.py` / `uvx_run_cases.py`）
   并生成效率报告（`make_report.py`）；
10. 需要并发时：`settings.json` 设 `GUI_AGENT_WORKERS=N`，重启后用
    `samples/mcp_concurrent_probe.py` 验证两任务同时执行。

---

## 13. 相关文档

- **外部接入指南（发东利等使用方）**：[`uvx-guide.md`](uvx-guide.md)
- **MCP 配置模板（可直接发用户）**：[`packaging/mcp-config.example.json`](packaging/mcp-config.example.json)
- **发布服务说明（网关路由/端点/发版）**：[`log_server/release-README.md`](log_server/release-README.md)
- **内部分发说明（架构/角色/发版）**：[`uvx-分发说明.md`](uvx-分发说明.md)
- 引擎与动作细节：[`hybrid_agent/README.md`](hybrid_agent/README.md)
- exe 构建/安装/环境变量（兜底）：[`packaging/README.md`](packaging/README.md)
- 日志服务接口/部署：[`log_server/README.md`](log_server/README.md)
- 样例跑批：[`samples/README.md`](samples/README.md)
- 倒序验证问题记录：[`samples/reverse-run-notes.md`](samples/reverse-run-notes.md)
- 16 条最终结果：[`samples/final-results-20261203.md`](samples/final-results-20261203.md)
- 效率报告生成器：[`samples/make_report.py`](samples/make_report.py)（产物 `browser用户用例效率报告.xlsx`）

---

## 14. 设计取舍（为什么这样）

- **对外分发走发布网关而不是代码仓**：用户零凭证（免鉴权下载）、零版本管理
  （索引自动解析最新）、双区同 URL；代码仓只当源头，不成为外部依赖。
- **制品是 wheel 而不是 exe**：600KB vs 85MB、构建 30 秒 vs 2 分钟、
  依赖由 uv 从默认源解析（始终最新）；exe 保留为无法装 uv 场景的兜底。
- **MCP 只做入口，不把模型密钥放协议里**：密钥在服务端配置，客户端只连本地回环。
- **并发靠子进程隔离，不改引擎**：`GUI_AGENT_HOME`/`GUI_AGENT_BROWSER_PORT` 是现成的
  隔离边界；worker 池只是把“每任务一个干净环境”工程化，引擎代码零改动。
- **文件验收优先于模型自述**：模型说完成不算，文件存在且是本次新产物才算；
  无契约的下载任务用框架核实的下载事实兜底（隐式完成判定）。
- **契约可显式传，也可从指令推断**：降低调用方负担，但推断只覆盖“目录 + 最终文件名”明确的场景。
- **日志上传 best-effort**：服务不可达不阻塞任务，本地 events.jsonl 始终完整。
- **测试与生产隔离 profile**：避免验证任务和用户任务抢 Chrome/profile。
