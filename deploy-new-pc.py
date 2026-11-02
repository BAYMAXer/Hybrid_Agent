# -*- coding: utf-8 -*-
"""deploy-new-pc.py — Browser Agent 项目 一键部署/自检脚本（新电脑专用）

把整个项目目录拷到新电脑后，在项目根目录跑这一个脚本，它会：
  1. 环境检查        Node >= 18、Python >= 3.10
  2. 清理旧冲突      杀掉旧 bagent_daemon、删 BrowserAgentBridge 计划任务（防抢 17902）
  3. 注册 native-host 项目日志组件（自动识别扩展 ID + 写注册表）
  4. 拉起 17902 持有实例（stdin 常开，插件随时可连）
  5. 端到端自检       health → 期望插件连上（需要 Chrome 已加载扩展）
  6. 自动配置 GTS    把 browser-agent 段写进 GTS 的 mcp_config.json（备份后合并）
  7. 打印 MCP 配置片段（GTS 之外的客户端：DSH / Claude / Cursor 手动复制用）

必须在 Chrome 里手动做的两步（脚本代劳不了，Chrome 安全模型限制）：
  A. chrome://extensions → 开发者模式 → 加载已解压的扩展程序 → 选 browser-agent-0.15.76-flat
  B. 完全重启 Chrome（native-host 注册表只在启动时读）

用法：
  python deploy-new-pc.py            # 完整部署 + 自检
  python deploy-new-pc.py --check    # 只做环境检查 + 链路自检（不动任何配置）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE_DIR_NAME = "native-host"
MCP_DIR = os.path.join(HERE, "browser-agent-mcp")
MCP_SCRIPT = os.path.join(MCP_DIR, "browser-agent-mcp.mjs")
WS_PORT = 17902


def resolve_ext_dir() -> str:
    """扩展目录名带版本号（browser-agent-0.15.76-flat）：换版本后不该让部署脚本失效。"""
    exact = os.path.join(HERE, "browser-agent-0.15.76-flat")
    if os.path.isfile(os.path.join(exact, "manifest.json")):
        return exact
    try:
        cands = [os.path.join(HERE, n) for n in os.listdir(HERE) if n.startswith("browser-agent")]
        cands = [c for c in cands if os.path.isfile(os.path.join(c, "manifest.json"))]
    except OSError:
        cands = []
    return sorted(cands)[-1] if cands else exact


EXT_DIR = resolve_ext_dir()
NATIVE_DIR = os.path.join(EXT_DIR, NATIVE_DIR_NAME)

ok = lambda t: print(f"  [OK] {t}")
warn = lambda t: print(f"  [!!] {t}")
step = lambda t: print(f"\n== {t} ==")


# ---------------------------------------------------------------- utilities
def find_node() -> str | None:
    """按 PATH → 常见安装位置 → GTS 自带 Node 的顺序找 node.exe。"""
    n = shutil.which("node")
    if n:
        return n
    candidates = [
        os.path.expandvars(r"%ProgramFiles%\nodejs\node.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\nodejs\node.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\nodejs\node.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\GTS-Network-Agent\resources\node_runtime\node.exe"),
        r"D:\node-v21.7.1-win-x64\node.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def http_json(url: str, timeout: float = 2.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def run(cmd, **kw) -> subprocess.CompletedProcess:
    """子进程输出可能是 GBK/UTF-16/UTF-8 混杂（wmic/netstat/python 各不相同）：
    用 errors=replace 永不解码崩溃；我们只匹配 ASCII 关键字，替换字符无影响。"""
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="gbk", errors="replace",
                          shell=isinstance(cmd, str), **kw)


# ---------------------------------------------------------------- steps
def find_chrome() -> str | None:
    """Chrome 可能是系统安装、32 位安装或当前用户安装，逐个试。"""
    for c in (
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ):
        if os.path.isfile(c):
            return c
    return None


def bridge_ports() -> list[int]:
    """读扩展里声明的桥端口，确保部署的 17902 在候选列表里（防止两边端口漂移）。"""
    path = os.path.join(EXT_DIR, "command-bridge.js")
    try:
        with open(path, "r", encoding="utf-8") as f:
            m = re.search(r"BRIDGE_WS_PORTS=\[([0-9,\s]+)\]", f.read())
        if m:
            return [int(x) for x in m.group(1).split(",") if x.strip()]
    except OSError:
        pass
    return []


def step_env(node_needed=True) -> str | None:
    step("1/7 环境检查")
    if sys.version_info >= (3, 10):
        ok(f"Python {sys.version.split()[0]}")
    else:
        warn(f"Python {sys.version.split()[0]} 偏旧（建议 3.10+，native-host 需要）")
    if not os.path.isfile(MCP_SCRIPT):
        warn(f"未找到 MCP 脚本 {MCP_SCRIPT} —— 请确认拷贝了完整项目目录")
        sys.exit(1)
    if not os.path.isfile(os.path.join(EXT_DIR, "manifest.json")):
        warn(f"未找到扩展目录 {EXT_DIR}")
        sys.exit(1)
    node = None
    if node_needed:
        node = find_node()
        if node:
            r = run([node, "--version"])
            ver = r.stdout.strip()
            ok(f"Node {ver}  ({node})")
            try:
                major = int(ver.lstrip("v").split(".")[0])
                if major < 18:
                    warn(f"Node 主版本 {major} < 18，部分脚本可能无法运行，建议升级")
            except ValueError:
                pass
        else:
            warn("未找到 Node（>=18）。装 Node 或 GTS 后重跑本脚本。")
    ports = bridge_ports()
    if not ports:
        warn("未能从 command-bridge.js 读到 BRIDGE_WS_PORTS——扩展与脚本的端口可能不一致")
    elif WS_PORT not in ports:
        warn(f"扩展候选端口 {ports} 不含 {WS_PORT}，插件将连不上本脚本拉起的桥")
    else:
        ok(f"扩展桥端口 {ports}（与本脚本的 {WS_PORT} 一致）")
    if not os.path.isfile(os.path.join(NATIVE_DIR, "project_logs_host.bat")):
        warn(f"缺少 native-host 启动器 {os.path.join(NATIVE_DIR, 'project_logs_host.bat')}")
    return node


def step_clean_legacy():
    step("2/7 清理旧冲突（旧 daemon 会抢 17902 端口）")
    # 杀占用 17901/17902 的 bagent_daemon / ws_relay（不动 browser-agent-mcp 自己人）
    r = run("netstat -ano | findstr \":17901 :17902\" | findstr LISTENING")
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[3] != "LISTENING":
            continue
        port, pid = parts[1].rsplit(":", 1)[1], parts[4]
        # 用 PowerShell 查进程命令行（wmic 在 Win11 已弃用）；失败则保守跳过
        r2 = run(f'powershell -NoProfile -Command "(Get-CimInstance Win32_Process -Filter \'ProcessId={pid}\').CommandLine"', timeout=10)
        cmd = (r2.stdout or "") + (r2.stderr or "")
        if "bagent_daemon" in cmd or "ws_relay" in cmd:
            run(f"taskkill /PID {pid} /F")
            ok(f"杀掉旧进程 PID {pid}（端口 {port}，{cmd.strip().splitlines()[-1][:60] if cmd.strip() else '?'}）")
        elif "browser-agent-mcp" in cmd:
            ok(f"端口 {port} 上已是 browser-agent-mcp（PID {pid}），保留")
        else:
            warn(f"端口 {port} 被未知进程 PID {pid} 占用，请自行确认是否需要关闭")
    # 删除旧 daemon 的开机自启计划任务
    r = run("schtasks /Query /TN BrowserAgentBridge")
    if r.returncode == 0:
        run("schtasks /Delete /TN BrowserAgentBridge /F")
        ok("已删除计划任务 BrowserAgentBridge（旧 daemon 登录自启）")
    else:
        ok("无旧 daemon 计划任务")


def find_extension_id() -> str | None:
    """从 Chrome/Edge Secure Preferences 按「插件目录绝对路径」反查扩展 ID（非交互）。"""
    target = os.path.abspath(EXT_DIR).lower().replace("/", "\\").rstrip("\\")
    local = os.environ.get("LOCALAPPDATA", "")
    for browser in ("Google/Chrome", "Microsoft/Edge"):
        ud = os.path.join(local, browser, "User Data")
        if not os.path.isdir(ud):
            continue
        for name in os.listdir(ud):
            if name != "Default" and not name.startswith("Profile"):
                continue
            pref = os.path.join(ud, name, "Secure Preferences")
            if not os.path.isfile(pref):
                continue
            try:
                with open(pref, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            for eid, cfg in (data.get("extensions", {}).get("settings", {}) or {}).items():
                path = cfg.get("path")
                if isinstance(path, str) and path.lower().replace("/", "\\").rstrip("\\") == target:
                    return eid
    return None


def step_native_host():
    step("3/7 注册项目日志组件（任务派发的硬依赖）")
    native_manifest = os.path.join(NATIVE_DIR, "com.yaero.project_logs.json")
    # 1) 自动识别扩展 ID（扁平布局：manifest.json 与 native-host 平级，setup.py 找不到，这里内联实现）
    ext_id = find_extension_id()
    if ext_id:
        ok(f"已识别扩展 ID：{ext_id}")
    else:
        warn("未识别到扩展 ID——请先在 Chrome 里加载扩展（手动步骤 A），再重跑本脚本")
    # 2) 写 native-host 清单（path 用本机绝对路径；allowed_origins 绑定本机扩展 ID）
    try:
        with open(native_manifest, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        manifest["path"] = os.path.join(NATIVE_DIR, "project_logs_host.bat")
        if ext_id:
            manifest["allowed_origins"] = [f"chrome-extension://{ext_id}/"]
        with open(native_manifest, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        ok(f"已更新 {os.path.basename(native_manifest)}（path + allowed_origins）")
    except Exception as e:
        warn(f"写 native-host 清单失败：{e}")
        return
    # 3) 日志目录配置（新机器用户 Documents）
    try:
        logroot = os.path.join(os.path.expanduser("~"), "Documents", "browser-agent-logs")
        with open(os.path.join(NATIVE_DIR, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"logRoot": logroot}, f, ensure_ascii=False, indent=2)
        ok(f"日志目录 → {logroot}")
    except Exception as e:
        warn(f"写 config.json 失败：{e}")
    # 4) 注册表（Chrome + Edge）
    reg_cmds = [
        r"HKCU\Software\Google\Chrome\NativeMessagingHosts\com.yaero.project_logs",
        r"HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.yaero.project_logs",
    ]
    codes = [run(f'reg add "{k}" /ve /t REG_SZ /d "{native_manifest}" /f').returncode for k in reg_cmds]
    if all(c == 0 for c in codes):
        ok("已写入注册表（Chrome / Edge）——首次需完全重启浏览器生效")
    else:
        warn("注册表写入失败——请手动跑 native-host\\register.bat")


def step_holder(node: str):
    step("4/7 拉起 17902 持有实例")
    # 已有健康实例就不重复拉
    try:
        h = http_json(f"http://127.0.0.1:{WS_PORT}/health")
        if h.get("name") == "browser-agent":
            ok(f"已有实例在跑（PID {h.get('pid')}），不重复拉起")
            return
    except Exception:
        pass
    if port_listening(WS_PORT):
        warn("17902 被非同类进程占用且无 health 接口——请先处理（脚本第 2 步会尝试清理）")
    ext_dir = EXT_DIR.replace("\\", "/")
    # cmd start 让它拥有独立控制台：stdin 不会 EOF，父进程退出不影响它
    run(f'cmd /c start "" /min cmd /c "set BAGENT_WS_PORT={WS_PORT}&& set BROWSER_AGENT_EXT_DIR={ext_dir}&& '
        f'"{node}" "{MCP_SCRIPT}" 2> "{os.path.join(MCP_DIR, "holder.log")}"')
    for _ in range(15):
        time.sleep(1)
        try:
            h = http_json(f"http://127.0.0.1:{WS_PORT}/health")
            if h.get("name") == "browser-agent":
                ok(f"持有实例已启动（PID {h.get('pid')}），监听 127.0.0.1:{WS_PORT}")
                with open(os.path.join(MCP_DIR, "holder.pid"), "w") as f:
                    f.write(str(h.get("pid")))
                return
        except Exception:
            pass
    warn("持有实例未就绪——看 holder.log；也可以先继续，GTS/DSH 拉起时会自动接管端口")


def step_verify():
    step("5/7 链路自检（最多等 90s）")
    deadline = time.time() + 90
    probed = False
    while time.time() < deadline:
        try:
            h = http_json(f"http://127.0.0.1:{WS_PORT}/health")
            if h.get("plugin_connected"):
                ok("插件已连接 ✔  整条链路就绪：MCP(17902) ← WS ← Chrome 扩展")
                return True
        except Exception:
            pass
        if not probed:
            # 插件 SW 可能休眠：启动一次 Chrome 空白页触发扩展重连（服务端 30s 内也会自动拉起）
            probed = True
            chrome = find_chrome()
            if chrome:
                run(f'cmd /c start "" "{chrome}" about:blank')
                print("  （已打开 Chrome 空白页唤醒扩展；若首次使用请先完成扩展加载步骤 A）")
            else:
                warn("未找到 chrome.exe——请手动打开 Chrome 唤醒扩展")
        time.sleep(3)
    warn("插件未连上。请确认：① Chrome 已按 README 步骤 A 加载扩展并重启；② 扩展详情页里无错误")
    return False


def step_configure_gts(node: str):
    step("6/7 自动配置 GTS 的 MCP 注册（browser-agent 段写入 mcp_config.json）")
    # GTS 配置是「每台机器各自一份」的用户数据，不随代码走——这里自动补上
    cfg_path = os.path.expandvars(
        r"%APPDATA%\gts-network-agent-electron\sdk_config\.agent-sdk\mcp_config.json")
    if not os.path.isfile(cfg_path):
        warn(f"未找到 GTS 配置（{cfg_path}）——该机器可能没装 GTS；跳过，"
             "需要时按文末打印的片段手动加入")
        return False
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as e:
        warn(f"读取 GTS 配置失败：{e}")
        return False
    servers = cfg.setdefault("mcpServers", {})
    entry = {
        "type": "stdio",
        "command": node,
        "args": [MCP_SCRIPT.replace("\\", "/")],
        "env": {"BAGENT_WS_PORT": str(WS_PORT),
                "BROWSER_AGENT_EXT_DIR": EXT_DIR.replace("\\", "/")},
        "enabled": True,
        "timeout": 300000,
    }
    if servers.get("browser-agent") == entry:
        ok("GTS 配置已正确，无需改动")
        return True
    # 备份后写入/更新（只动 browser-agent 段，其他工具配置原样保留）
    bak = cfg_path + ".bak-browser-agent"
    shutil.copyfile(cfg_path, bak)
    servers["browser-agent"] = entry
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    ok(f"已写入 browser-agent 段（备份：{os.path.basename(bak)}）")
    ok("重启 GTS（或在其 MCP 设置里重连）后，Agent 即可用 start/wait_browser_flow")
    return True


def step_print_config(node: str):
    step("7/7 MCP 客户端配置（若上面的自动配置不适用，手动复制以下片段）")
    mcp_path = MCP_SCRIPT.replace("\\", "/")
    node_path = node.replace("\\", "/") if node else "node"
    print(f"""
── GTS（mcp_config.json 里 mcpServers 下加一段）────────────────────
{{
  "browser-agent": {{
    "type": "stdio",
    "command": "{node_path}",
    "args": ["{mcp_path}"],
    "env": {{ "BAGENT_WS_PORT": "{WS_PORT}", "BROWSER_AGENT_EXT_DIR": "{EXT_DIR.replace(chr(92), '/')}"}},
    "enabled": true,
    "timeout": 300000
  }}
}}

── DSH（~/.dsh/profiles/web/cordis.patch.yml 末尾追加）─────────────
- id: mcp-browser-agent
  name: "@deepseek-ai/dsh-mcp-client"
  config:
    transport: stdio
    serverName: browser-agent
    command: {node_path}
    args:
      - {mcp_path}
    env:
      BAGENT_WS_PORT: "{WS_PORT}"
      BROWSER_AGENT_EXT_DIR: "{EXT_DIR.replace(chr(92), '/')}"
    toolCallTimeoutMs: 300000

注意：timeout 必须 > 240s（wait_browser_flow 的最长等待窗口）。
""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查环境和链路，不改任何配置")
    args = ap.parse_args()

    print("Browser Agent 新机部署")
    print("=" * 46)
    node = step_env()
    if args.check:
        step_verify()
        return
    step_clean_legacy()
    step_native_host()
    step_holder(node or "node")
    plugin_ok = step_verify()
    step_configure_gts(node or "node")
    step_print_config(node or "node")
    print("\n" + "=" * 46)
    if plugin_ok:
        print("全部就绪。别忘了两个手动步骤（见 DEPLOY-NEW-PC.md）：")
        print("  A. chrome://extensions 加载扩展目录（若尚未做）")
        print("  B. 登录 w3.huawei.com")
    else:
        print("桥已就绪但插件未连——完成手动步骤 A（加载扩展）后重跑：")
        print("  python deploy-new-pc.py --check")


if __name__ == "__main__":
    main()
