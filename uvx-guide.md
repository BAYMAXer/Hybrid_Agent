# gui-agent uvx 接入指南（外部使用方）

> 一条命令拉起 gui-agent，不需要 clone 仓库、不需要自己装 Python 依赖。
> 仅支持 Windows。
> **发布走网关**：`https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/`
> ——免鉴权、无版本号（自动升级）、双区可用、无需 CodeHub 凭证。
> 只需提供 `BAGENT_DECISION_APIKEY`（决策模型 token），其余全部内置。

## 1. 前置条件（一次性）

安装 uv（单文件工具，自带 Python 管理，不需要预装 Python）：

```powershell
pip install uv
# 或从 https://docs.astral.sh/uv/getting-started/installation/ 下载安装脚本
```

**设置系统级代理豁免（建议，手动测试前必做）**——MCP 配置里的 NO_PROXY
只对平台拉起的进程生效；手动在 PowerShell 里跑 uvx 时需要自己带上：

```powershell
[Environment]::SetEnvironmentVariable("NO_PROXY", "127.0.0.1,localhost,.huawei.com", "User")
[Environment]::SetEnvironmentVariable("no_proxy", "127.0.0.1,localhost,.huawei.com", "User")
# 设置后关掉 PowerShell 重开一个新窗口
```

**手动验证（可选，验证通过则 MCP 配置必然可用）**：

```powershell
uvx --system-certs --index "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/" gui-agent --version
# 预期输出：gui-agent 1.1.1
```

首次运行自动下载安装（约 1 分钟），之后走缓存秒级启动。
`--system-certs` 必须带：发布域名用公司自签证书，需要系统证书库。

## 2. 模型凭证配置（一次性）

**使用方只需要提供一个值**：`BAGENT_DECISION_APIKEY`（你们自己的决策模型 token）。
端点、模型名、grounding/Jev 云网关凭证、日志上报**全部已内置**，无需配置。

两种方式任选其一：

**方式 A：MCP 配置的 env 字段**（stdio 模式推荐，不用建任何文件）：

```json
"env": {
  "NO_PROXY": "127.0.0.1,localhost",
  "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
  "BAGENT_DECISION_MODEL": "common",
  "BAGENT_DECISION_APIKEY": "你们的token"
}
```

**方式 B：settings 文件**（常驻 HTTP 模式必须用这种方式）：
向 gui-agent 团队索取 `packaging/settings.external.json`，填上
`BAGENT_DECISION_APIKEY`，保存为 `%LOCALAPPDATA%\GuiAgent\settings.json`。

注意：`env` 方式只对 stdio 模式生效；常驻 HTTP 服务的凭证必须写在
settings.json 或服务启动环境里。

## 3. MCP 接入（两种形态）

### 3.1 stdio（单客户端，最简配置——最终形态）

走网关发布索引：免鉴权、无版本号、双区同 URL。**用户只需填
`BAGENT_DECISION_APIKEY`，纯配置即可连接**：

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
        "BAGENT_DECISION_APIKEY": "你们的token"
      }
    }
  }
}
```

要点：
- `--system-certs` 必须保留（发布域名是公司自签证书）
- `--index` 无版本号：发新版用户**自动升级**，无需改配置
- 需要锁版本时改用 `--from` 直连具体 whl：
  `https://knowledge-a-net.his.huawei.com/GUIAgent/release/download/gui_agent-1.1.1-py3-none-any.whl`

**注意：stdio 模式每个客户端拉起一个独立进程，多个客户端同时连会争抢
同一个 Chrome profile 和浏览器端口（9333）。多客户端场景请用 3.2。**

**注意：stdio 实例与同机的常驻服务共享同一个数据目录（`%LOCALAPPDATA%\GuiAgent`），
包括并发 worker 槽位（端口 9500/9501）。两者不要同时跑任务**——要么用常驻服务，
要么用 stdio 实例；确需并存时，给 stdio 实例在 env 里配独立的
`GUI_AGENT_HOME`（代价：Chrome 登录态需重新 SSO 一次）。

### 3.2 常驻 HTTP（多客户端推荐）

起一个常驻服务，所有客户端连同一个 HTTP 端点：

```powershell
uvx --system-certs --index "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/" gui-agent --serve --port 8791
```

客户端配置：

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

客户端环境必须有 `NO_PROXY=127.0.0.1,localhost`（否则公司代理劫持本地请求）。

## 4. 版本升级

**默认无需操作**：`--index` 每次解析最新版，发新版自动生效。
如需强制刷新：`uv cache clean gui-agent` 后重跑。
锁版本场景见 3.1 的 `--from` 直连形态。

## 5. 常见问题

| 现象 | 处理 |
|---|---|
| 首次启动慢（约 1 分钟） | 正常：下载安装包+依赖；之后有缓存 |
| `invalid peer certificate` | `--system-certs` 参数缺失（公司自签证书需系统证书库） |
| `模型配置未就绪` | 缺 BAGENT_DECISION_APIKEY，见第 2 节 |
| MCP 初始化超时/504 | 客户端缺 `NO_PROXY`，见 3.1 的完整写法 |
| **浏览器能开网页，但 uvx 拉取失败** | **命令行代理劫持**：浏览器走 PAC 对内网直连，uvx 走 HTTP_PROXY 被公司代理拦。`NO_PROXY` 必须含 `.huawei.com`（见 3.1）——外部实测踩过 |
| 想离线安装 / 无网机器 | 找 gui-agent 团队拿 whl 文件，`--from` 指向本地文件路径 |
| 端口 9333/8791 被占 | 已有实例在跑；stdio 多客户端冲突见 3.1 注意事项 |
| 非 Windows 机器装上跑不了 | 仅支持 Windows（浏览器 CDP + 桌面操作依赖 win32） |

## 6. 与子仓接入方式的差别

| | 子仓（旧） | uvx（新） |
|---|---|---|
| 源码 | clone 进你们的仓库 | 不进你们的仓库（uv 缓存里有一份） |
| 依赖 | 自己 pip install，环境易漂移 | uv 自动隔离环境，每次一致 |
| 版本 | 锁 commit，手动 bump | 索引自动最新（或 --from 锁版本） |
| 升级 | 拉代码 + 重新装依赖 | 自动（发新版即生效） |
