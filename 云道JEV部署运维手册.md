# JEV（d3-flash / System One）云道部署与运维手册

> 本文档记录 2026-12-08 一次完整的"云道 JEV 服务重建"过程：根因定位、镜像重打包、桶上传与部署验证。
> 供团队了解云道上 Jev 服务如何部署、如何排障。工具脚本不入代码仓，仅保留在本文档所述的运维目录中。

## 一、服务架构总览

```
调用方(本地代码 DecisionJudge)
    │  POST https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevcloud
    │  (云网关鉴权: Authorization bearer / X-HW-APPKEY / X-HW-ID)
    ▼
云道容器 (qwen:3.5-9b-d3-ui-serving 镜像)
    │  sh /workspace/boot_d3.sh 启动
    ▼
d3_proxy (负载均衡, 对外端口 8000, 轮询+排队+429 保护)
    │  轮询 8 个后端
    ▼
d3_server ×8 (数据并行, 卡 0-7 → 内部端口 18100-18107)
    │  每卡独立加载 vllm-sr-d3-flash 9B 权重
    ▼
/v1/systemone  (System One 类型化判断: choice/noul/score, 支持文本+图片+视频)
```

**镜像不含权重**（云道限制镜像体积），权重与脚本启动时从 S3 桶按需拉取。

## 二、启动方式（云道标准操作）

```bash
sh /workspace/boot_d3.sh
```

启动链路（boot_d3.sh 内置三级兜底）：

1. 从 `bucket-4766/c00888970/serving_scripts/` 同步最新业务脚本（含 fla_shim）
2. `exec` 运行同步下来的 `run_d3.sh`
3. 同步失败时退回镜像内置副本：`/workspace/serving_scripts/run_d3.sh` → `/workspace/run_d3.sh`

`run_d3.sh` 环境变量（可覆盖，默认 8 卡）：

| 变量 | 默认 | 说明 |
|------|------|------|
| `D3_CARDS` | `0,1,2,3,4,5,6,7` | 使用的 NPU 卡号（每卡一个后端） |
| `D3_PORT` | `8000` | 对外端口 |
| `D3_INTERNAL_BASE` | `18100` | 后端端口基址（卡 i → 18100+i） |
| `D3_BATCH_SIZE` | `8` | 每卡批大小 |
| `D3_MAX_CONCURRENCY` | `256` | 在途+排队并发上限 |
| `D3_VERIFY` | `none` | 包校验模式 |

首次启动会自动下载 16G 权重（约 4 分钟），之后秒级启动（权重已落盘，`--incremental` 跳过）。

## 三、S3 桶内容（bucket-4766, region cn-north-9, 路径前缀 c00888970/）

| 内容 | 桶上路径 | 用途 |
|------|----------|------|
| 业务脚本+fla_shim | `serving_scripts/` | boot 时同步（token 已内置） |
| d3-flash 权重 | `vllm-sr-d3-flash/` | run_d3.sh 按需下载 |
| UI-Venus 权重 | `UI-Venus-2-9B/` | run_ui.sh 按需下载 |
| 镜像 tar (14.3G) | `image_export/qwen_3.5-9b-d3-ui-serving.tar` | docker load 用 |

CSB app token（写在脚本内）：`55ab366e-fef9-d0d4-9bfb-be0c5e47768a`（2026-12-08 更新，旧 token `9e0802cd-...` 已失效）。

**S3 代理注意**：乌兰一区分绿区/黄区两个文件代理：
- 绿区 `http://7.216.56.216:8080/csb-file-server`
- 黄区 `http://7.216.52.216:8080/csb-file-server`

`s3_downloader.py` 已改为**双网区自动探测**（先绿区后黄区，用 bucket-auth 探活），
无论推理环境落在哪个区都能拉到权重。

## 四、2026-12-08 修复的问题（云道间歇性 500）

### 现象

云道日志中 `/v1/systemone` 间歇性返回 500，错误无规律：

```
RuntimeError: The size of tensor a (2) must match the size of tensor b (1300) at non-singleton dimension 0
RuntimeError: Trying to create tensor with negative dimension -1536
ZeroDivisionError: integer division or modulo by zero
（与 200 成功请求交错出现）
```

### 根因

桶上此前分发的官方原版 `d3_runtime.py`（manifest hash `0d6ab3da`）在
`PromptEncoder.__call__` 中把 `[B,1,1,L]` **布尔注意力掩码**直接传给 NPU 的
flash-SDPA 算子 `aclnnFlashAttentionScore`。该算子不支持这种掩码形状，报错
`error code 561103 (unsupported atten_mask shape)`。由于 NPU 算子异步执行，
错误延迟爆发并**错位到后续无关请求**，才表现为上述五花八门的 tensor/除零错误。

在 237 上用"原版 runtime + 无 fla_shim"完整复现了该报错。

### 修复

237 上验证过的修复版 `d3_runtime.py`（hash `408c8635`）：把布尔掩码展开为
`[B,1,L,L]` **加性掩码**（`masked_fill(-inf)`）再传给 SDPA。随修复版一起的
`fla_shim`（gated-delta-rule NPU 内核垫片）提供约 16x 的线性注意力提速。

修复后验证：图片/文本/视频全模态、24 路并发图文混合 **0 错误**。

## 五、镜像构建（需要更新时）

镜像 `qwen:3.5-9b-d3-ui-serving`（基础镜像 `qwen:3.5-9b`）包含：

- `/workspace/`：boot_d3.sh / boot_ui.sh / run_d3.sh / run_ui.sh / d3_proxy.py / s3_downloader.py（双网区探测版）
- `/workspace/serving_scripts/`：脚本完整副本（S3 同步失败时的兜底）
- `/opt/tf5/`：transformers 等 Python 库（含 qwen3_5 模型支持，约 71MB）
- **不含权重**（体积与基础镜像同量级 15.2G）

构建与上传（在 237 上，工具见运维目录 `ops_jev_toolkit/`）：

```bash
# 1. 准备 staging 并构建（脚本会自动刷新 MODEL_MANIFEST.json 中 d3_runtime.py 的 hash）
bash /data/models/rebuild_image.sh [NEW_TOKEN]

# 2. 导出 tar
docker save -o /data/models/image_export/qwen_3.5-9b-d3-ui-serving.tar qwen:3.5-9b-d3-ui-serving

# 3. 上传到桶（注意：local 根目录名会被拼进 objectkey，目录名必须与桶上目录名一致）
cd /data/models/s3_script_yundao-master
python3.11 s3_uploader.py --bucket_name bucket-4766 --bucket_path c00888970/ \
  --region cn-north-9 --app_token <TOKEN> \
  --local_folder_absolute_path /path/to/image_export_dir --incremental
```

> **uploader 坑**：`objectkey = bucket_path + 本地根目录名 + 相对路径`。
> 上传目录的**名字本身**会拼进桶路径。想传到 `c00888970/serving_scripts/xxx`，
> 必须让本地目录名叫 `serving_scripts` 且 `--bucket_path c00888970/`（带尾斜杠）。
> 传错会变成 `serving_scripts/serving_scripts/xxx` 双层嵌套。

## 六、验证清单（部署后快速自检）

```bash
# 1. 网关连通（本地任意机器）
curl -s -X POST https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevcloud \
  -H "Content-Type: application/json" \
  -H "Authorization: bearer <token>" -H "X-HW-APPKEY: <key>" -H "X-HW-ID: <id>" \
  -d '{"model":"d3-flash","state":"ping","questions":{"q1":{"type":"noul","instructions":"ok"}}}'
# 期望: 200 + {"model":"d3-flash","answers":...}

# 2. 容器内健康
curl -s http://127.0.0.1:8000/health   # proxy 聚合健康

# 3. 8 后端就绪（日志出现 8 行）
#    d3 System One server: d3-flash on http://127.0.0.1:18100..18107/v1/systemone
```

启动期间（权重加载约 1 分钟/卡）请求会得到 502 `all backends failed`，属正常，等日志出现 8 个 server 行后即可。

## 七、常见问题

| 现象 | 原因 | 处理 |
|------|------|------|
| 502 `all backends failed` | 后端还在加载权重 | 等待日志出现 8 个 `System One server` 行 |
| S3 同步失败/token 报错 | app token 失效 | 找桶管理员换 token，更新脚本内 `app_token` |
| 间歇性 tensor shape 500 | 旧版 runtime（无 NPU 掩码补丁） | 用 2026-12-08 后的镜像/权重（本文档版本） |
| `ModuleNotFoundError: transformers.models.qwen3_5` | 镜像缺 `/opt/tf5` | 用 v4 及以后镜像 |
| 下载权重失败（推理环境） | S3 文件代理网区不符 | downloader 已双网区自动探测；仍失败查网络路由 |
