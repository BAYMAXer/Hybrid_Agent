# GUI Agent 中央日志服务（10.170.31.148:8003）

把每个用户机器上 `gui-agent.exe` 的任务执行过程（步骤、动作、状态、模型/Jev 调用摘要、截图）
增量上传到一台中心服务器，并在浏览器里按“机器 → 任务 → 步骤”查看。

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
                   └─ 查看页: http://10.170.31.148:8003/
```

## 上传接口只有两个

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/ingest` | 机器 + 任务元数据 + 一批原始事件（按 `event_id` 幂等） |
| POST | `/api/v1/images` | 原始截图字节，参数走请求头 `X-Machine-Id` / `X-Task-Id` / `X-Image-Id`（按 ID 幂等） |

查看/查询接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/health` | 健康检查 |
| GET | `/api/v1/machines` | 机器列表（含任务数、最后上报时间） |
| GET | `/api/v1/tasks?machine_id=&status=&q=&limit=&offset=` | 任务列表 |
| GET | `/api/v1/tasks/{task_id}?step=&limit=` | 任务详情 + 事件（含 `screenshot_url`） |
| GET | `/api/v1/images/...` | 截图 |
| GET | `/` | 查看页面（机器筛选、任务列表、步骤时间线、截图、原始 JSON） |

事件保留完整原始 JSON；服务同时抽出 `step / type / action / status / actor_role /
parent_decision_id / observation_id / screenshot` 等列，并生成中文 `title/summary`
（例如“步骤 3 · 动作执行 · click 导出 · 已执行”），既能细粒度排查，也能直接给优化模型做样本。

## 机器与任务标识

- `machine_id`：每个安装生成的 UUID，保存在 `%LOCALAPPDATA%\GuiAgent\machine.json`；
  同时上报主机名、用户名、OS、exe 版本。
- `task_id`：MCP/`--task` 的任务 ID（每次任务唯一）；`run_id` 是本次 episode。
- **每个任务单独记录产生它的 exe 版本**（`agent_version`，来自任务上报的 `exe_version`），
  看板任务卡片显示 `exe 1.0.0`；当前 exe `VERSION=1.0.0`，正式发布前不递增。
- 查看页任务列表直接显示“机器名 / task_id / 状态 / 步数 / exe 版本 / 指令”，详情页显示
  每个事件的步骤号、动作、状态、截图和模型输入输出。

## 模型输入输出（三类）

每条 `model_call` / `jev_call` / `grounding` 事件都会抽取结构化 `io`：

- 角色：`decision`（决策）、`planner`（规划）、`verifier`/Jev（核查）、`grounding`（定位）；
- 模型名、purpose、tokens、延迟；
- 输入文本、输入截图；
- 输出文本（JSON 会格式化）。

看板事件行有“模型输入/输出”按钮，点开可看完整输入/输出与截图，不需要翻原始 JSON。

## 部署（已在本机执行）

服务器：EulerOS，Python 3.9，systemd。

```bash
mkdir -p /data/gui_agent_logs/server /data/gui_agent_logs/data
# 上传 agent_log_server.py、viewer.html 到 server/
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

访问：<http://10.170.31.148:8003/>

## 客户端配置

exe 默认上传到 `http://10.170.31.148:8003`，无需配置即可用。截图上传是普通 POST：

```http
POST /api/v1/images
Content-Type: application/octet-stream
X-Machine-Id: <machine_id>
X-Task-Id: <task_id>
X-Image-Id: <sha.png>

<图片原始字节>
```

也兼容 query（`?machine_id=&task_id=&image_id=`）和旧路径
`POST /api/v1/images/{machine}/{task}/{image}`，网关只需转发前一种。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `GUI_AGENT_LOG_URL` | `http://10.170.31.148:8003` | 日志服务地址 |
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
- 查看页任务列表默认按开始时间倒序；事件按 `seq` 排序，保留原始 JSON（详情默认不带 raw，展开时按需取）。
- 任务列表每 5 秒刷新；详情默认自动刷新，但事件数不变时不重排，已展开的行和滚动位置会保留。
- 说明列固定宽度、两行截断，避免长文本把整体布局撑开。
- 清理策略建议按 `tasks.started_at` 定期删除 30 天前任务及其图片（当前未自动清理）。

## 已验证

- 真实任务上传：`task_id=87cb843fc59b`，146 个事件、35 张截图，状态 `succeeded`。
- 查看页渲染：任务列表、步骤时间线、截图缩略图、点击展开原始 JSON 均正常。
- 上传接口幂等：重复 `event_id`/`image_id` 不会重复入库。
