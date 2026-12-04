# gui-agent uvx 接入指南（外部使用方）

> 一条命令拉起 gui-agent，不需要 clone 仓库、不需要自己装 Python 依赖。
> 版本用 git tag 锁定（当前 `v1.0.0`）。仅支持 Windows。

## 1. 前置条件（一次性）

安装 uv（单文件工具，自带 Python 管理，不需要预装 Python）：

```powershell
pip install uv
# 或从 https://docs.astral.sh/uv/getting-started/installation/ 下载安装脚本
```

验证：

```powershell
uvx --from "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.0.0" gui-agent --version
# 预期输出：gui-agent 1.0.0
```

首次运行会自动 clone + 构建 + 安装依赖（约 1-2 分钟），之后走缓存秒级启动。

## 2. 模型凭证配置（一次性）

gui-agent 从 `%LOCALAPPDATA%\GuiAgent\settings.json` 读模型端点配置。

**使用方只需要填一个值**：`BAGENT_DECISION_APIKEY`（你们自己的决策模型 token）。

流程：

1. 向 gui-agent 团队索取配置文件（`packaging/settings.external.json`——
   端点和云网关凭证已由 gui-agent 团队填好）
2. 在收到的文件里填上你们的 `BAGENT_DECISION_APIKEY`
3. 保存为 `%LOCALAPPDATA%\GuiAgent\settings.json`

也可以不建文件，把凭证直接写进 MCP 配置的 `env` 字段（stdio 模式下
环境变量优先于 settings 文件）：

```json
"env": {
  "NO_PROXY": "127.0.0.1,localhost",
  "BAGENT_DECISION_APIKEY": "你们的token",
  "BAGENT_CLOUD_AUTHORIZATION": "gui-agent团队提供的云网关凭证",
  "BAGENT_CLOUD_HW_APPKEY": "同上",
  "BAGENT_CLOUD_HW_ID": "同上"
}
```

注意：`env` 方式只对 stdio 模式生效；常驻 HTTP 服务的凭证必须写在
settings.json 或服务启动环境里。

## 3. MCP 接入（两种形态）

### 3.1 stdio（单客户端，最简配置）

在你们 agent 的 MCP 配置里：

```json
{
  "mcpServers": {
    "gui-agent": {
      "command": "uvx",
      "args": [
        "--from", "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.0.0",
        "gui-agent", "--stdio"
      ],
      "env": {
        "NO_PROXY": "127.0.0.1,localhost"
      }
    }
  }
}
```

**注意：stdio 模式每个客户端拉起一个独立进程，多个客户端同时连会争抢
同一个 Chrome profile 和浏览器端口（9333）。多客户端场景请用 3.2。**

**注意：stdio 实例与同机的常驻服务共享同一个数据目录（`%LOCALAPPDATA%\GuiAgent`），
包括并发 worker 槽位（端口 9500/9501）。两者不要同时跑任务**——要么用常驻服务，
要么用 stdio 实例；确需并存时，给 stdio 实例在 env 里配独立的
`GUI_AGENT_HOME`（代价：Chrome 登录态需重新 SSO 一次）。

### 3.2 常驻 HTTP（多客户端推荐）

起一个常驻服务，所有客户端连同一个 HTTP 端点：

```powershell
uvx --from "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.0.0" gui-agent --serve --port 8791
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

改配置里的 tag 即可，例如 `@v1.0.0` → `@v1.1.0`。**不要用分支名**
（`@dev_exe` 是浮动引用，每次可能解析到新代码，行为不可控）。

## 5. 常见问题

| 现象 | 处理 |
|---|---|
| 首次启动慢（1-2 分钟） | 正常：clone + 构建 + 装依赖；之后有缓存 |
| `模型配置未就绪` | settings.json 缺 BAGENT_*，见第 2 节 |
| MCP 初始化超时/504 | 客户端缺 `NO_PROXY=127.0.0.1,localhost` |
| 端口 9333/8791 被占 | 已有实例在跑；stdio 多客户端冲突见 3.1 注意事项 |
| 非 Windows 机器装上跑不了 | 仅支持 Windows（浏览器 CDP + 桌面操作依赖 win32） |

## 6. 与子仓接入方式的差别

| | 子仓（旧） | uvx（新） |
|---|---|---|
| 源码 | clone 进你们的仓库 | 不进你们的仓库（uv 缓存里有一份） |
| 依赖 | 自己 pip install，环境易漂移 | uv 自动隔离环境，每次一致 |
| 版本 | 锁 commit，手动 bump | 锁 tag，改一个字符串 |
| 升级 | 拉代码 + 重新装依赖 | 改 tag，uv 自动处理 |
