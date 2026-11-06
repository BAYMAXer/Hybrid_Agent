# -*- coding: utf-8 -*-
"""make-delivery.py — 组装客户交付包（CRX + MCP 桥 + 技能 + 部署脚本）

交付包 = 客户拿到即可用的最小集合，不含扩展源码树：

  browser-agent-delivery-<版本>/
  ├── browser-agent-<版本>.crx   Chrome 扩展（固定 ID cmipmgkpmmdgipefgnhjcjgihblipfhg，
  │                              由仓库根 browser-agent-flat.crx-key.pem 唯一钉死）
  ├── browser-agent-mcp/         MCP 桥（零 npm 依赖；17902 上同时托管 CRX 分发路由）
  ├── native-host/               原生消息组件（扩展项目日志落盘的硬依赖）
  ├── browser-web-tasks/         DSH 技能（deploy 第 6 步装进 ~/.dsh/skills/）
  ├── deploy-new-pc.py           一键部署（含注册表策略装机，自动识别交付包布局）
  └── README.md                  客户使用说明

客户机上只需：python deploy-new-pc.py → UAC 点「是」→ 完全重启 Chrome → 扩展自动出现。

用法：
  python make-delivery.py            # 组装到 delivery/browser-agent-delivery-<版本>/
  python make-delivery.py --zip      # 同时压一个 .zip（发客户用）
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.join(HERE, "browser-agent-flat")
MCP_DIR = os.path.join(HERE, "browser-agent-mcp")
DIST_DIR = os.path.join(HERE, "dist")
OUT_ROOT = os.path.join(HERE, "delivery")
FIXED_EXT_ID = "cmipmgkpmmdgipefgnhjcjgihblipfhg"


def die(msg):
    print(f"[X] {msg}")
    sys.exit(1)


def read_version() -> str:
    with open(os.path.join(EXT_DIR, "manifest.json"), "r", encoding="utf-8") as f:
        return json.load(f)["version"]


def build_crx() -> str:
    """确保 dist/ 里有最新 CRX（现场重打包，防止交付旧版本），返回版本号最大的那个。"""
    r = subprocess.run([sys.executable, os.path.join(HERE, "package-crx.py")], timeout=300)
    if r.returncode != 0:
        die("package-crx.py 打包失败——交付中止（看上面输出）")
    best, best_key = None, None
    for n in os.listdir(DIST_DIR):
        m = re.match(r"^browser-agent-([\d.]+)\.crx$", n)
        if not m:
            continue
        key = [int(x) for x in m.group(1).split(".")]
        if best_key is None or key > best_key:
            best, best_key = n, key
    if not best:
        die("打包成功但 dist/ 里没有 .crx——不应发生")
    return os.path.join(DIST_DIR, best)


def copy_clean(src, dst, ignore=()):
    """复制目录，剔除忽略项（__pycache__ 等本地产物）。"""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*ignore),
                    dirs_exist_ok=True)


README_TEMPLATE = """# Browser Agent 交付包（v{version}）

网页操作助手：把「打开某网站做某事」交给真实 Chrome 里的扩展执行（模型决策 + 原生输入 + 独立核查）。

## 包内容

| 内容 | 作用 |
|---|---|
| `browser-agent-{version}.crx` | Chrome 扩展（扩展 ID 固定：`{ext_id}`，升级不换 ID） |
| `browser-agent-mcp/` | MCP 桥：Agent(GTS/DSH/Claude/Cursor) ↔ 扩展；并在 17902 托管 CRX 分发 |
| `native-host/` | 原生消息组件：任务过程/结果/截图落盘留证（扩展的硬依赖） |
| `browser-web-tasks/` | DSH 技能：让 DSH 的 Agent 知道何时、如何调用浏览器任务 |
| `deploy-new-pc.py` | 一键部署 + 自检 |

## 部署（新机器）

**第一步：填模型凭证**（唯一要填的东西）——打开 `browser-agent-mcp\mcp.json`，
把 `env` 里五个空值按网关发放的值填上：

- `BAGENT_DECISION_HW_APPKEY` / `BAGENT_DECISION_HW_ID`：决策网关（`X-HW-APPKEY` / `X-HW-ID`）
- `BAGENT_CLOUD_AUTHORIZATION`（含 `bearer ` 前缀）/ `BAGENT_CLOUD_HW_APPKEY` / `BAGENT_CLOUD_HW_ID`：云网关

扩展内不保存任何模型地址与凭证，全部从这里走；不填则任务会明确报「MCP 模型未就绪」。

**第二步：一键部署**：

```bat
cd /d <本包解压目录>
python deploy-new-pc.py
```

脚本自动完成：环境检查 → 注册 native-host → 拉起 17902 桥（带模型配置）→ **注册表策略装机（弹一次 UAC，点「是」）** → 清理旧版扩展缓存（浏览器需完全退出）→ 安装 DSH 技能 → 链路自检 → 配置 GTS → 打印其他客户端配置片段。

之后**完全重启 Chrome**——扩展自动出现（策略装机，免商店、免拖拽、免开发者模式），侧栏「外部命令桥」显示 **MCP 模型已就绪** 即全链路打通。

前置条件：Python ≥ 3.10、Node ≥ 18（或装了 GTS 用其自带 Node）、Chrome ≥ 116、内网模型网关可达。

## 策略装机不可用时（UAC 被拒 / 被公司管控清除）

`chrome://extensions` → 开发者模式 → 把包根的 `browser-agent-{version}.crx` 拖进页面。
被浏览器拦截拖装时：重跑 `deploy-new-pc.py`（幂等）或联系管理员在
`ExtensionInstallForcelist` 策略里放行本扩展。

## 升级（确定性更新，不赌浏览器的 5 小时更新周期）

拿新版本交付包覆盖本目录 → **完全退出浏览器** → `python deploy-new-pc.py`
（脚本会把旧版扩展的文件与注册记录一起清掉）→ 打开浏览器：策略装机发现
扩展缺失，立刻从本机桥拉**最新版** CRX 全新安装。已是最新版时脚本自动跳过。
扩展 ID 恒为 `{ext_id}`，native-host 与各客户端配置无需任何改动。

## 常见问题

| 症状 | 处理 |
|---|---|
| 重启后扩展没出现 | `chrome://policy` 查 `ExtensionInstallForcelist` 是否含 `{ext_id}`；重跑 deploy；再不行拖 CRX |
| `插件未连接` | 确认 Chrome 完全重启过、17902 桥在跑（`curl http://127.0.0.1:17902/health`） |
| 任务报 `PROJECT_LOG_UNAVAILABLE` | 重跑 `deploy-new-pc.py`（重注册 native-host）并完全重启 Chrome |
| 模型调用 `transport_error` | 本机不在内网 / 模型服务不可达；扩展侧栏「设置」里点「测试连接」排查 |
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", action="store_true", help="同时压一个 .zip（发客户用）")
    args = ap.parse_args()

    if not os.path.isfile(os.path.join(EXT_DIR, "manifest.json")):
        die(f"未找到扩展源码 {EXT_DIR}（make-delivery 必须在仓库布局下运行）")
    version = read_version()
    print(f"== Browser Agent 交付包组装（v{version}）==")

    # 1) 最新 CRX（现场重打包，绝不交付旧产物）
    crx = build_crx()
    print(f"  CRX : {os.path.basename(crx)}")

    # 2) 组装目录
    name = f"browser-agent-delivery-{version}"
    out = os.path.join(OUT_ROOT, name)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    shutil.copyfile(crx, os.path.join(out, os.path.basename(crx)))
    os.makedirs(os.path.join(out, "browser-agent-mcp"))
    # 桥随包走四个文件：服务本体 + 模型代理（硬依赖，缺了桥起不来）+
    # mcp.json（客户填模型凭证的唯一入口）+ start-holder.bat；其余是开发期测试脚本
    for f in ("browser-agent-mcp.mjs", "model-proxy.mjs", "mcp.json",
              "send-task.mjs", "start-holder.bat", "README.md"):
        p = os.path.join(MCP_DIR, f)
        if os.path.isfile(p):
            shutil.copyfile(p, os.path.join(out, "browser-agent-mcp", f))
    copy_clean(os.path.join(EXT_DIR, "native-host"), os.path.join(out, "native-host"),
               ignore=("__pycache__",))
    copy_clean(os.path.join(HERE, ".dsh", "skills", "browser-web-tasks"),
               os.path.join(out, "browser-web-tasks"))
    shutil.copyfile(os.path.join(HERE, "deploy-new-pc.py"), os.path.join(out, "deploy-new-pc.py"))
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8") as f:
        f.write(README_TEMPLATE.format(version=version, ext_id=FIXED_EXT_ID))

    # 3) 可选 zip
    zip_path = None
    if args.zip:
        zip_path = shutil.make_archive(os.path.join(OUT_ROOT, name), "zip",
                                       root_dir=OUT_ROOT, base_dir=name)

    print()
    print(f"[OK] 交付包 : {out}")
    if zip_path:
        print(f"[OK] ZIP    : {zip_path}（{os.path.getsize(zip_path) / 1024 / 1024:.1f} MB）")
    print()
    print("客户机使用：解压 → python deploy-new-pc.py → UAC 点「是」→ 完全重启 Chrome")
    print(f"扩展 ID 恒定：{FIXED_EXT_ID}（升级只换 CRX，配置永不动）")


if __name__ == "__main__":
    main()
