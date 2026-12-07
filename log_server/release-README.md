# 发布服务（148:8003 /release）使用说明

## 架构

```
开发机                          148（通用区）                    用户（黄/绿区）
─────────                      ──────────────                   ─────────────
uv build                       POST /api/v1/release/upload      uvx --index <URL> gui-agent
（30 秒）          ───────►    （X-Log-Token 认证）              （无版本号，永远最新）
                                                               └─ 依赖从默认 PyPI 源解析
```

- **代码源不变**：开发/打 tag 仍在 8005 通用区 GitLab
- **制品分发走 148:8003**：网关发布出去，用户无需 git、无需 CodeHub 凭证
- **黄绿区 CodeHub 退化为备份**（可选保留同步）

## 发版流程（一条命令）

```powershell
# 1. 构建 wheel
uv build
# 2. 上传（PowerShell）
$token = "bb04152fb8a42e9aec97a5d099740b986384425f4599379e"
$whl = (Get-ChildItem dist\*.whl | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
Invoke-RestMethod -Method Post -Uri "http://10.170.31.148:8003/api/v1/release/upload?filename=$(Split-Path $whl -Leaf)" -Headers @{"X-Log-Token"=$token} -InFile $whl
```

## 用户侧 uvx（经网关后的最终形态）

**MCP 配置（等网关路由配好后）**：

```json
{
  "mcpServers": {
    "gui-agent": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--index", "https://apigw-dgg-b0.huawei.com/api/GUIAgent/release/index/",
        "gui-agent", "--stdio"
      ],
      "env": {
        "no_proxy": "127.0.0.1,localhost,.huawei.com",
        "NO_PROXY": "127.0.0.1,localhost,.huawei.com",
        "BAGENT_DECISION_APIKEY": "你们的token"
      }
    }
  }
}
```

**要点**：
- `--index` 指到网关路由的索引路径——**无版本号，每次自动拉最新**（uv 缓存按内容校验）
- 依赖（openai/playwright 等）从公司默认 PyPI 源解析，不走本索引
- `BAGENT_DECISION_URL/MODEL` 已内置默认值，可不配
- 用户 URL 不含 git、不含凭证、不含版本号

## 服务端 API（148:8003，已在运行 v2.1.0）

| 端点 | 方法 | 认证 | 说明 |
|---|---|---|---|
| `/api/v1/release/upload?filename=x.whl` | POST | X-Log-Token | 上传制品（≤200MB，wheel/zip） |
| `/api/v1/release/index/` | GET | 无 | PEP 503 索引（uv 自动解析最新） |
| `/api/v1/release/index/gui-agent/` | GET | 无 | 按项目名过滤的索引（非 gui-agent 404，依赖回退默认源） |
| `/api/v1/release/download/<file>` | GET/HEAD | 无 | 下载制品（uv 要求 HEAD 支持） |
| `/api/v1/release/list` | GET | 无 | 制品清单（JSON） |
| `/api/v1/release/latest` | GET | 无 | 最新制品信息（JSON） |

## 网关配置（需要你做的）

在 apimall 网关上为 `GUIAgent` API 增加路由（与现有 ingest/images 同模式，
路径改写 `/api/GUIAgent/release/xxx` → 后端 `/api/v1/release/xxx`）：

| 网关路径 | 后端（10.170.31.148:8003） | 认证 |
|---|---|---|
| `GET  /api/GUIAgent/release/index/` | `/api/v1/release/index/` | 网关侧可选 |
| `GET  /api/GUIAgent/release/index/<name>/` | `/api/v1/release/index/<name>/` | 同上 |
| `GET  /api/GUIAgent/release/download/<file>` | `/api/v1/release/download/<file>` | 同上 |
| `POST /api/GUIAgent/release/upload` | `/api/v1/release/upload` | 建议保留网关鉴权（现有 X-Log-Token 机制照传） |

配好后验证：
```powershell
uvx --index "https://apigw-dgg-b0.huawei.com/api/GUIAgent/release/index/" gui-agent --version
# 预期：gui-agent 1.1.1
```

## 测试与部署

- 本地全链路测试：`python log_server/test_release_local.py`（上传→HEAD→下载→uvx 版本化 URL→uvx 索引解析，五步全过）
- 部署到 148：`python log_server/deploy_release.py`（上传服务文件→重启 systemd→健康检查→传 wheel→索引/下载验证）
