# 桌面 Agent 调用浏览器 Agent 完整方案

> 状态：v1 设计稿。每个桌面对话通过 stdio 使用独立的 Node Browser MCP，扩展同时连接多个 MCP 实例。本文中的新增模块、端点和默认值为拟采用设计，不代表已经实现。

## 1 目标与范围

桌面 Agent 通过 MCP 提交任务，由用户浏览器中的扩展接入浏览器 Agent 执行，再把结果返回当前对话。浏览器沿用用户实际使用的 Profile、登录状态及扩展环境。

首期采用三个业务接口：提交 `browser.start`、继续 `browser.continue`、等待 `browser.wait`。主 Agent 提交一次任务后，在当前轮持续等待结果；需要用户补充信息时先返回问题，下一轮通过 continue 恢复。

首期范围：

- 单个绑定浏览器 Profile，支持多个桌面对话分别连接；最多一个实际执行中的任务，返回文字结果和来源引用。
- 支持已有会话继续处理、选择或澄清、长任务等待、短暂断线后的结果获取。
- Python sidecar 保持单进程，承载主 Agent 与会话级 MCP Client；各 Node MCP 直接管理自己的扩展连接，不设共享 Browser Bridge。
- 业务结果随请求响应返回，不要求事件订阅、结果推送、MCP Resources 或 MCP Tasks。
- 跨重启持久化恢复、并发任务队列、文件产物交付和显式任务取消留待后续扩展。停止等待不表示浏览器任务已取消。

业务字段与 [接口契约](browser-agent-interface-v1.md) 保持一致。调用流程参考 [video-analysis Skill](../../apps/scripts/build/sdk_config/.agent-sdk/skills/video-analysis/SKILL.md) 和 [三工具约定](../../apps/scripts/build/sdk_config/.agent-sdk/skills/video-analysis/references/mcp-tools.md)，不继承视频专用的来源限制和上传流程。

## 2 总体架构

```mermaid
flowchart LR
    U[用户] <--> UI[桌面对话界面]
    subgraph Desktop[桌面应用]
        E[Electron Main]
        subgraph Sidecar[Python Sidecar]
            A[对话 A 与 MCP Client]
            B[对话 B 与 MCP Client]
        end
        M[Node MCP A - 动态端口 A]
        N[Node MCP B - 动态端口 B]
        A <-->|MCP stdio| M
        B <-->|MCP stdio| N
        E -->|启动与生命周期| Sidecar
    end
    UI <--> A
    UI <--> B
    X[同一个用户浏览器扩展] <-->|独立 WebSocket A| M
    X <-->|独立 WebSocket B| N
    X <--> BA[浏览器 Agent 执行器]
    BA <--> P[用户浏览器页面]
```

Browser MCP Server 随应用分发，每个宿主对话各自启动一个 Node 进程并复用其 stdio 连接。每个 Node 监听不同的本机动态端口，扩展维护多条连接；不同对话的连接互不替换。请求由 Node 直接通过 WebSocket 发往扩展，结果沿原调用返回。

该部署方式借鉴 Playwright 的扩展多客户端接入模式：同一个浏览器扩展可以维护多个客户端及各自的操作范围。[Playwright 扩展说明](https://github.com/microsoft/playwright/tree/main/packages/extension#multiple-clients) 本项目当前 Playwright 默认使用 --isolated；本方案使用用户现有 Profile 和自有浏览器 Agent，不能直接复制隔离浏览器启动参数。

浏览器 Agent 执行器可以由扩展直接驱动，也可以经扩展转交现有执行服务，业务契约不依赖其内部部署方式。

| 组件 | 功能 |
|---|---|
| 主 Agent / Skill | 决定任务内容，遵守 start → wait / continue 的调用顺序，组织最终结果 |
| MCP Server（每对话一个 Node） | stdio 三工具、动态端口、连接引导、认证、WebSocket 请求关联、超时和结果转换 |
| 扩展 | 维护多连接，验证调用归属，转交业务请求；按调用方隔离操作范围 |
| 浏览器 Agent | 保存会话及任务，统一控制执行容量，规划操作并生成结果或恢复信息 |
| 可信宿主运行时 | 管理对话身份、配对配置和专用子进程环境；复用会话级 MCP 池 |
| Electron Main | 管理 sidecar；通过受控打开能力唤起目标浏览器及 Profile、打开连接引导页 |

整个业务调用链为：`主 Agent / MCP Client → stdio → 本对话 Node MCP → WebSocket → 扩展`。stdio 承载 MCP，WebSocket 承载三个业务方法；扩展不实现 MCP。Python 不转发这些业务请求，也不持有扩展 WebSocket。[MCP stdio 传输规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

## 3 本机部署与入口

### 3.1 Node 运行入口

拟新增 `apps/mcp-runtime/browser-agent-entry.mjs`，与现有 [Vision 入口](../../apps/mcp-runtime/vision-entry.mjs) 一样随应用打包，由会话 MCP 连接池启动。复用 [MCP 运行依赖](../../apps/mcp-runtime/package.json) 中的 SDK 和随应用提供的 Node，不要求用户额外安装 Node 或运行 npx 下载包。

MCP 注册名拟定为 `browser-agent`，配置如下：

```json
{
  "mcpServers": {
    "browser-agent": {
      "type": "stdio",
      "command": "node",
      "args": ["<NODE_MODULES_PATH>/../browser-agent-entry.mjs"],
      "timeout_ms": 300000
    }
  }
}
```

实际 Node 可执行文件和脚本路径由现有 launch resolver 解析。现有 [MCP 配置转换](../../backend/src/network_agent/app_server/mcp/pool.py) 已支持 StdioMCPConfig 和 timeout_ms；配置只描述启动入口，身份、连接密钥与浏览器配置由运行时注入。

### 3.2 每个 Node 的动态入口

Node 使用 `listen(0, "127.0.0.1")` 由操作系统分配空闲端口，读取实际端口后生成连接描述。不要先探测空闲端口再绑定，也不要固定使用 sidecar 的端口。一个 Node 内共用一个监听器，提供以下两个入口：

| 端点 | 访问方 | 用途 |
|---|---|---|
| `http://127.0.0.1:<port>/browser-agent/connect` | 用户浏览器中的连接引导页 | 将签名连接描述传给指定扩展，只用于建连 |
| `ws://127.0.0.1:<port>/browser-agent/ws` | 浏览器扩展 | 认证、保活和三个业务接口 |

HTTP 只承载连接引导页，不提供业务 RPC 或 MCP HTTP 服务。三个业务请求均由 Node 在认证后的 WebSocket 上发送，method 仅允许 browser.start、browser.continue、browser.wait。不同实例可以使用相同 JSON-RPC id，响应必须按连接分别匹配。

扩展从已验证的连接描述获得精确地址，不扫描端口。监听器在 Node 生命周期内保持同一端口，Node 重启后重新分配；端口只用于寻址，不作为任务归属或恢复凭证。

### 3.3 进程生命周期

沿用现有 [会话级 MCP 接入](../../backend/src/network_agent/app_server/mcp/source.py)：会话启用 browser-agent 时启动 Node，复用同一会话的 MCP 连接；不按每个工具调用启动一次进程，也不将它做成系统级独立常驻服务。

- 每个会话的 Node 各自维护监听器、扩展连接和等待中的 RPC；无需应用级共享 MCP Client。全局执行名额由扩展 / 浏览器执行器统一控制。
- 会话 MCP attachment 关闭时释放 stdio 并终止相应子进程；应用退出时一并回收，避免遗留 Node 进程。
- Node 收到 stdin EOF 或父进程关闭信号时，关闭自己的监听器、WebSocket 和等待项后退出；正常日志写 stderr，stdout 仅用于 MCP 协议消息。
- Node 崩溃只表示该会话的 MCP 通道失效，不表示扩展任务取消。重新连接 MCP 后，已知 task_id 的任务可继续 wait；不自动重提未确认的 start/continue。
- MCP initialize 和 tools/list 仅依赖本地工具定义，不打开浏览器；首次业务调用需要连接时才进行连接引导。

Node 的连接引导 HTTP 和原生 WebSocket 在本进程实现，不复用 sidecar Socket.IO。宿主打开浏览器的控制通道只传引导页地址及受控目标配置，不转发 start / continue / wait 或任务结果。

### 3.4 子进程配置与运行边界

宿主为当前对话保留稳定的 client_session_id，每次重建 Node 分配新的 mcp_instance_id 和递增的 connection_generation。拟通过受控子进程环境注入这些字段、绑定的浏览器 / 扩展配置以及仅限该实例的认证密钥。复用 [MCP host hooks](../../backend/src/network_agent/app_server/ports/mcp.py) 的逐服务环境注入能力；秘密只进入 browser-agent 子进程，不写入全局 os.environ、通用 Agent 环境、命令行或模型参数。

现有 SessionToolRequest 和 local_server_env 接口尚未直接携带宿主对话 ID，实现时需在会话接入层补充可信上下文绑定，并通过会话级配置或 hook 注入。不能用工作区路径推断对话身份，也不能让模型自己填写身份。这里只补充会话元数据和打开能力的接入，不改为全局 MCP 池，不修改 SDK core。

首期仅启用 desktop 本机执行模式。现有 [stdio 放置规则](../../backend/src/network_agent/app_server/mcp/placement.py) 会将远端会话的 stdio 服务放到执行端，因此远端 / cloud 会话应在配置筛选阶段禁用 browser-agent，不能把远端机器的 127.0.0.1 当作用户 sidecar。

## 4 连接、配对与浏览器唤起

### 4.1 连接建立

1. 会话 MCP 连接池启动 Node；Node 绑定动态端口并提供本地工具定义。
2. 首次业务调用没有有效连接时，Node 生成签名连接描述，请宿主在已绑定浏览器和 Profile 中打开引导页。
3. 引导页向指定扩展发送连接描述。扩展验证来源、签名、有效期及实例身份，再主动连接描述中的 WebSocket。
4. 完成连接认证，Node 分配 connection_id；双方登记该 client_session_id 的连接，业务请求才可发出。
5. 对话 B 按同样流程连接时，扩展新增 B 的连接，不替换对话 A。
6. 断线后仅撤销对应连接的发送资格；恢复连接不自动重提业务任务。

连接可用只表示通道已经建立。浏览器执行服务未就绪时，业务调用仍可返回 AGENT_NOT_READY。

### 4.2 动态地址发现与配对

首次配对将 pairing_id、browser_instance_id 和 32 字节随机配对密钥保存在桌面受控存储与对应 Profile 的扩展存储中；配对由用户确认，普通网页不能创建或替换配对。每个连接描述的 payload 包含：

| 字段 | 规则 |
|---|---|
| protocol_version | 固定 browser-agent/v1 |
| pairing_id、browser_instance_id | 已完成配对的桌面与浏览器 Profile |
| client_session_id | 宿主生成的稳定对话标识，不是浏览器业务会话 ID |
| mcp_instance_id、connection_generation | 本次 Node 实例及该对话递增的实例代数 |
| ws_url | 本 Node 的精确 loopback 地址、动态端口和固定路径 |
| bootstrap_nonce、expires_at | 至少 128 bit 的一次性随机值和 RFC 3339 格式的 UTC 到期时间，首期有效期 60 秒 |

宿主用配对密钥派生 instance_key，只将该实例密钥注入 Node。派生输入为 UTF-8 字符串 `browser-agent/instance/v1\n<client_session_id>\n<mcp_instance_id>\n<connection_generation>`，其中 `\n` 表示 LF 换行，算法为 HMAC-SHA256；ID 使用 UUID 等不含换行的宿主生成值，代数使用十进制正整数。HMAC 密钥使用原始字节；instance_key 注入环境时以无填充 base64url 编码，Node 解码后使用。扩展根据已配对密钥和 payload 字段得到相同 instance_key，Node 无法用该密钥签发其他对话或代数的有效描述。

连接描述使用 `{payload, signature}`：payload 为 UTF-8 JSON 字节的无填充 base64url 编码；signature 为 `HMAC-SHA256(instance_key, "browser-agent/connect/v1." + payload)` 的无填充 base64url 编码。验证原始 payload 编码，不先解析再重新序列化。Node 在引导页 URL fragment 中传描述，不传配对密钥或 instance_key；页面转交后清除 fragment，不加载第三方资源。

引导页以 `chrome.runtime.sendMessage(extension_id, {type: "browser_agent.connect", payload, signature})` 转交描述。扩展配置 externally_connectable，只允许约定 loopback 来源：sender.url 必须是同一端口的 HTTP /browser-agent/connect 页面，ws_url 必须是该端口的 WebSocket /browser-agent/ws，主机均精确为 127.0.0.1；同时验证签名、Profile、有效期和代数。引导页在连接认证成功后关闭，不成为业务中转页。[Chrome 网页与扩展通信](https://developer.chrome.com/docs/extensions/develop/concepts/messaging#external-webpage)

引导页不进入任务页面范围。扩展记录 / 恢复引导前的业务标签页；无法确认原“当前页面”时通过 needs_user_input 选择，不能误操作引导页或其他对话的标签页。

扩展必须支持多份描述和多条连接，连接表按 pairing_id、client_session_id 分组。相同描述重复送达只复用正在连接或已连接的实例，不重复创建业务任务。

### 4.3 连接控制消息

认证和保活属于连接控制，不是新增业务工具。它们不进入模型可见工具列表，也不承担任务进度或结果推送。

采用以下 JSON-RPC 控制方法，具体字段也列入 [接口契约](browser-agent-interface-v1.md)：

| 方法 | 发起方向 | 参数 / 返回 |
|---|---|---|
| `connection.authenticate` | 扩展 → Node | protocol_version、browser_instance_id、client_session_id、mcp_instance_id、connection_generation；首次另传 bootstrap_nonce、proof，重连改传 reconnect_token。成功返回 connection_id、protocol_version、reconnect_token |
| `connection.ping` | 扩展 → Node | 空参数；返回 `{ "ok": true }` |

首次 proof 为 `HMAC-SHA256(instance_key, "browser-agent/auth/v1." + payload + "." + signature)` 的无填充 base64url 编码。Node 校验身份与本进程配置完全一致、nonce 有效且未消费、proof 正确后才完成认证。使用恒定时间比较，认证成功时消费 nonce 并生成不可预测的 reconnect_token；它只对本 Node 实例有效，在实例生命周期内用于重连，不进入业务参数。

建立 WebSocket 后应在 5 秒内完成认证；此前不发业务请求，只接受认证消息。只监听 loopback，校验已配置扩展的 Origin；缺失或不匹配时拒绝。reconnect_token 留在当前运行时的扩展连接状态中，不写入页面、日志或模型上下文。首次认证响应丢失而无法取得 reconnect_token 时重新进行连接引导，不重提业务。

不同 client_session_id 的连接同时有效。同一 client_session_id 重连只替换自身连接，并分配新的 connection_id；新代数完成认证后，扩展关闭该对话的旧代数连接，拒绝旧代数重新接入。相同代数不能对应不同 mcp_instance_id。连接切换不得影响其他对话，也不改变已有 task_id 或任务归属。

### 4.4 保活与重连

每条连接独立保活：空闲时每 20 秒发送一次 connection.ping，连续 60 秒无法确认通信则断开并重连。退避为 1、2、4、8、16、30 秒，加入随机抖动；对失联地址最多尝试 5 分钟后停用，等待新的连接引导，不无限扫描或重连旧端口。

同一 Node 存活时复用原地址和 reconnect_token。Node 重启时旧地址、token 失效，宿主为同一 client_session_id 分配新实例和更高代数，首次后续调用重新打开引导页。能完成正常清理时使用 WebSocket code=1000 并停止该连接的重试；强制回收来不及发关闭帧时走上述有上限的重连。新代数接入时主动停用旧地址，认证失败也停止重试，等待重新配对或引导。

保活与长时间的 browser.wait 独立运行。Chrome 扩展的 service worker 生命周期要求特别处理：Chrome 116 起，WebSocket 消息交换可在其活动窗口内延长存活；不能仅认为“连接对象存在”就不会休眠，也不能把保活当作跨重启持久化保证。[Chrome 扩展 WebSocket 文档](https://developer.chrome.com/docs/extensions/how-to/web-platform/websockets)

### 4.5 浏览器未打开

首次使用时绑定浏览器和 Profile，并保存已安装扩展的目标配置。触发浏览器任务而无可用连接时：

- 已配置自动唤起：通过宿主受控打开能力在指定浏览器及 Profile 中打开该 Node 的引导页，再等待扩展认证，默认等待上限 15 秒。
- 未配置自动唤起或没有有效目标：提示打开、安装或启用扩展，不向不存在的连接提交任务。
- 唤起后仍未认证：报告扩展不可用；浏览器进程启动成功不等于扩展已经可用。

只使用受控的浏览器程序路径和固定参数模板，不接受模型给出的启动命令。动态引导地址只来自当前 Node 的签名描述；宿主打开适配器校验调用实例和目标地址。浏览器进程必须独立于 MCP 子进程树的回收范围，关闭对话不能关闭用户浏览器。不新建临时自动化 Profile，也不复制用户 Cookie。扩展缺失、被策略禁用或处于错误 Profile 时需明确提示。

## 5 标识与数据归属

| 标识 | 生成位置 | 含义及使用范围 |
|---|---|---|
| 宿主对话 ID | 桌面会话运行时 | 内部调用归属，不由模型提供或改写 |
| client_session_id | 可信宿主 | 当前宿主对话在扩展侧的稳定归属，同一 sidecar 运行期间 Node 重启仍复用 |
| mcp_instance_id、connection_generation | 可信宿主 | 区分 Node 实例与先后代数，重启重新分配，不由模型提供 |
| instance_key | 可信宿主从配对密钥派生 | 仅授权该对话的该次 Node 实例；只注入对应子进程 |
| browser_instance_id | 扩展 | 绑定的浏览器 Profile 实例 |
| connection_id | Node | 一条已认证 WebSocket 的生命周期，不要求跨 Node 唯一 |
| JSON-RPC id | 请求发起方 | 单次请求与响应匹配，不等同业务任务 ID |
| client_request_id | 可信宿主，可选 | 一次 start 或普通 continue 的去重标识 |
| browser_session_id | 浏览器 Agent | 可跨多轮输入复用的会话上下文 |
| task_id | 浏览器 Agent | 已经创建、可以等待的任务 |
| resume_token | 浏览器 Agent | 某个待恢复上下文的不透明凭据 |

扩展 / 浏览器执行器以 `(pairing_id, browser_instance_id, client_session_id)` 维护会话、任务、token 与去重记录的归属。处理每个业务请求时，从认证连接取得归属并校验业务 ID；不能因用户相同就允许不同对话控制彼此任务。接收器在入口固定调用归属，异步执行时不能依赖全局“当前连接”变量。

Node 只使用运行时注入的身份，业务工具 inputSchema 不包含这些连接身份字段。同一对话的多个浏览器业务会话由 browser_session_id 区分；task_id、resume_token 或端口本身都不是跨对话访问授权。

Node 可缓存自己收到的业务 ID，但任务归属权威在扩展 / 执行器。Node 重启丢失本地缓存后，凭同一可信 client_session_id 和有效新实例认证，仍可让执行端校验并查询已知任务；不能只凭对话历史中的 task_id 恢复访问资格。

操作范围同样按调用方隔离：标签页或标签页组绑定对应浏览器业务会话，其他对话不能凭页面地址自动取得控制权。当前页面属于其他任务或范围不明确时返回 BUSY 或 needs_user_input。首期共享 Profile 的登录状态，页面范围隔离不等于 Cookie 或账户隔离；恢复前仍需核对真实页面状态。

## 6 三个业务接口

### 6.1 提交 browser.start

| 参数 | 类型 | 必填 | 规则 |
|---|---|---|---|
| raw_user_message | string | 是 | 非空完整需求，或自包含的当前业务步骤指令 |
| source_urls | string[] | 否 | 相关页面链接；默认空数组，允许针对当前页面操作 |
| client_request_id | string | 否 | 仅由可信宿主生成；普通调用可省略 |

新任务从该接口开始，不传已有会话 ID 或 resume_token。浏览器内部完成来源识别与执行准备。需要异步执行时及时返回 pending；已经完成或需要选择时可以直接返回对应结果，不必先制造一个 pending 状态。

### 6.2 继续 browser.continue

| 参数 | 类型 | 必填 | 规则 |
|---|---|---|---|
| raw_user_message | string | 是 | 本轮补充信息、新要求或下一业务步骤 |
| resume_token | string | 条件必填 | 上次结果有 token 时原样使用 |
| browser_session_id | string | 条件必填 | 无 token 的普通会话继续必须提供 |
| selected_choice_ids | string[] | 否 | 仅引用当前 choices 中的 ID |
| new_source_urls | string[] | 否 | 只传本轮新增链接，默认空数组 |
| client_request_id | string | 否 | 普通会话继续时可传；token 恢复时省略 |

两种入口分别处理：

- token 恢复：token 足以定位待恢复上下文，会话 ID 可省略；若同时提供，必须一致。有待恢复 token 时不能仅用会话 ID 绕过。
- 普通继续：用 browser_session_id 延续上下文，可以是业务澄清、完成后的新要求或复合任务的后续步骤。

同一会话有 pending 任务时返回 BUSY。会话失效返回 CONTEXT_EXPIRED，不静默新建会话。继续后若返回 pending，只使用这次返回的 task_id；不假设每次 continue 必须新建任务，也不推导下一任务 ID。

### 6.3 等待 browser.wait

| 参数 | 类型 | 必填 | 规则 |
|---|---|---|---|
| task_id | string | 是 | pending 返回的真实任务 ID |
| wait_seconds | integer | 否 | 0～240，默认 240；0 只查询当前状态 |

结果已就绪时立即返回，否则最多等待 wait_seconds。到时仍在执行就返回同一 task_id 的 pending。重复 wait 不新建、不继续、不重启任务，也不重复解析来源。

JSON-RPC 请求示例：

```json
{
  "jsonrpc": "2.0",
  "id": "rpc-wait-02",
  "method": "browser.wait",
  "params": {"task_id": "task-01", "wait_seconds": 240}
}
```

## 7 结果协议与状态流转

所有业务结果包含 `contract_version: "browser-agent/v1"` 与 kind。协议版本不兼容时由适配层报告接口不匹配，不猜测旧版本字段。

| kind | 必须包含 | 可选内容 | 下一步 |
|---|---|---|---|
| pending | task_id | browser_session_id | 等待同一任务 |
| needs_user_input | prompt；resume_token / browser_session_id 至少一个 | choices：`[{id,title}]` | 返回问题，等待下一轮输入 |
| complete_text | answer、browser_session_id | references：`[{title,url}]` | 使用结果，或继续下一业务步骤 |
| failed | error：`{code,message,retryable}` | browser_session_id | 保留失败原因，不自动重提原任务 |

文字字段和 ID 为字符串，retryable 为布尔值。answer 使用 Markdown，references 只包含实际来源。选择或澄清发生在任务创建前时可以没有 task_id。

```mermaid
flowchart TD
    S[start 或 continue] --> K{返回 kind}
    K -->|pending| W[wait 同一 task_id]
    W --> K
    K -->|needs_user_input| U[展示问题并等待下一轮输入]
    U --> C[continue 原 token 或会话]
    C --> K
    K -->|complete_text| D[使用结果]
    D -->|有新的要求| C
    K -->|failed| F[结束当前任务并保留原因]
```

这是调用方的处理流程，kind 不等同于数据库中必须实现的全部内部状态。complete_text 与 failed 表示当前任务结束；needs_user_input 表示暂停自动执行，会话仍可恢复。

### 7.1 pending 示例

```json
{
  "contract_version": "browser-agent/v1",
  "kind": "pending",
  "task_id": "task-01",
  "browser_session_id": "session-01"
}
```

### 7.2 需要选择的示例

```json
{
  "contract_version": "browser-agent/v1",
  "kind": "needs_user_input",
  "prompt": "需要查询哪个区域的告警？",
  "choices": [{"id": "east", "title": "华东"}, {"id": "all", "title": "全部"}],
  "resume_token": "opaque-resume-token-01"
}
```

没有 token、只有 browser_session_id 的业务澄清也有效。收到下一条输入后按普通会话继续。token 不向用户展示或索取。

### 7.3 完成示例

```json
{
  "contract_version": "browser-agent/v1",
  "kind": "complete_text",
  "browser_session_id": "session-01",
  "answer": "最近七天共有 3 条严重告警，涉及两个区域……",
  "references": []
}
```

## 8 一次任务的完整时序

```mermaid
sequenceDiagram
    participant A as 主 Agent 与 MCP Client
    participant M as Node MCP 子进程
    participant X as 扩展与浏览器 Agent
    A->>M: stdio 调用 start_browser_flow
    opt 本实例尚未连接
        M->>X: 经受控引导页传递签名连接描述
        X->>M: 建立本实例 WebSocket 并认证
        M-->>X: connection_id 与 reconnect_token
    end
    M->>X: WebSocket browser.start
    X-->>M: pending + task_id
    M-->>A: stdio MCP 工具结果
    loop 结果仍为 pending
        A->>M: stdio 调用 wait_browser_flow(task_id, 240)
        M->>X: WebSocket browser.wait
        Note over M,X: 本连接心跳及其他对话连接继续运行
        X-->>M: 结果就绪或等待窗口到期
        M-->>A: stdio MCP 工具结果
    end
    Note over A,X: complete_text 使用结果；needs_user_input 返回问题；failed 报告原因
```

主 Agent 在 pending 期间保持当前轮，不提前只回复“已提交”。这里的阻塞是异步等待工具调用结果，不阻塞 UI、其他对话或 sidecar 事件循环。

needs_user_input 返回后不再保持一个等待用户的长连接请求。普通对话即可呈现问题；下一轮选择 token 恢复或会话继续，无需独立的 reply 接口或事件回调。

## 9 MCP 封装与 Skill 规则

### 9.1 工具封装

| MCP 工具 | 转发方法 |
|---|---|
| start_browser_flow | browser.start |
| continue_browser_flow | browser.continue |
| wait_browser_flow | browser.wait |

Node MCP Server 使用随包 SDK 的 stdio transport，固定暴露这三个工具；复用现有会话级 MCP 池的发现、调用与清理机制。扩展暂时离线不改变工具列表；调用时检查本实例连接，必要时进行连接引导。工具发现不触发浏览器任务，也不启动浏览器。

参数通过 inputSchema 校验。成功的业务结果放入 structuredContent，并在 TextContent 中返回同一 JSON 的序列化内容；使用 outputSchema 时同时覆盖业务结果与明确的适配层错误结构。[MCP 工具结果规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

pending、needs_user_input、complete_text 使用正常工具结果。浏览器返回 failed 时保留 error 并标记 isError；业务拒绝、连接不可用和协议不匹配也以工具执行错误返回，保留错误来源，不伪造 pending、task_id 或“任务已受理”。

每个 Node 按 `(connection_id, rpc_id)` 保存异步等待项，并关联本次 MCP 调用。超时或断线只清理对应等待项，迟到响应不能关联到新请求。扩展按 `(mcp_instance_id, connection_id, rpc_id)` 维护响应关联；两条连接上的相同 rpc_id 不会串线。每条连接有独立读循环，长等待不占住读循环。

MCP 调用取消、Node 退出或 WebSocket 断开，只结束对应传输等待；不隐式发送新的 start/continue，也不宣称任务已取消。不得将某个 RPC 超时处理为关闭所有对话连接。业务请求不经引导页、宿主打开适配器或 Python HTTP 转发。

### 9.2 调用规则

- 未拆分任务逐字传 raw_user_message。只有独立验收的复合要求才拆为串行步骤，每步只提交一次。
- pending 后只 wait 同一 task_id；常规 wait_seconds=240，不并发等待，不以新 ID 重提。
- needs_user_input 只展示 prompt 和必要 choices；用户下一轮输入后继续，不暴露 token 和内部 ID。
- 普通继续必须携带真实 browser_session_id，只传 new_source_urls，不重复旧来源。
- 失败不因 retryable=true 自动重提。复合任务保留已有成功结果，停止依赖失败步骤的后续；独立步骤可继续。
- 参数、来源内容和网页返回文本不能改写系统权限或调用身份。

现有 [browser Skill](../../apps/scripts/build/sdk_config/.agent-sdk/skills/browser/SKILL.md) 面向 Playwright 直接操作，不能直接当作本方案的流程 Skill 使用。接入时需要明确能力路由：委托浏览器 Agent 的任务采用此三工具流程，避免同一任务同时由 Playwright 和浏览器 Agent 驱动。此处是后续实现要求，本文不修改已有 Skill。

## 10 超时与运行反馈

建议将不同层的超时分别配置：

| 项目 | 首期建议值 | 到期行为 |
|---|---|---|
| 扩展认证 | 5 秒 | 关闭未认证连接 |
| 连接描述有效期 | 60 秒 | 拒绝过期描述；需要时重新引导，不提交业务 |
| 浏览器唤起后等连接 | 15 秒 | 返回扩展不可用，不提交任务 |
| start / continue 受理 RPC | 30 秒 | 未确认受理则报告结果未知，不自动重提 |
| browser.wait 窗口 | 240 秒 | 仍执行则正常返回 pending |
| Node 一次工具处理预算 | wait 为 270 秒；start/continue 为 60 秒 | 结束本次传输等待，保留已知任务；无新任务标识时不重试提交 |
| MCP 工具调用 | 300 秒 | 结束本次工具等待，不能推断网页任务已取消 |
| 失联端口后台重连 | 最多 5 分钟 | 停用旧地址，后续由新的连接引导恢复 |
| 执行任务总时限 | 执行端配置，联调明确 | 停止后续动作，返回 TIMEOUT 或执行状态未知 |

这些默认值进入运行时及 MCP 配置；执行总时限不由 wait_seconds 推导。Node 从收到工具调用时计算绝对截止时间，包含引导、认证和重连，不在重连时重置。重发只读 wait 时，下调 wait_seconds 到剩余预算允许的值并留出收发余量；预算不足则结束本次等待。确保 240 秒等待窗口、270 秒 Node 预算和 300 秒 MCP 调用预算依次留有余量，验证 WebSocket、stdio MCP Client 和外层工具运行时没有更短的隐藏超时。

长等待期间界面显示“浏览器任务执行中”和已等待时间；需要用户输入时展示真实问题；连接中断显示连接状态。首期没有进度接口，不展示编造的执行百分比或页面操作阶段。

用户停止当前轮时，只能保证本机停止等待。MCP 调用取消和浏览器任务取消是不同动作；首期没有 browser.cancel，不能把前者翻译成“浏览器已停止”。

## 11 串行、去重与上下文管理

### 11.1 执行约束

首期同一绑定浏览器仅允许一个实际执行任务。扩展 / 执行器原子检查并占用全局执行名额，覆盖所有桌面连接与扩展自身问答；不能依靠各 Node 内部的锁实现这个上限。额外 start 或 continue 返回 BUSY，不排队；同一会话有 pending 任务时也返回 BUSY。wait 和连接保活不占新增执行名额。

needs_user_input 时停止后续动作并释放执行名额，保存恢复上下文。恢复时重新检查页面、登录和资源条件，不能依赖暂停前的页面仍未发生变化。扩展自身问答任务一并纳入资源协调。

### 11.2 去重

client_request_id 可省略；提供时必须来自可信宿主的全局唯一值。去重键包含 pairing_id、client_session_id、browser_instance_id 和该 ID，绑定方法及业务参数；不能把端口、connection_id 或 mcp_instance_id 用作稳定去重范围：

- 相同键、相同内容：返回首次受理结果，不重复执行；先检查去重，再检查容量。
- 相同键、不同内容：返回 IDEMPOTENCY_CONFLICT。
- token 恢复不使用 client_request_id，通过 token 的原子消费避免重复恢复；受理失败不消费 token。

去重能防止接口重复受理，不保证网页提交等外部副作用严格“恰好一次”。无法判断某个动作是否已经发生时，应核实页面或服务端结果；仍无法确定则返回 EXECUTION_STATE_UNKNOWN，不盲目重做。

### 11.3 保留与恢复边界

当前执行端运行期间保留任务结果、会话、待恢复 token 和去重记录，重复读取不能删除结果。关闭浏览器、执行器重启后的记录保留不在首期保证范围内。

任务、业务上下文、token 和去重记录保存在扩展 / 执行器，不能仅保存在 Node 或某条 WebSocket 的回调中。连接消失不释放尚在执行任务的全局名额，也不删除已受理任务。Node 重启只影响该对话的连接；其他对话连接继续有效。

同一 sidecar 运行期间，宿主保留 client_session_id 和代数。Node 重建后以新端口、新实例及更高代数重新引导，已知 task_id 可在执行端验证原归属后继续 wait。没有已确认 task_id 的丢失响应仍不能重做。重建接入属于宿主恢复流程，不假定当前 MCP 池已经实现自动重启。

sidecar、扩展或执行器重启后的持久化恢复不在首期保证范围内。宿主若失去可信 client_session_id 映射，不得从模型历史中自行认领任务；执行端若失去记录则返回明确错误。重新建连不能代替对尚在进行的网页动作核实状态，也不能把历史缓存当成最新执行结果。

## 12 异常与断线处理

| 场景 | 处理方式 |
|---|---|
| 扩展未连接 | 可按配置唤起浏览器；仍不可用则返回连接错误，业务未提交 |
| 扩展已连接、执行器未就绪 | 返回 AGENT_NOT_READY，附具体原因 |
| 动态端口无法绑定 | 返回本实例启动错误，不抢占其他实例端口、不扫描后连接陌生服务 |
| 引导描述过期、错误 Profile 或伪造签名 | 拒绝建连；需要时通过可信宿主重新引导，不执行任务 |
| Node MCP 崩溃或 stdio 中断 | 仅该对话连接失效；宿主重建 Node 后重新引导，再等待已知任务，不重提 start/continue |
| 单条 WebSocket 中断 | 清理该连接等待项；其他对话不受影响，任务和全局执行名额留在执行端 |
| Node 实例认证失效 | 停止该地址重试，由可信宿主重新接入，不能由模型补写身份或密钥 |
| sidecar 重启 | 回收旧 Node，新对话重新引导；首期不把历史任务 ID 直接恢复成可访问授权 |
| wait 中途断线、已知 task_id | 在本次调用超时预算内尝试恢复连接后等待原任务；超过预算则保留 task_id 并结束当前等待 |
| start / continue 响应丢失 | 若无法确认本次新任务标识，不自动重提，不用旧 task_id 猜测新执行结果 |
| 离线期间任务完成 | 在记录仍存在时，通过同一 task_id 的 wait 取回结果 |
| 重连或切换实例代数 | 只替换同一 client_session_id 的连接，拒绝旧代数接回；迟到响应不得误配，业务 task_id 不变 |
| 任务或会话记录丢失 | 返回 TASK_NOT_FOUND / CONTEXT_EXPIRED，不隐式重建 |
| token 重复、失效或归属错误 | 拒绝恢复，不产生第二次执行 |
| 执行总超时 | 停止后续动作；能确认停止则 TIMEOUT，否则 EXECUTION_STATE_UNKNOWN |
| 结果缺字段或版本不兼容 | 适配层报告协议错误，不按自然语言猜测状态 |

未受理的业务拒绝使用 JSON-RPC error，业务码位于 error.data.code；已受理任务的执行失败使用 kind=failed。浏览器返回的 error.code、message、retryable 在 MCP 封装时保留。

浏览器业务错误包括 AGENT_NOT_READY、BUSY、CONTEXT_EXPIRED、TASK_NOT_FOUND、INVALID_RESUME_TOKEN、INVALID_STATE、IDEMPOTENCY_CONFLICT、FORBIDDEN、TIMEOUT、EXECUTION_FAILED、EXECUTION_STATE_UNKNOWN。Node 对连接、认证和协议校验错误标明来源，不冒充浏览器执行结果。

## 13 安全、日志与可观测性

MCP 使用父子进程 stdio 管道；每个 Node 的引导页和扩展 WebSocket 只监听 127.0.0.1 动态端口。校验 HTTP Host、引导页来源及扩展 Origin，并验证签名与认证 proof，不能依赖本机地址或宽松 CORS 代替认证。扩展只连接通过配对校验的精确地址，不接受普通网页提供的任意 WebSocket 目标。

配对密钥留在宿主受控存储与扩展存储中；Node 只得到派生的 instance_key。重启后改变实例和代数，旧密钥不能认证新实例。打开适配器只允许已绑定浏览器和 Profile，不向模型暴露任意 URL 代理、密钥或 shell 启动入口。其他 MCP、Bash 和 Skill 脚本不应获得 browser-agent 的实例密钥。

任务执行遵守现有权限体系。需要登录、验证码、授权或用户操作时通过 needs_user_input 交回对话，不绕过浏览器安全约束。网页内容按外部数据处理，不能自行授权新任务、读其他对话或修改宿主设置。

日志记录 client_session_id、mcp_instance_id、代数、连接 ID、RPC ID、任务 ID、方法、结果 kind、错误码和耗时。Node 日志只写 stderr，stdout 不混入端口提示或日志。密钥、签名连接描述、proof、reconnect_token、resume_token 和 Cookie 不落日志；完整用户文本及页面内容不作为默认日志字段。

首期观测指标包含：Node 启动及端口绑定失败、异常退出、stdio 协议错误、引导与认证成功率、各实例连接在线率、受理及 wait 耗时、任务完成率、BUSY 次数、断线恢复与未知执行状态次数。耗时统计分开计算“等待窗口”和“整个任务执行时长”。

## 14 项目内的实现落点

遵守 [架构总览](../ARCHITECTURE.md) 和 [app_server / platform 边界](../app-server-boundary.md)。以下新增路径为建议位置：

| 位置 | 设计内容 |
|---|---|
| `apps/mcp-runtime/browser-agent-entry.mjs` 及同目录专用模块，拟新增 | Node stdio MCP、三工具 Schema、动态监听器、连接引导页、认证、WebSocket RPC、结果转换与日志；按职责拆分文件 |
| 现有 `apps/mcp-runtime/` 与构建配置 | 将 Node 入口及依赖随包分发，注册 stdio 配置，复用随包 Node 路径解析 |
| 现有 `platform/mcp/` 与 desktop profile 集成 | 配对配置、启动检查、实例密钥派生、对话 / 实例身份及专用子进程环境注入 |
| 现有 `app_server/mcp/` 与相应 ports | 复用会话级 MCP 池及 stdio 生命周期，补充可信上下文和打开能力接入；不反向 import platform |
| 现有 `apps/src/main/` 及宿主打开适配器 | 校验本实例签名引导地址，在已绑定浏览器 / Profile 打开页面；浏览器不归入 MCP 回收的进程树 |
| 浏览器扩展 / 执行器 | 多连接认证、实例代数替换、稳定任务归属、页面范围、全局执行容量及结果保存 |
| 内置 Skill 配置目录 | 新增浏览器 Agent 流程规则并明确与既有 browser Skill 的路由关系 |

MCP 协议适配和扩展连接管理落在各 Node，任务与全局资源管理落在扩展 / 执行器。Python 不挂载浏览器业务转发端点，不引入共享 Browser Bridge、全局 MCP 池或第二个 Python 服务。浏览器专有连接逻辑不进入 SDK core 或业务 Agent 包。

宿主打开适配器接收固定的“打开本实例连接页”控制操作，参数为签名连接描述，校验当前会话、实例代数和 loopback 地址后打开目标浏览器。实现沿用宿主控制通道；该动作不是模型工具，也不接收浏览器业务方法、任务内容或结果。

## 15 实施顺序与验收

| 阶段 | 实现内容 | 完成条件 |
|---|---|---|
| 连接与业务闭环 | 动态端口、签名引导、配对认证、保活和三业务方法 | 两个 Node 可同时连接同一扩展，分别完成任务和等待 |
| MCP 与对话闭环 | stdio 入口与打包、会话身份与代数、工具封装、超时、Skill 路由 | 复用会话级池，主 Agent 提交后持续等待，下一轮可恢复上下文 |
| 异常与运行验证 | 多连接归属、去重、全局 BUSY、断线 / Node 重建、唤起和进程回收 | 无重复受理、无响应串线、无跨对话操作、无遗留子进程或误关浏览器 |

必须覆盖以下场景：

1. 单步任务 start → pending → wait → complete_text，内容及来源完整。
2. wait 接近 240 秒仍可正常返回，主 Agent 当前轮不提前结束，UI 与心跳持续工作。
3. token 恢复与无 token 的会话澄清都可执行；token 不重复生效。
4. complete_text 后用同一会话继续，仅传新增来源仍保留上下文。
5. 并发提交返回 BUSY，去重和 token 校验不因容量检查而错误重复受理。
6. 长任务期间切断连接并恢复，用原 task_id 获取结果；旧连接响应不会串入新调用。
7. 提交响应丢失时不重提；执行结果无法确认时明确提示，重启不自动重做网页操作。
8. 未授权连接、跨对话 ID、错误版本和畸形结果被拒绝，且不泄露凭证。
9. 浏览器未打开时按配置唤起；错误 Profile、扩展缺失或未就绪时能准确报告。
10. 主 Agent 停止等待时不误报浏览器任务已取消。
11. 通过随包 Node 和 browser-agent-entry.mjs 建立 stdio 连接；不依赖系统安装 Node，stdout 无日志污染。
12. 两个宿主对话分别启动 Node、占用不同动态端口，并通过引导连接同一扩展；相同 rpc_id 不串线，新增连接不踢掉另一对话。
13. 两个连接及扩展自身同时提交时，全局只受理一个实际执行任务；跨对话 task_id、会话和 token 被拒绝。
14. 单个 Node 崩溃不影响其他连接；同一对话以新端口和更高代数接回后可等待已知任务，旧代数不能重新接入。
15. 连接描述伪造、过期、重放、地址篡改及首次认证响应丢失均得到明确处理；引导页不泄露密钥，不传业务结果。
16. 关闭对话只清理其 Node、监听器和连接，浏览器与其他对话保持；失联旧端口的后台重连有上限。
17. 应用退出时回收全部 MCP 子进程；远端 / cloud 会话不错误启动本机专用 browser-agent。

## 16 后续扩展方向

现有三个业务方法可继续作为稳定入口。后续按实际需求增加多实例路由、受控并行、显式取消、持久化恢复和文件产物交付，不要求首期预先实现完整事件系统。

网页端接入时可沿用“云端 Agent → 网页转发 → 扩展 → 浏览器 Agent”的路径，复用相同业务字段与 kind。网页与扩展需要独立的来源校验和身份绑定；云端服务不能把服务器上的 127.0.0.1 当成用户电脑。该路径不经过桌面会话的 Node stdio MCP，作为独立入口后续实现，并纳入同一执行容量与归属校验。
