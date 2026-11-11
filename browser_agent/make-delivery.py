# -*- coding: utf-8 -*-
"""make-delivery.py — 组装客户交付包（CRX + MCP 桥 + 技能 + 部署脚本）

交付包 = 客户拿到即可用的最小集合，不含扩展源码树：

  browser-agent-delivery-<版本>/
  ├── browser-agent-<版本>.crx   Chrome 扩展（固定 ID cmipmgkpmmdgipefgnhjcjgihblipfhg，
  │                              由仓库根 browser-agent-flat.crx-key.pem 唯一钉死）
  ├── browser-agent-mcp/         MCP 桥（零 npm 依赖；17902 上同时托管 CRX 分发路由）
  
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
import time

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


def _force_writable(func, path, _exc):
    """rmtree 失败时先去掉只读位再重试（Windows 上很常见）。"""
    try:
        os.chmod(path, 0o700)
        func(path)
    except OSError:
        pass


def remove_tree(path, attempts=3):
    """删除目录，对 Windows 文件占用做有限重试；仍被占用则抛 PermissionError。

    常见占用者：以该目录为工作目录的 native-host（Chrome 原生消息组件，
    project_logs_host.bat 会 cd 到此目录）、正在运行的 MCP 进程。
    """
    last = None
    for i in range(attempts):
        try:
            shutil.rmtree(path, onerror=_force_writable)
            return
        except PermissionError as e:  # WinError 32：另一个程序正在使用此文件
            last = e
            time.sleep(0.6 + 0.4 * i)
    raise last


README_TEMPLATE = """# Browser Agent 交付包（v{version}）

网页操作助手：把「打开某网站做某事」交给真实 Chrome 里的扩展执行（模型决策 + 原生输入 + 独立核查）。

## 包内容

| 内容 | 作用 |
|---|---|
| `browser-agent-{version}.crx` | Chrome 扩展（扩展 ID 固定：`{ext_id}`，升级不换 ID） |
| `browser-agent-mcp/` | MCP 桥：Agent(GTS/DSH/Claude/Cursor) ↔ 扩展；并在 17902 托管 CRX 分发 |

| `browser-web-tasks/` | DSH 技能：让 DSH 的 Agent 知道何时、如何调用浏览器任务 |
| `deploy-new-pc.py` | 一键部署 + 自检 |

## 部署（新机器）

**第一步：填模型凭证**（唯一要填的东西）——打开 `browser-agent-mcp\\mcp.json`，
把 `env` 里五个空值按网关发放的值填上：

- `BAGENT_DECISION_HW_APPKEY` / `BAGENT_DECISION_HW_ID`：决策网关（`X-HW-APPKEY` / `X-HW-ID`）
- `BAGENT_CLOUD_AUTHORIZATION`（含 `bearer ` 前缀）/ `BAGENT_CLOUD_HW_APPKEY` / `BAGENT_CLOUD_HW_ID`：云网关

扩展内不保存任何模型地址与凭证，全部从这里走；不填则任务会明确报「MCP 模型未就绪」。

**第二步：一键部署**：

```bat
cd /d <本包解压目录>
python deploy-new-pc.py
```

脚本自动完成：环境检查 → 拉起 17902 桥（带模型配置；项目日志由 MCP 进程直接落盘，无需 Python 组件）→ **注册表策略装机（弹一次 UAC，点「是」）** → 清理旧版扩展缓存（浏览器需完全退出）→ 安装 DSH 技能 → 链路自检 → 配置 GTS → 打印其他客户端配置片段。

之后**完全重启 Chrome**——扩展自动出现（策略装机，免商店、免拖拽、免开发者模式），侧栏底部提示 **MCP 模型已就绪** 即全链路打通（命令桥默认开启，设置里不再需要手动打开）。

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
| 日志显示「组件不可用，已自动关闭落盘」 | 任务不受影响；想要日志就重跑 `deploy-new-pc.py`（重注册 native-host）并完全重启 Chrome，再勾选落盘 |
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

    # 2) 组装目录：先写进临时目录，装完再替换旧包。
    #    这样"旧包正被占用"时只是替换失败，不会像直接 rmtree 那样把旧包删掉一半。
    name = f"browser-agent-delivery-{version}"
    out = os.path.join(OUT_ROOT, name)
    stage = out + ".building"
    if os.path.exists(stage):
        shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    shutil.copyfile(crx, os.path.join(stage, os.path.basename(crx)))
    os.makedirs(os.path.join(stage, "browser-agent-mcp"))
    # 桥随包走四个文件：服务本体 + 模型代理（硬依赖，缺了桥起不来）+
    # mcp.json（客户填模型凭证的唯一入口）+ start-holder.bat；其余是开发期测试脚本
    for f in ("browser-agent-mcp.mjs", "model-proxy.mjs", "log-store.mjs", "mcp.json",
              "send-task.mjs", "start-holder.bat", "README.md"):
        p = os.path.join(MCP_DIR, f)
        if os.path.isfile(p):
            shutil.copyfile(p, os.path.join(stage, "browser-agent-mcp", f))
    copy_clean(os.path.join(HERE, ".dsh", "skills", "browser-web-tasks"),
               os.path.join(stage, "browser-web-tasks"))
    shutil.copyfile(os.path.join(HERE, "deploy-new-pc.py"), os.path.join(stage, "deploy-new-pc.py"))
    with open(os.path.join(stage, "README.md"), "w", encoding="utf-8") as f:
        f.write(README_TEMPLATE.format(version=version, ext_id=FIXED_EXT_ID))

    # 替换旧包：旧目录被占用时明确报错并保留旧包，绝不留下半成品
    if os.path.exists(out):
        try:
            remove_tree(out)
        except PermissionError as e:
            shutil.rmtree(stage, ignore_errors=True)
            die(
                "交付目录被占用，无法替换：" + out + "\n"
                "  占用者在 99% 的情况下是正在运行的 native-host（Chrome/Edge 的原生消息组件，\n"
                "  project_logs_host.bat 会 cd 进 native-host 目录后常驻）或正在跑的 MCP 进程。\n"
                "  处理：完全退出 Chrome 和 Edge（不是只关窗口，要退出进程）后重跑；\n"
                "        或在任务管理器里结束 project_logs_host / python 后再重试。\n"
                "  旧包已保持原样，没有被破坏。原始错误：" + str(e)
            )
    os.replace(stage, out)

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
