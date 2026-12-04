# GUI Agent 中央日志服务（10.170.31.148:8003）

把每个用户机器上 `gui-agent.exe` 的任务执行过程（步骤、动作、状态、模型/Jev 调用摘要、截图）
增量上传到一台中心服务器，并在浏览器里按“机器 → 任务 → 步骤”查看。

两个看板并存：

| 地址 | 说明 |
| --- | --- |
| <http://10.170.31.148:8003/dashboard> | **新版日志中心**（推荐）：总览、步骤轨迹、模型 IO、问题定位 |
| <http://10.170.31.148:8003/> | 旧版看板，保留兼容，样式与交互未改动 |

```
用户 PC gui-agent.exe
  ├─ events.jsonl（本地完整轨迹，保留）
  └─ RemoteLogUploader 后台线程
        ├─ POST /api/v1/ingest                             事件批量 + 机器/任务元数据
        └─ POST /api/v1/images                             截图原始 PNG/JPG（头参数）
                                   │
                   10.170.31.148:8003（本服务）
                   ├─ SQLite: /data/gui_agent_logs/data/logs.db
                   ├─ 截图:   /data/gui_agent_logs/data/images/<machine>/<task>/
                   ├─ 旧看板: http://10.170.31.148:8003/
                   └─ 新看板: http://10.170.31.148:8003/dashboard
```

## 上传接口（已发布，参数与传参方式不要改）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/ingest` | 机器 + 任务元数据 + 一批原始事件（按 `event_id` 幂等） |
| POST | `/api/v1/images` | 原始截图字节，参数走请求头 `X-Machine-Id` / `X-Task-Id` / `X-Image-Id`（按 ID 幂等） |

这两个接口是客户端 exe 已经发布依赖的契约：路径、JSON 结构、请求头、幂等语义都保持不变。
新版看板只增加了读取侧接口和页面，不涉及上传格式。

`/api/v1/images` 仍兼容 query（`?machine_id=&task_id=&image_id=`）和旧路径
`POST /api/v1/images/{machine}/{task}/{image}`。

## 查询接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/health` | 健康检查 + 服务版本 |
| GET | `/api/v1/machines` | 机器列表（任务数、最后上报时间） |
| GET | `/api/v1/tasks?machine_id=&status=&run_mode=&q=&brief=&limit=&offset=` | 任务列表；`brief=1` 为看板用的精简版（指令截断 + token/模型次数 + 结论） |
| GET | `/api/v1/tasks/{task_id}?step=&limit=&include_raw=` | 原始事件分页（旧看板使用） |
| GET | `/api/v1/tasks/{task_id}/insight` | **新看板核心**：按步骤聚合的轨迹 + 模型调用 + 自动问题清单 + 结论 |
| GET | `/api/v1/tasks/{task_id}/events?step=&limit=&offset=` | 紧凑事件列表（不含 raw） |
| GET | `/api/v1/tasks/{task_id}/events/{event_id}?raw=0` | 单条事件完整 `io`；`raw=1` 时才带原始 JSON |
| GET | `/api/v1/overview?days=7` | 总览：成功率、耗时、每日趋势、失败原因、模型用量、需要关注 |
| GET | `/api/v1/issues?days=30&limit=100` | 问题任务清单（失败 / 取消 / “假成功”）与原因分布 |
| GET | `/api/v1/images/...` | 截图 |
| GET | `/dashboard` | 新版日志中心页面 |
| GET | `/` | 旧版看板页面 |

`insight` 的一次响应就是一条任务的完整阅读视图（约 20 KB gzip），包含：

- `task / outcome / stats`：任务头、episode 结论（成功、终止原因、耗时）、汇总指标；
- `steps[]`：按步骤聚合的卡片——动作、目标、截图、耗时、模型想做什么（决策输出里的 `summary`）、
  核查结论、该步骤的模型调用与信号事件（`phase_timing` 等纯过程事件只计数不返回）；
- `models[]`：每次模型调用的角色、模型、用途、token、延迟、输出摘要；
- `issues[]`：自动发现的问题（见下）。

## 新看板设计（/dashboard）

看板的目标是“人类快速读懂轨迹、快速定位问题和模型行为”，不是把事件表换个皮肤。核心变化：

### 1. 总览：先看系统是否健康

- 6 个 KPI：任务数、成功率、平均耗时、模型调用/Token、截图量、运行中；
- **成功率按 episode 结论修正**：客户端把任务标成 `succeeded`、但 `episode_end` 里
  `success=false` 的“假成功”会单独统计并展示，不再虚高；
- 每日任务趋势（成功/失败/运行中/取消堆叠柱）；
- 失败原因排行（stalled、max_steps、observation_unavailable…）；
- 模型用量：按角色（决策/规划/核查/定位）+ 模型统计调用次数、token、平均延迟；
- 机器列表；
- “需要关注”：长时间无更新的运行中任务 + 最近失败任务（带原因标签）。

### 2. 任务列表：一眼分辨正常与异常

任务卡片显示机器、状态色条、来源（用户任务/本地测试）、指令两行、步数、耗时、token、
任务 ID，以及**结论标签**：失败原因（停滞/超时/证据不足…）或“状态不一致”（假成功）。

### 3. 任务详情：按步骤阅读轨迹

不再平铺 500+ 条事件，而是按 `step` 聚合成卡片：

- 头部：状态、指令（可展开）、机器/用户/exe/耗时/步数/事件/模型/Token/截图；
- 轨迹卡片：步骤号、动作 chip、目标、核查状态、耗时、截图缩略图；
  - **模型意图**：直接展示决策模型输出里的 `summary`（“看到什么、准备做什么”），不用点开 IO；
  - 核查结论与原因、错误信息；
  - 折叠展开该步骤的信号事件，每个事件可查看 IO / 原始 JSON；
- 四个页签：**轨迹 / 模型 / 问题 / 事件**；
- 键盘 `J / K` 切换步骤、`/` 聚焦搜索、`Esc` 关闭抽屉。

### 4. 模型页签：为“看模型”服务

每次模型调用一行：步骤、角色、模型、用途、延迟、输入/输出 token、输出摘要；
可按角色过滤；点开抽屉查看完整输入（含截图）、格式化输出、元数据，并可复制。

### 5. 问题页签：自动定位异常

服务端在生成 insight 时自动识别并给出步骤定位：

| 类型 | 触发 |
| --- | --- |
| 任务未成功 | `episode_end.outcome.success = false`，带终止原因 |
| 状态不一致 | 客户端 `succeeded` 但 episode 未通过验收 |
| 决策格式重试 | `decision_format_error`（如 `missing_expected_artifacts`） |
| 步骤停滞 | `framework_recovery`（`step_no_progress ×N`、`exhausted`） |
| 疑似原地打转 | 连续 ≥4 步相同动作 + 相同目标（常见于空目标的 `run_browser_js`） |
| 验证器错误 | 核查模型输出里带 `error_type`（如 HTTP 500） |

## 性能与传输

生产库已有 100+ 任务、4.5 万事件、1.4 GB 原始 JSON；看板对传输做了针对性优化：

- **响应 gzip**（>1.4 KB 自动压缩）：任务 insight 175 KB → 约 20 KB；任务列表 88 KB → 12 KB；
- **HTTP/1.1 长连接**：浏览器复用连接，轮询不再每次握手；
- **ETag + Cache-Control**：轮询命中 304 时几乎零传输；
- **读接口按需裁剪**：默认不返回 `raw`，事件默认不带完整 `io`，只有点击时才取单条；
- **服务端短缓存**：overview 10 s、模型聚合 60 s、单任务 insight 8 s；
- 旧看板同样受益（gzip 后 2.4 MB 的任务详情约 250 KB）。

## 机器与任务标识

- `machine_id`：每个安装生成的 UUID，保存在 `%LOCALAPPDATA%\GuiAgent\machine.json`；
  同时上报主机名、用户名、OS、exe 版本。
- `task_id`：MCP/`--task` 的任务 ID（每次任务唯一）；`run_id` 是本次 episode。
- 每个任务单独记录产生它的 exe 版本（`agent_version`），看板任务卡片显示 `exe 1.0.0`。

## 指令记录

- 看板展示的是**用户原始指令**。MCP 常驻服务执行前会移除句尾的“关闭/退出浏览器”从句
  （避免智能体反复 Alt+F4、窗口不在前台时关不掉，最终 stalled），该调整只影响执行，不影响日志。
- 所以轨迹里没有“关闭浏览器”这一步是预期行为；双击指令可展开全文，右上角可复制指令。
- 修复前上传的历史任务记录的是执行时的指令，可能缺该从句；需要时可按原始指令回填。

## 模型输入输出（三类）

每条 `model_call` / `jev_call` / `grounding` 事件都会抽取结构化 `io`：

- 角色：`decision`（决策）、`planner`（规划）、`verifier`/Jev（核查）、`grounding`（定位）；
- 模型名、purpose、tokens、延迟；
- 输入文本、输入截图；
- 输出文本（JSON 会格式化）。

新看板把决策输出的 `summary` 直接展示在步骤卡片上，其余完整内容在“模型 IO”抽屉里按需加载。

## 部署（148 服务器）

服务器：EulerOS，Python 3.9，systemd。

```bash
mkdir -p /data/gui_agent_logs/server /data/gui_agent_logs/data
# 上传 agent_log_server.py、dashboard.html（viewer.html 保留旧看板）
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

升级（改完 `agent_log_server.py` / `dashboard.html` 后）：

```bash
cd /data/gui_agent_logs/server
cp -a agent_log_server.py agent_log_server.py.bak-$(date +%Y%m%d-%H%M%S)
cp -a dashboard.html dashboard.html.bak-$(date +%Y%m%d-%H%M%S) 2>/dev/null || true
# 上传新文件后
systemctl restart gui-agent-logs
curl -s localhost:8003/api/v1/health
```

回滚：把 `.bak-*` 覆盖回原文件名并重启服务即可（新接口是增量，旧页面不受影响）。

部署脚本（本机开发用，需要 paramiko）：`python log_server/deploy.py --host 10.170.31.148 --user root --password <pw>`。
脚本会上传 `agent_log_server.py` / `dashboard.html` / `viewer.html` 三个文件。

## 客户端配置

exe 默认上传到公司网关 `https://apigw-dgg-b0.huawei.com/api/GUIAgent`（双区可达，
由网关转发到本服务），无需配置即可用。截图上传是普通 POST：

```http
POST /api/v1/images
Content-Type: application/octet-stream
X-Machine-Id: <machine_id>
X-Task-Id: <task_id>
X-Image-Id: <sha.png>

<图片原始字节>
```

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `GUI_AGENT_LOG_URL` | `https://apigw-dgg-b0.huawei.com/api/GUIAgent` | 日志网关地址（`http://10.170.31.148:8003` 直连仅限服务器本机调试，外部机器不可达） |
| `GUI_AGENT_LOG_DISABLED` | `0` | 设 `1` 关闭上传（本地 events.jsonl 仍保留） |
| `GUI_AGENT_LOG_TOKEN` | 空 | 服务端启用 `--token` 时必填 |

上传是后台线程、best-effort：服务不可达只记 WARNING，不阻塞任务；本地
`%LOCALAPPDATA%\GuiAgent\runs\<run_id>\events.jsonl` 与 `assets/` 始终完整保留。

## 鉴权

当前内网开放（端口 8003）。如需收紧：

```bash
# 在 systemd ExecStart 末尾加 --token <secret>，重启服务
# 客户端 settings.json 加 "GUI_AGENT_LOG_TOKEN": "<secret>"
```

## 数据与清理

- 数据库：`/data/gui_agent_logs/data/logs.db`（WAL，自动建表）。
- 截图：`/data/gui_agent_logs/data/images/<machine_id>/<task_id>/`。
- 事件按 `seq` 排序，保留原始 JSON（详情默认不带 raw，展开时按需取）。
- 旧看板每 5 秒刷新；新看板轮询更克制：总览 15 s、任务列表 15 s、运行中任务详情 10 s，
  页面不可见时暂停。
- 清理策略建议按 `tasks.started_at` 定期删除 30 天前任务及其图片（当前未自动清理）。

## 已验证

- 真实任务上传：`task_id=87cb843fc59b`，146 个事件、35 张截图，状态 `succeeded`；
  线上库 100+ 任务、4.5 万事件。
- 上传接口幂等：重复 `event_id`/`image_id` 不会重复入库；新服务自检 ingest + image 均返回 200。
- 旧看板 `/` 在新服务上正常（任务列表、事件表、截图、模型 IO）。
- 新看板 `/dashboard`：总览、任务轨迹、步骤展开、模型表、IO 抽屉、问题页签、事件页签、
  0 事件任务、1100px 窄窗口均正常，无 JS 报错、无横向溢出。
- 传输：overview 2.4 KB(gzip)、任务列表 12 KB(gzip)、insight 20 KB(gzip)。
