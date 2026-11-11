# -*- coding: utf-8 -*-
"""Browser Agent 一键安装脚本。

双击运行（或 `python 一键安装.py`）自动完成：
  1. 检查 Python / 依赖（websockets）
  2. 配置项目日志原生组件（native-host：setup.py + 注册表）
  3. 注册命令桥守护进程为 Windows 计划任务（登录自启）并立即拉起
  4. 打开浏览器扩展管理页（加载插件需人工点两次：开发者模式 + 加载目录）
  5. 自检：等待插件连上桥（桥开关已改为默认开启、弹窗放行自动完成）

说明：Chrome 安全模型不允许脚本代替「加载扩展」与「允许权限」这两次点击；
除此之外的一切都由本脚本完成。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# 扁平布局：manifest.json 与本脚本同目录（加载扩展=选本目录），native-host 在旁边
PLUGIN_DIR = HERE if os.path.isfile(os.path.join(HERE, "manifest.json")) else os.path.join(os.path.dirname(HERE), "browser-agent")
NATIVE_DIR = os.path.join(os.path.dirname(PLUGIN_DIR), "native-host")
if not os.path.isdir(NATIVE_DIR):
    NATIVE_DIR = os.path.join(PLUGIN_DIR, "native-host")
HTTP = "http://127.0.0.1:17901"

ok = lambda t: print(f"  [OK] {t}")
warn = lambda t: print(f"  [!!] {t}")
step = lambda t: print(f"\n== {t} ==")


def http_json(path: str, payload: dict | None = None, timeout: float = 5.0):
    if payload is None:
        with urllib.request.urlopen(HTTP + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    req = urllib.request.Request(HTTP + path, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def step_python():
    step("1/5 检查 Python 与依赖")
    if sys.version_info < (3, 10):
        warn(f"Python {sys.version.split()[0]} 偏旧，建议 3.10+")
    else:
        ok(f"Python {sys.version.split()[0]}")
    try:
        import websockets  # noqa: F401
        ok("websockets 已安装")
    except ImportError:
        print("  正在安装 websockets …")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "websockets"], check=False)
        try:
            import websockets  # noqa: F401
            ok("websockets 安装成功")
        except ImportError:
            warn("websockets 安装失败，桥无法启动；请手动 pip install websockets")
            return False
    return True


def step_native_host():
    step("2/5 项目日志落盘（由 MCP 进程写入，无需 Python 组件）")
    print("  跳过 native-host：扩展把记录经 WebSocket 交给 MCP，由 MCP 直接写盘。")
    ok("日志目录 → " + os.path.join(os.path.expanduser("~"), "Documents", "browser-agent-logs"))
    return
    if not os.path.isdir(NATIVE_DIR):
        warn(f"未找到 {NATIVE_DIR}——若日志功能不需要可跳过")
        return
    marker = os.path.join(NATIVE_DIR, ".installed-by-oneclick")
    if os.path.exists(marker):
        ok("此前已配置过，跳过（删除 .installed-by-oneclick 可强制重跑）")
        return
    print("  运行 setup.py（写目录配置）…")
    r = subprocess.run([sys.executable, os.path.join(NATIVE_DIR, "setup.py")], cwd=NATIVE_DIR, capture_output=True, text=True)
    if r.returncode != 0:
        warn(f"setup.py 失败：{(r.stderr or r.stdout or '').strip()[:200]}")
        return
    print("  注册原生组件到 Chrome / Edge（注册表）…")
    r2 = subprocess.run([os.path.join(NATIVE_DIR, "register.bat")], cwd=NATIVE_DIR, capture_output=True, text=True,
                        shell=True)
    if r2.returncode != 0:
        warn("注册表写入失败（register.bat）")
        return
    open(marker, "w").close()
    ok("组件已注册；完全重启浏览器后生效（Chrome 只在启动时读注册表）")


def step_daemon():
    step("3/5 命令桥守护进程（登录自启 + 立即拉起）")
    # 已在运行则不重复起
    try:
        health = http_json("/health", timeout=2)
        if health.get("ok"):
            ok("守护进程已在运行")
    except Exception:
        subprocess.Popen([sys.executable, os.path.join(HERE, "bagent_daemon.py"),
                          "--port", "17901", "--ws-port", "17902"],
                         cwd=HERE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(1.5)
        try:
            http_json("/health", timeout=3)
            ok("守护进程已启动（17901 HTTP / 17902 WS）")
        except Exception:
            warn("守护进程启动失败，请手动检查")
            return
    # 计划任务自启
    tr = f'"{sys.executable}" "{os.path.join(HERE, "bagent_daemon.py")}" --port 17901 --ws-port 17902'
    r = subprocess.run(["schtasks", "/Create", "/SC", "ONLOGON", "/TN", "BrowserAgentBridge",
                        "/TR", tr, "/F"], capture_output=True, text=True)
    if r.returncode == 0:
        ok("已注册计划任务 BrowserAgentBridge（下次登录自动启动）")
    else:
        warn(f"计划任务注册失败（可能需要管理员权限，不影响本次使用）：{(r.stderr or '').strip()[:120]}")


def step_extension():
    step("4/5 插件加载（需要两次人工点击，Chrome 安全模型不允许脚本代劳）")
    if not os.path.isfile(os.path.join(PLUGIN_DIR, "manifest.json")):
        warn(f"未找到插件目录 {PLUGIN_DIR}")
        return
    print(f"  插件目录：{PLUGIN_DIR}")
    print("  即将打开 chrome://extensions，请手动做两件事：")
    print("    1) 打开右上角「开发者模式」")
    print("    2) 「加载已解压的扩展程序」→ 选择上面的目录")
    try:
        os.startfile("chrome://extensions")  # 默认浏览器若非 Chrome，请手动打开
    except Exception:
        warn("无法自动打开浏览器，请手动访问 chrome://extensions")
    input("  完成加载后按回车继续 …")
    ok("等待插件后台连接桥（插件桥开关已默认开启，弹窗放行将自动完成）")


def step_verify():
    step("5/5 自检")
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            h = http_json("/health", timeout=2)
            if h.get("plugin_connected"):
                ok("插件已连上命令桥")
                r = http_json("/api/ensure", payload={}, timeout=30)
                if r.get("ok"):
                    ok("引导完成（连接 + 锚定标签 + 弹窗放行）——外部调用已就绪！")
                else:
                    warn(f"引导未完成：{r.get('error')}")
                print("\n全部完成。测试：")
                print('  curl -X POST http://127.0.0.1:17901/api/start '
                      '-H "Content-Type: application/json" '
                      '-d "{\\"instruction\\":\\"打开百度\\",\\"scope\\":\\"background\\"}"')
                return
        except Exception:
            pass
        time.sleep(3)
    warn("60 秒内插件未连上桥：请确认扩展已加载、桥开关默认开启（重载插件后自动连）")


def main():
    print("Browser Agent 一键安装")
    print("=" * 46)
    if not step_python():
        return
    step_native_host()
    step_daemon()
    step_extension()
    step_verify()
    print("\n按回车退出 …")
    input()


if __name__ == "__main__":
    main()
