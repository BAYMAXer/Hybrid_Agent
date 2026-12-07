# gui-agent uvx 接入指南（外部使用方）

> 一条命令拉起 gui-agent，不需要 clone 仓库、不需要自己装 Python 依赖。
> 版本用 git tag 锁定（当前 `v1.1.1`）。仅支持 Windows。
> **按所在区选仓库地址**：黄区用户用 `codehub-y.huawei.com/r30040076/...`，
> 绿区用户用 `codehub-g.huawei.com/g00943168/...`（见 3.1）。
> 仓库为内部公开：**任何员工账号可读**（无需申请仓库成员）；
> CodeHub 凭证直接内嵌在仓地址里（见 3.1），**纯配置即可连接**。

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
# 黄区用户（凭证内嵌 URL 形式，与 MCP 配置一致）
uvx --from "git+https://工号:密码@codehub-y.huawei.com/r30040076/GTSLLM_gui_agent.git@v1.1.1" gui-agent --version
# 预期输出：gui-agent 1.1.1
```

首次运行会自动 clone + 构建 + 安装依赖（约 1-2 分钟），之后走缓存秒级启动。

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

### 3.1 stdio（单客户端，最简配置）

**按所在区选仓库地址**（只差仓地址一行，其余完全一样）。
CodeHub 凭证内嵌在仓地址里（`工号:密码@`），**纯配置即可连接**——
无需手动命令、无需凭证弹窗。密码含特殊字符需 URL 编码
（`@`→`%40`、`:`→`%3A`、`#`→`%23`）；建议用 CodeHub 访问令牌代替登录密码：

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--python", "3.12.10",
        "--from", "git+https://你的CodeHub工号:你的CodeHub密码@codehub-y.huawei.com/r30040076/GTSLLM_gui_agent.git@v1.1.1",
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

> **绿区用户**把仓地址换成：
> `git+https://你的CodeHub工号:你的CodeHub密码@codehub-g.huawei.com/g00943168/GTSLLM_gui_agent.git@v1.1.1`

**注意：stdio 模式每个客户端拉起一个独立进程，多个客户端同时连会争抢
同一个 Chrome profile 和浏览器端口（9333）。多客户端场景请用 3.2。**

**注意：stdio 实例与同机的常驻服务共享同一个数据目录（`%LOCALAPPDATA%\GuiAgent`），
包括并发 worker 槽位（端口 9500/9501）。两者不要同时跑任务**——要么用常驻服务，
要么用 stdio 实例；确需并存时，给 stdio 实例在 env 里配独立的
`GUI_AGENT_HOME`（代价：Chrome 登录态需重新 SSO 一次）。

### 3.2 常驻 HTTP（多客户端推荐）

起一个常驻服务，所有客户端连同一个 HTTP 端点：

```powershell
uvx --python 3.12.10 --from "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.1.1" gui-agent --serve --port 8791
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

改配置里的 tag 即可，例如 `@v1.1.1` → `@v1.2.0`。**不要用分支名**
（`@dev_exe` 是浮动引用，每次可能解析到新代码，行为不可控）。

## 5. 常见问题

| 现象 | 处理 |
|---|---|
| 首次启动慢（1-2 分钟） | 正常：clone + 构建 + 装依赖；之后有缓存 |
| `模型配置未就绪` | 缺 BAGENT_DECISION_APIKEY，见第 2 节 |
| MCP 初始化超时/504 | 客户端缺 `NO_PROXY`，见 3.1 的完整写法 |
| **浏览器能开 GitLab 网页，但 uvx 拉取失败** | **命令行代理劫持**：浏览器走 PAC 对内网直连，git/uvx 走 HTTP_PROXY 被公司代理拦。`NO_PROXY` 必须包含仓库主机 IP（见 3.1）——外部实测踩过 |
| git 相关报错 / 机器没有 git | 装 git，或改用 wheel 文件方式：`--from` 指向本地 `.whl` 文件（绕开 git，见分发说明） |
| 各机器 Python 版本参差 | 配置里的 `--python 3.12.10` 已固定，uv 自动准备该版本 |
| `--python` 报下载失败（Failed to download python-build-standalone） | 该行需要访问 GitHub 下载 Python 构建，部分内网机器被拦。删掉 `--python 3.12.10` 这行即可——uvx 会用系统 Python（需 ≥3.11） |
| 端口 9333/8791 被占 | 已有实例在跑；stdio 多客户端冲突见 3.1 注意事项 |
| 非 Windows 机器装上跑不了 | 仅支持 Windows（浏览器 CDP + 桌面操作依赖 win32） |

## 6. 与子仓接入方式的差别

| | 子仓（旧） | uvx（新） |
|---|---|---|
| 源码 | clone 进你们的仓库 | 不进你们的仓库（uv 缓存里有一份） |
| 依赖 | 自己 pip install，环境易漂移 | uv 自动隔离环境，每次一致 |
| 版本 | 锁 commit，手动 bump | 锁 tag，改一个字符串 |
| 升级 | 拉代码 + 重新装依赖 | 改 tag，uv 自动处理 |
