# 新电脑部署指南

> 目标：把项目拷到一台新的内网 Windows 电脑后，10 分钟内让 Agent 通过 MCP 操控该机的 Chrome 扩展，走完 `start → wait → complete` 全链路。

## 你需要拷贝什么

把整个项目目录（两层结构保持不变）拷到新电脑任意盘符，例如 `D:\MCP_SERVER_SF\`：

```
D:\MCP_SERVER_SF\
├── browser-agent-0.15.76-flat\    ← Chrome 扩展（含全部修复，勿拆散）
├── browser-agent-mcp\             ← MCP 桥服务（零 npm 依赖）
└── deploy-new-pc.py               ← 本部署脚本
```

不随代码走、新机器自己解决的东西：

| 依赖 | 说明 |
|---|---|
| Node ≥ 18 | MCP 桥运行时；装了 GTS 的话其自带 Node 也行（脚本会自动找） |
| Python ≥ 3.10 | 项目日志组件（native-host）需要；任务派发的硬依赖 |
| Chrome | 任意近两年版本（扩展要求 ≥ 116） |
| w3.huawei.com 登录态 | 默认办公机都已登录；Cookie 在浏览器 Profile 里，未登录的机器需手动登录一次 |
| 模型服务可达 | 默认端点硬编码在 `model-client.js`（Qwen/UI-Venus/systemone 内网地址），新机器须在同一内网 |

## 部署两步

### 第 1 步：跑部署脚本

```bat
cd /d D:\MCP_SERVER_SF
python deploy-new-pc.py
```

脚本自动完成（详见脚本内注释）：

1. **环境检查** — Node / Python 版本；并校验扩展声明的桥端口是否包含 17902（防止两侧端口漂移）
2. **清理旧冲突** — 杀旧 `bagent_daemon`、删 `BrowserAgentBridge` 计划任务（它们会抢 17902 端口，是"插件连不上"的头号原因）
3. **注册项目日志组件** — 自动识别扩展 ID 并写注册表
4. **拉起 17902 持有实例** — 带 `BROWSER_AGENT_EXT_DIR` 指向本机扩展目录（修掉硬编码路径）
5. **链路自检** — 等插件连入，`health` 显示 `plugin_connected: true` 即就绪
6. **自动配置 GTS** — 把 browser-agent 段直接写进 GTS 的 `mcp_config.json`（先备份；只动 browser-agent 段，其他工具配置原样保留）。**重启 GTS 后 Agent 即可调用**
7. **打印配置片段** — GTS 之外的客户端（DSH / Claude / Cursor）手动复制用

### 第 2 步：Chrome 收尾（Chrome 安全模型限制，脚本代劳不了）

1. `chrome://extensions` → 右上角开 **开发者模式**
2. **加载已解压的扩展程序** → 选 `browser-agent-0.15.76-flat` 目录（脚本会自动查找 `browser-agent*` 里带 `manifest.json` 的最新目录，改版本号也能用）
3. **完全重启 Chrome**（native-host 注册表只在启动时读）

> 扩展加载后，其侧栏「设置」里三个模型角色默认已指向内网端点（decision=Qwen3.6-27B、grounding=UI-Venus-2-9B、verification=systemone），同内网免配置、免 API key。建议点一次「测试连接」确认可达。

之后就可以下任务了：

```
Agent → start_browser_flow("打开会议AI听，导出...") → wait_browser_flow(...) → complete_text
```

## 验证

```bat
:: 1) 桥健康（plugin_connected 应为 true）
curl http://127.0.0.1:17902/health

:: 2) 跑一个真实小任务（零依赖，直接跑）
node browser-agent-mcp\send-task.mjs "打开百度首页，告诉我页面上有哪些新闻标题"
```

## 常见问题

| 症状 | 原因与处理 |
|---|---|
| `插件未连接（已尝试自动打开浏览器仍无连接）` | ① 扩展没加载/没启用；② 17902 被旧 daemon 占了（重跑 `deploy-new-pc.py` 第 2 步会清理）；③ Chrome 没重启（native-host 未生效） |
| 任务报 `PROJECT_LOG_UNAVAILABLE` | native-host 没注册成功：重跑 `native-host\setup.py`，然后**完全重启 Chrome** |
| 模型调用报 `transport_error` | 新机器不在内网 / 模型服务不可达；在扩展侧栏「设置」里点「测试连接」排查 |
| `wait` 被 MCP 客户端超时打断 | 客户端 `timeout`/`toolCallTimeoutMs` 必须 > 240000（wait 最长窗口 240s） |
| 双实例抢端口 | 不用手动处理：新实例会自动请求旧实例退出（takeover 机制），只对同类生效，不会误杀别的进程 |
| 改了扩展代码不生效 | 调 MCP 工具 `browser_reload_extension` 远程重载，或去 `chrome://extensions` 手动刷新 |
| 插件连到了 17903（测试端口） | 扩展会依次尝试 `17902 → 17903`：17902 没进程时才回落到 17903。正式机器上只要 `deploy-new-pc.py` 拉起了持有实例就会走 17902 |
| 换了 Node 安装位置 | 脚本按 PATH → Program Files → Program Files(x86) → LocalAppData → GTS 内置顺序自动找，找不到才会报错 |

## 两份代码的对应关系

| 目录 | 角色 | 改动要点 |
|---|---|---|
| `browser-agent-0.15.76-flat` | Chrome 扩展：规划、执行、核验 | 今天加了 `reloadExtension` 动作、截图视口抖动重试 |
| `browser-agent-mcp` | stdio MCP 桥：Agent ↔ 扩展 | 今天加了 resume 自愈；`EXT_DIR` 可用 `BROWSER_AGENT_EXT_DIR` 环境变量覆盖 |

## 重要提醒

- **不要在新机器跑 `一键安装.bat` / `setup_all.py`**——它会装旧 daemon 并注册开机自启，与 MCP 桥抢 17902 端口。部署请一律用 `deploy-new-pc.py`。
- 持有实例（17902）由脚本拉起、常驻最小化窗口；GTS/DSH 重连时会自动无缝接管，属正常设计，无需干预。
