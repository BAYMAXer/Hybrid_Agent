# Browser Agent — stdio MCP 服务

把 Chrome 里的「Browser Agent」扩展能力，通过 **stdio MCP + WebSocket** 暴露给主 Agent（DeepSeek Harness）。

```
主 Agent / DSH ── stdio(MCP, JSON-RPC 2.0) ──▶ browser-agent-mcp.mjs ── WebSocket ──▶ Chrome 插件(command-bridge.js)
                                                                                            │
                                                                                            ▼
                                                                                浏览器 Agent 执行器 → 用户浏览器页面(GUI)
```

对应设计稿 `browser-agent-integration-v1.md`。本实现是一个**零 npm 依赖**的单文件 Node 进程，同时承担：

1. **stdio MCP 服务端**（stdin/stdout，newline-delimited JSON-RPC 2.0）
2. **WebSocket 服务端**（默认 `127.0.0.1:17902/ws`），插件作为 WS 客户端主动连入

插件侧协议与现有 `command-bridge.js` **完全一致**，因此**不需要改插件**。

---

## 启动方式（它是 stdio 子进程，不是常驻 daemon）

这个服务**不是一个常驻后台服务**，而是由「主 Agent 的 MCP 客户端」按需拉起的**子进程**。一个进程同时做两件事：

1. 从 **stdin** 读 MCP 的 JSON-RPC、往 **stdout** 写回（面向主 Agent）；
2. 监听 `127.0.0.1:17902/ws` 的 **WebSocket**（面向 Chrome 插件）。

### 方式 A：由主 Agent 拉起（正常用法）

GTS / Claude / Cursor 等客户端读 MCP 配置后，执行 `node browser-agent-mcp.mjs` 并把它作为子进程常驻：

```
主 Agent 启动 / 重连 MCP
   └─ spawn: node D:/MCP_SERVER_SF/browser-agent-mcp/browser-agent-mcp.mjs
          ├─ 绑定 ws://127.0.0.1:17902/ws   ← Chrome 插件自动连入
          └─ stdin/stdout 跑 MCP 协议        ← 主 Agent 调工具
```

- 进程生命周期 = MCP 连接生命周期：主 Agent 断开/关闭 MCP 时会关掉它的 stdin，进程随之退出。
- GTS 的配置在 `...\gts-network-agent-electron\sdk_config\.agent-sdk\mcp_config.json`（见「五、MCP 配置」）。

### 方式 B：手动本地启动（调试 / 看日志用）

```bat
cd /d D:\MCP_SERVER_SF\browser-agent-mcp
node browser-agent-mcp.mjs
```

启动后终端会停在原地（stdin 等待 MCP 输入），并打印：

```
[browser-agent-mcp] WebSocket 服务端监听 ws://127.0.0.1:17902/ws（等待插件接入）
[browser-agent-mcp] MCP stdio 就绪，工具数： 7
[browser-agent-mcp] 插件 WebSocket 已接入 127.0.0.1:xxxxx
[browser-agent-mcp] 插件握手： browser-agent-bridge v0.15.76
```

- 此时 Chrome 插件会自动连上（上面后两行就是插件连入的证据）。
- 手动启动**只用于看日志/调试**；正常跑任务请走方式 A（由主 Agent 拉起），**不要手动常驻**，否则会和主 Agent 拉起的实例抢 17902。
- 按 `Ctrl+C` 退出。

### 怎么确认它在跑

```bat
:: 17902 有 LISTENING 说明 WebSocket 已绑定
netstat -ano | findstr ":17902"

:: 查是谁拉起的（主 Agent 拉起的 node 子进程）
wmic process where "name='node.exe'" get processid,commandline | findstr browser-agent-mcp
```

### 三个测试脚本（都自带拉起逻辑，不用你手动起）

| 命令 | 作用 |
|---|---|
| `node test-mcp.mjs` | spawn 服务 + mock 插件，端到端 6 项断言 |
| `node test-sdk.mjs` | 用真实 MCP SDK（`@modelcontextprotocol/client@2.0.0`）连接，4 项断言 |
| `node live-check.mjs` | spawn 服务并存活观察，看真实插件是否重连（默认 20s，`set LIVE_SECONDS=12` 可缩短） |

---

## 一、工具

| MCP 工具 | 转发到插件的动作 | 说明 |
|---|---|---|
| `start_browser_flow` | `start` | 提交自然语言任务（后台新标签或当前页） |
| `continue_browser_flow` | `resume` / `start` | 恢复暂停/等待任务；无任务时当作新任务 |
| `wait_browser_flow` | 轮询 `getState` | 等待任务到终态，返回结果 |
| `browser_status` | `getState` | 查询当前状态（不等待） |
| `browser_list_connections` | — | **多机用**：列出在线浏览器会话（sid / 版本 / 来源 IP） |
| `browser_bridge_status` | — | **诊断用**：桥的端口/插件连接/扩展目录/版本，不碰网页 |
| `browser_cancel` | `cancel` | 取消当前任务 |
| `browser_pause` | `pause` | 暂停当前任务 |
| `browser_resume` | `resume` | 恢复当前任务 |

结果统一为 `contract_version: "browser-agent/v1"` 的四种 kind：

- `pending` — 执行中（含 `task_id`），继续 `wait_browser_flow`
- `needs_user_input` — 需要用户补充/确认（`prompt`）
- `complete_text` — 完成（`answer` + `references`）
- `failed` — 失败/取消（`error.code/message`）

---

## 二、运行要求

1. Chrome 已加载插件：目录 `D:\MCP_SERVER_SF\browser-agent-0.15.76-flat`（manifest.json 所在层）。
2. 插件里三个模型角色已配置并通过「测试连接」（见插件 README）。
3. 插件桥开关默认开启（`command-bridge.js` 默认连 `ws://127.0.0.1:17902/ws`）。
4. 本机有 Node（≥18；DSH 自带 Node 即可）。

---

## 三、端口冲突（重要）

插件默认连 **17902**，本服务默认也在 **17902** 监听。旧的 `bagent_daemon.py`（命令桥守护进程）也占 17901/17902，二者会冲突。

**推荐做法：停掉旧 daemon，让 MCP 服务独占 17902（插件会自动重连到它，无需改插件、无需重载）。**

```bat
:: 杀掉旧 daemon（按需）
netstat -ano | findstr ":17902" | findstr "LISTENING"
taskkill /PID <上面查到的PID> /F
:: 删除开机自启计划任务（可选）
schtasks /Delete /TN BrowserAgentBridge /F
```

> 若想保留旧 daemon，就把本服务的 WS 端口换掉并同步改插件：设置环境变量 `BAGENT_WS_PORT=17903`，
> 同时把插件 `browser-agent-0.15.76-flat\command-bridge.js` 里的 `BRIDGE_WS_PORT` 从 17902 改成 17903 并重载插件。

### 同类实例自动接管（重要）

主 Agent（GTS）偶尔会**重复拉起本服务**：旧进程没退、新进程绑不上端口，于是新进程没有插件连接，
工具调用就会报「插件未连接（已尝试自动打开浏览器仍无连接）」。

本服务内置接管机制：新实例遇到 `EADDRINUSE` 时，先请求旧实例的 `GET /__agent_mcp_shutdown`，
旧实例是同类就回 200 并自行退出，新实例随即抢占端口。若占用者是别的程序（如 `bagent_daemon.py`），
请求不会成功，只会持续重试，不会误杀。

排查命令：

```bat
:: 看端口归谁
netstat -ano | findstr ":17902"
:: 问一下当前实例：pid / 是否有插件连接
curl http://127.0.0.1:17902/__agent_mcp_whoami
```

若发现多个 `browser-agent-mcp` 进程且不是最新那个在监听，直接保留监听端口那个，其余可结束。

---

## 四、环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `BAGENT_WS_HOST` | `127.0.0.1` | WebSocket 监听地址（应保持回环） |
| `BAGENT_WS_PORT` | `17902` | WebSocket 端口（与插件 `BRIDGE_WS_PORT` 一致） |
| `AUTO_LAUNCH_CHROME` | `1`(开) | 插件未连接时自动打开浏览器（设 `0`/`false`/`no` 关闭） |
| `CHROME_PATH` | 自动探测 | 浏览器可执行文件路径（缺省自动找 Chrome，找不到再找 Edge） |
| `BAGENT_EXTENSION_ID` | 自动识别 | 仅授权本机 Browser Agent 扩展调用模型。CRX 装机的固定 ID 已内置，无需填写；解压加载识别失败时从扩展管理页复制 32 位 ID 填入 |
| `BAGENT_LOG_DIR` | `文档\browser-agent-logs` | 项目日志落盘目录（任务记录/截图）。扩展经 `projectlog` 消息交给本进程写盘，**不需要 Python native-host** |
| `BAGENT_LOG_CONFIG` | 脚本同目录 `log-config.json` | 日志目录配置文件（侧栏「保存目录」即写这里）；同时设置时 `BAGENT_LOG_DIR` 优先 |

日志全部写 stderr；stdout 只输出 MCP 协议 JSON，避免污染。

### 项目日志落盘（projectlog 消息）

扩展和本进程之间原有的 native messaging 通道已去掉，落盘改走同一条 WebSocket：

```
扩展 → {"type":"projectlog","id":"<uuid>","command":"save","record":{...}}
MCP  → {"type":"projectlog.result","id":"<uuid>","ok":true,"result":{"status":"ok"}}
```

支持的命令与旧 native-host 完全一致：`health` / `setDirectory` / `save` / `import` /
`frame` / `list` / `getRecord` / `update` / `remove` / `getFrame`；磁盘布局也一致
（`records/<task_id>.json`、`frames/<task_id>/<frame_id>.{json,png}`、
`records/_host_lifecycle.log`），历史记录可以直接复用。
写失败只回错误码，**不影响任务本身**（插件侧会自动降级为「暂不落盘」）。


### 模型请求代理（凭证不出 MCP 进程）

扩展**不在任何地方写死模型地址与凭证**。三个模型角色的推理请求由插件经同一条
WebSocket 提交（`model.request`），本进程按下面的环境变量选择网关、构造鉴权头、
转发并回传结果——端点与凭证只存在于 MCP 进程环境（即 MCP 客户端的私有配置），
扩展与页面拿不到。配置由 MCP 进程启动时读取，改动后需重连/重启 MCP。

| 角色 | URL 环境变量 | 模型与协议 | 鉴权取值 |
|---|---|---|---|
| 决策、技能答题 | `BAGENT_DECISION_URL` | `BAGENT_DECISION_MODEL`（默认 `Qwen3.6-27B`），Chat Completions；回包是 Anthropic Messages 形状时自动归一化 | ① 老网关：`BAGENT_DECISION_HW_APPKEY` / `BAGENT_DECISION_HW_ID`（`X-HW-APPKEY` / `X-HW-ID`）② 两个字段为空时：`BAGENT_DECISION_APIKEY`（`Authorization: Bearer`） |
| 截图定位 | `BAGENT_GROUNDING_URL` | `UI-Venus-2-9B`，Chat Completions | 共用云网关请求头 |
| JEV 核验 | `BAGENT_VERIFICATION_URL` | `d3-flash`，System One | 共用云网关请求头 |

- **决策角色双鉴权**：默认走老网关（`X-HW-APPKEY` / `X-HW-ID`）；当这两个字段**都为空**且填了
  `BAGENT_DECISION_APIKEY` 时，自动切换为 API Key 模式（`Authorization: Bearer <key>`）。
  两种模式只按这两个字段是否为空切换，不猜端点；同时填了老网关字段时以老网关为准。
- **Anthropic 风格端点**（`…/v1/messages`，如 `api.maas.gts.huawei.com/gtsllm_agent/v1/messages`）：
  请求仍按 OpenAI 形状原样发送（该网关接受 `messages` 里 `role:"system"` 和 `image_url` 图片块，
  实测图片会计入 `input_tokens`），**只有回包**是 Anthropic 形状
  （`content:[{type:"text"}]` + `stop_reason`）时归一化成内部统一的 `choices`，插件侧无感。
  ⚠️ 该网关会**静默丢弃** Anthropic 原生的 `{type:"image",source:{...}}` 块（`input_tokens` 不增加），
  所以不能把图片改写成 Anthropic 格式，必须保持 `image_url`。模型名填部署名（如 `common`）。
- **内网 CA 证书**：`api.maas.gts.huawei.com` 用的是内网 CA（`HWBPIT Enterprise CA 1`），
  Node 默认只信自带根证书，会报 `fetch failed`。在该端点的 MCP 环境里加一条
  `"NODE_OPTIONS": "--use-system-ca"`（Node ≥ 22.15，GTS 自带 22.18 满足），
  让 Node 用 Windows 证书库校验；老版本 Node 可改用 `NODE_EXTRA_CA_CERTS=<导出的 CA PEM>`。
- 云网关请求头：`BAGENT_CLOUD_AUTHORIZATION`（完整 `Authorization` 值，含 `bearer ` 前缀）、
  `BAGENT_CLOUD_HW_APPKEY` / `BAGENT_CLOUD_HW_ID`（`X-HW-APPKEY` / `X-HW-ID`）。
- 模型部署名可用 `BAGENT_DECISION_MODEL` / `BAGENT_GROUNDING_MODEL` / `BAGENT_VERIFICATION_MODEL` 覆盖。
- 一个角色只有 URL、模型名、鉴权头**全部合法**才算配置就绪；任一缺失则该角色不可用，
  插件侧栏会显示「MCP 模型未就绪 / invalid_configuration」。
- **唯一填写处**：本目录 `mcp.json` 的 `env`（仓库保留空值模板，凭证只填在各自机器的
  私有副本里，不进 git）。`deploy-new-pc.py` 会把它写进 GTS 配置并转发给 17902 持有实例。
- 独立运行的 `start-holder.bat` 只读取其启动环境（不从 mcp.json 读），须单独提供同样的变量。

### 自动打开浏览器（浏览器没开也能用）

插件未连接时，本服务会**自动拉起 Chrome/Edge**（默认开启），打开一个空白标签，等其扩展连上本桥（最多等 40s，覆盖扩展 30s 保活唤醒），再继续执行命令。

- 探测顺序：`CHROME_PATH` → 本机常见 Chrome 安装路径 → Edge。
- 浏览器**已在运行**：复用现有实例，只是开个新标签把扩展唤醒。
- 浏览器**未运行**：直接启动它（扩展会随浏览器启动连上来）。
- 浏览器**只剩后台进程、没有任何窗口**（Windows 上关掉所有窗口后 Chrome 常驻）：插件会抛
  `No current window`，这时服务会 `--new-window about:blank` **补一个新窗口并重试一次**。
- 30s 内只自动打开一次，避免每条命令都反复拉起。
- 想关掉：设 `AUTO_LAUNCH_CHROME=0`。

> 前提仍是：该 Chrome 里**已安装并启用** browser-agent 扩展（首次需要手动加载一次扩展目录）。之后即便关了浏览器，MCP 也会自动把它打开。

---

## 五、MCP 配置

### 5.1 标准 `mcpServers` 格式（Claude Desktop / Cursor / 通用 MCP 客户端）

直接粘贴即可（也可直接拷贝本目录的 `mcp.json`，把 `env` 里空着的凭证填上）：

```json
{
  "mcpServers": {
    "browser-agent": {
      "type": "stdio",
      "command": "node",
      "args": [
        "D:/MCP_SERVER_SF/browser-agent-mcp/browser-agent-mcp.mjs"
      ],
      "env": {
        "BAGENT_WS_PORT": "17902",
        "BAGENT_DECISION_URL": "https://apigw-dgg-b0.huawei.com/api/GUIagent/Qwen27Bnew",
        "BAGENT_DECISION_MODEL": "Qwen3.6-27B",
        "BAGENT_DECISION_HW_APPKEY": "",
        "BAGENT_DECISION_HW_ID": "",
        "BAGENT_DECISION_APIKEY": "",
        "BAGENT_GROUNDING_URL": "https://apigw-dgg-b0.huawei.com/api/GUIagent/groundingcloud",
        "BAGENT_VERIFICATION_URL": "https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevcloud",
        "BAGENT_CLOUD_AUTHORIZATION": "",
        "BAGENT_CLOUD_HW_APPKEY": "",
        "BAGENT_CLOUD_HW_ID": ""
      },
      "enabled": true,
      "timeout": 300000
    }
  }
}
```

- `command` 可写 `node`，也可写绝对路径 `D:/node-v21.7.1-win-x64/node.exe`（若客户端 PATH 里没有 node）。
- `env.BAGENT_WS_PORT` 与插件 `command-bridge.js` 的 `BRIDGE_WS_PORT` 一致，默认 17902；省略也默认 17902。
- `env.BAGENT_*` 模型配置见第四节：端点可保留模板值，`*_HW_APPKEY` / `*_HW_ID` /
  `BAGENT_CLOUD_AUTHORIZATION` 按网关发放的值填写（只填在私有副本，不进仓库）。
  CRX/策略装机模式**不需要** `BROWSER_AGENT_EXT_DIR`（客户机没有扩展源码目录，
  桥会自动跳过 `--load-extension`，靠注册表策略装好的扩展自行连入）。
- `timeout` 是**单次工具调用超时（毫秒）**，`300000`(5 分钟) 要大于 `wait_browser_flow` 的 240s 等待窗口，否则会被外层超时打断。
- `enabled` 用于开关该 server（GTS 的字段，部分客户端可省略）。

#### 决策模型改用 MaaS（API Key + Anthropic Messages）

把 `env` 里决策相关的四项换成下面这样即可（其余不动）：

```json
"BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
"BAGENT_DECISION_MODEL": "common",
"BAGENT_DECISION_APIKEY": "<该部署的 API Key>",
"BAGENT_DECISION_HW_APPKEY": "",
"BAGENT_DECISION_HW_ID": ""
```

需要额外加一条 `"NODE_OPTIONS": "--use-system-ca"`（内网 CA，见第四节）。探活（curl 走系统证书库，无需该参数）：

```bash
curl -sS -X POST https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages \
  -H "Content-Type: application/json" -H "Authorization: Bearer <key>" \
  -d '{"model":"common","max_tokens":32,"messages":[{"role":"user","content":"ping"}]}'
```

> **GTS-Network-Agent 专用**：GTS 实际读的是
> `C:\Users\r30040076\AppData\Roaming\gts-network-agent-electron\sdk_config\.agent-sdk\mcp_config.json`，
> 我已把 `browser-agent` 条目写进去（含 `enabled`/`timeout`，备份 `mcp_config.json.bak-browser-agent`）。
> 改配置后需**重启 GTS / 在其 MCP 设置里重连**才会重新拉起进程。

### 5.2 DeepSeek Harness 专用（Cordis 格式，不用 mcpServers）

DSH 用 Cordis 的 `mcp-client` 插件连接 MCP server。在用户补丁层
`C:\Users\r30040076\.dsh\profiles\web\cordis.patch.yml` 末尾追加：

```yaml
- id: mcp-browser-agent
  name: "@deepseek-ai/dsh-mcp-client"
  config:
    transport: stdio
    serverName: browser-agent
    command: D:/node-v21.7.1-win-x64/node.exe
    args:
      - D:/MCP_SERVER_SF/browser-agent-mcp/browser-agent-mcp.mjs
    env:
      BAGENT_WS_PORT: "17902"
    toolCallTimeoutMs: 300000
```

要点：

- `transport: stdio`（不是 `type`）、`serverName`（不是 key）是 DSH 的字段名，来自 `@deepseek-ai/dsh-mcp-client` 的 Config schema。
- `command` 用本机 Node（也可写 `node` 走 PATH，或 DSH 自带 Node `C:/Users/r30040076/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe`）。
- `toolCallTimeoutMs: 300000` 必须大于 `wait_browser_flow` 的 240s 等待窗口，否则外层会先超时。
- 改完**重载 DSH**（重启 App，或触发 profile HMR）后，工具以 `mcp__browser-agent__<tool>` 命名出现：
  `mcp__browser-agent__start_browser_flow` 等 7 个。

> 我已把上面这段写进了 `web\cordis.patch.yml`（备份在 `cordis.patch.yml.bak-browser-agent`）。重载后即可在工具列表看到。

### 5.3 排障：`wait`/`status` 报 `Unknown command`（已修复）

**现象**：`start`/`pause`/`cancel`/`resume` 正常，但 `browser_status` / `wait_browser_flow` 返回 `[failed] Unknown command.`。任务其实在浏览器里照常跑（甚至已 `completed`），只是状态取不回来。

**根因**：插件 `command-bridge.js` 把 `status` 映射到内部命令 `getState` 时，`command` 字段漏了映射，后台 `background.js` 的 switch 只有 `case 'getState'`，于是落到 `default: throw Error('Unknown command.')`。

**修复**（两处，均已改好）：
1. 本服务 `browser-agent-mcp.mjs` 的 `getState()` 直接发 `getState`，绕过该 bug（**无需重载插件即生效**）。
2. 插件 `command-bridge.js` 第 35 行 `command:action` 改为 `command:message.type`，修掉根源（给旧 daemon 的 `status` 也用；需**重载扩展**才生效）。

改完代码后需**重启 GTS / 重连 MCP**，让它重新拉起服务进程（磁盘上的新代码才会被加载）。

---

## 六、主 Agent 调用方式（提示词要点）

Agent 拿到这三个核心工具后，按 `start → wait → (continue)` 的循环驱动：

1. 一句需求 → `start_browser_flow(raw_user_message="...")`，返回 `pending + task_id`。
2. `wait_browser_flow(task_id=..., wait_seconds=240)` 持续等待。
3. `complete_text` → 直接用结果；`needs_user_input` → 把 `prompt` 展示给用户，下一轮用 `continue_browser_flow` 恢复；`failed` → 保留原因，不要盲目重提。

复合任务：每一步独立验收，一步完成后再 `start_browser_flow` 提交下一步；不要一次塞进一整条长流水线。

---

## 七、目录

| 文件 | 说明 |
|---|---|
| `browser-agent-mcp.mjs` | MCP 服务本体（零依赖单文件） |
| `mcp.json` | 标准 `mcpServers` 配置（Claude Desktop / Cursor 等直接粘贴） |
| `test-mcp.mjs` | 端到端测试（mock 插件，6 项断言） |
| `test-sdk.mjs` | 用 DSH 实际使用的 `@modelcontextprotocol/client@2.0.0` 做兼容性测试（4 项断言） |
| `test-status.mjs` | 真实插件联调：验证 `browser_status` 走 `getState` 不再报 `Unknown command` |
| `test-nowindow.mjs` | 验证「`No current window` → 自动补窗口 → 重试成功」恢复逻辑（2 项断言） |
| `test-takeover.mjs` | 验证「重复实例自动接管端口」（3 项断言） |
| `test-live-e2e.mjs` | **真机端到端**：新代码起在 17902，等真插件接入并跑一个真实小任务 |
| `live-check.mjs` | 存活观察脚本：让服务跑一段时间，观察真实插件是否重连（冒烟用） |
| `README.md` | 本文件 |

测试：

```bat
node test-mcp.mjs      rem mock 插件端到端
node test-sdk.mjs      rem 真实 MCP SDK 兼容性
node test-takeover.mjs rem 端口接管
node test-nowindow.mjs rem 无窗口恢复
node test-live-e2e.mjs rem 真机端到端（需要 Chrome 已装扩展）
```

---

## 八、稳定性设计（v0.2.0）

| 问题 | 应对 |
|---|---|
| 进程被 GTS 重复拉起、旧实例占端口 | 新实例先 `whoami` 验明同类身份，再 `/__agent_mcp_shutdown` 请旧实例退出；非同类（如 `bagent_daemon.py`）只重试不误杀，连续 3 次失败后退避 |
| 插件没连上 | 自动拉起 Chrome；12 秒仍无连接则追加 `--load-extension=<扩展目录>` 强制加载扩展 |
| Chrome 在跑但没窗口 | 捕获 `No current window` → `--new-window about:blank` 补窗口 → 重试一次 |
| 多个命令同时等插件 | `ensurePluginConnected` 并发去重，只拉起一次浏览器 |
| 插件重连后锚点标签失效 | 新连接到达时清空 `ensureReady` 缓存，下次调用重新引导 |
| 未捕获异常导致进程退出（主 Agent 直接丢连接） | `uncaughtException` / `unhandledRejection` 只记日志、不退出 |
| 难判断是「桥坏了」还是「任务失败」 | `browser_bridge_status` 工具 + `GET /health` |

健康检查：

```powershell
curl http://127.0.0.1:17902/health
# {"ok":true,"version":"0.2.0","ws_bound":true,"plugin_connected":true,...}
```

---

## 九、配套 Skill（让 Agent 自动想到用本服务）

已内置一份 Skill，装到 GTS 的 skills 目录即可：

```
C:\Users\<你>\AppData\Roaming\gts-network-agent-electron\sdk_config\.agent-sdk\skills\browser-agent\
├── SKILL.md
└── _meta.json
```

作用：当用户说「用 browser-agent 打开 <网址>，去 <某处> 下载/查找 <某内容>」时，
Agent 会自动按 `start_browser_flow → wait_browser_flow → (continue_browser_flow)` 驱动，
而不是去写 playwright 脚本或 `fetch` 页面。

> 装好后**重启 GTS**（或在技能页刷新）才会被加载。
> 想放别的客户端：把 `SKILL.md` 的正文作为提示词/系统指令挂上即可，工具名不用改。

---

## 十、局域网多机部署（同事的浏览器接任务）

### 原理

插件是**主动外连**的 WebSocket 客户端，所以：

```
同事的浏览器（扩展） ──ws──> 你机器上的 MCP 服务（监听 0.0.0.0:17902）
```

只要对方能访问你的 IP:17902，就能接入；不需要对方开放任何端口（NAT 后面也行）。

### 1. 服务端（你的机器）

在 `mcp_config.json` 里给 `browser-agent` 加环境变量：

```json
"env": {
  "BAGENT_WS_HOST": "0.0.0.0",
  "BAGENT_WS_PORT": "17902",
  "BAGENT_WS_TOKEN": "bagent-9e9ff9d8c874431c",
  "AUTO_LAUNCH_CHROME": "1"
}
```

放行防火墙入站：

```powershell
New-NetFirewallRule -DisplayName "browser-agent 17902" -Direction Inbound -Protocol TCP -LocalPort 17902 -Action Allow
```

### 2. 插件端（每台接任务的电脑）

`chrome://extensions` → Browser Agent（**命令桥默认开启，设置里已不再提供开关**；若模型未就绪按下面排查）：

| 字段 | 填什么 |
| --- | --- |
| 允许外部程序调用 | ✅ 勾上 |
| 命令桥地址 | 你的局域网 IP，如 `192.168.1.20`（本机留空即可） |
| 令牌 | 与服务端 `BAGENT_WS_TOKEN` 一致 |
| 保存并重连 | 点一下 |

> 本机浏览器**不用填令牌**（回环连接免令牌），跨机必须填。

### 3. 选目标浏览器下任务

```
browser_list_connections            → 看到 2 个会话：machine-A / machine-B
start_browser_flow(..., target="machine-A")
```

`target` 支持 **sid 精确匹配**或 **label 片段**（如 `Windows`、`Chrome 130`、来源 IP）。

### 4. 安全边界（已内置）

| 机制 | 说明 |
| --- | --- |
| 回环免令牌 | 本机 `127.0.0.1` 连接不校验令牌，保持零配置 |
| 远程强制令牌 | 来自其它机器的连接必须带 `BAGENT_WS_TOKEN`，否则 401 |
| 管理接口仅本机 | `/health`、`/__agent_mcp_shutdown` 等对非回环来源返回 403 |
| 未设令牌告警 | 绑非回环地址但没设令牌时，启动日志会明确警告 |

### 5. 已知限制

- 同一个 `sid` 重连会**替换**旧连接（同一浏览器多标签不会重复占位）。
- 一个浏览器同一时刻只能跑**一个**任务（任务状态存在浏览器端，是全局的）。
- 服务端是 GTS 的 stdio 子进程，**GTS 关了服务就没了**；要长期对外提供服务，需要改成独立常驻进程（可另起 `node browser-agent-mcp.mjs` 并保持 stdin 打开，例如挂到 nssm/计划任务）。
