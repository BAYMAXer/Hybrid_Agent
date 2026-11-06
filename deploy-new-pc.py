# -*- coding: utf-8 -*-
"""deploy-new-pc.py — Browser Agent 项目 一键部署/自检脚本（新电脑专用）

支持两种目录布局，自动识别：
  * 仓库布局：完整源码树（browser-agent-flat/ + browser-agent-mcp/ + …）
  * 交付包布局：make-delivery.py 生成的客户包（CRX + browser-agent-mcp/ +
    native-host/ + browser-web-tasks/ + 本脚本），无扩展源码树

把目录拷到新电脑后，在根目录跑这一个脚本，它会：
  1. 环境检查        Node >= 18、Python >= 3.10
  2. 清理旧冲突      杀掉旧 bagent_daemon、删 BrowserAgentBridge 计划任务（防抢 17902）
  3. 注册 native-host 项目日志组件（扩展 ID 已固定，识别不到也用固定值）
  4. 拉起 17902 持有实例（stdin 常开，插件随时可连；同时托管 CRX 分发路由；
     mcp.json 里填了模型凭证时一并转发——扩展不连 GTS 也能用模型）
  5. 注册表策略装机   ExtensionInstallForcelist → 本机桥更新源（弹一次 UAC），
                     Chrome/Edge 重启后自动装上扩展——免商店、免拖拽、免开发者模式；
                      装着旧版/悬空扩展时自动关闭浏览器 → 清理 → 部署完自动重开
                      （已是最新版则完全不碰浏览器）
  6. 安装 DSH 技能   browser-web-tasks → ~/.dsh/skills/（热加载，新会话即生效）
  7. 端到端自检       health → 期望插件连上
  8. 自动配置 GTS    把 browser-agent 段写进 GTS 的 mcp_config.json（备份后合并；
                     模型调用信息 BAGENT_* 从 browser-agent-mcp/mcp.json 带入——
                     端点/凭证在扩展里不写死，唯一填写处就是那个 mcp.json）
  9. 打印 MCP 配置片段（GTS 之外的客户端：DSH / Claude / Cursor 手动复制用）

浏览器侧通常不用再做任何事：需要重启时脚本会自动关闭并重开浏览器。
若策略装机不可用（UAC 被拒/被公司管控清除），退路按布局而定：
  仓库布局：chrome://extensions → 开发者模式 → 加载已解压 → 选 browser-agent-flat
  交付包布局：chrome://extensions → 开发者模式 → 把包根的 .crx 拖进页面
  （manifest "key" 已钉死 ID，CRX/解压/策略三种安装方式同 ID，native-host 通吃）

用法：
  python deploy-new-pc.py            # 完整部署 + 自检
  python deploy-new-pc.py --check    # 只做环境检查 + 链路自检（不动任何配置）
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE_DIR_NAME = "native-host"
MCP_DIR = os.path.join(HERE, "browser-agent-mcp")
MCP_SCRIPT = os.path.join(MCP_DIR, "browser-agent-mcp.mjs")
WS_PORT = 17902
# 固定扩展 ID：manifest.json "key"（由仓库根 browser-agent-flat.crx-key.pem 派生）钉死，
# 解压加载与 CRX 安装一致；浏览器里识别不到时直接用它。
FIXED_EXT_ID = "cmipmgkpmmdgipefgnhjcjgihblipfhg"


def resolve_ext_dir() -> str | None:
    """扩展源码目录（browser-agent-flat）。交付包模式没有源码树（扩展以 CRX 提供）→ None。"""
    exact = os.path.join(HERE, "browser-agent-flat")
    if os.path.isfile(os.path.join(exact, "manifest.json")):
        return exact
    try:
        cands = [os.path.join(HERE, n) for n in os.listdir(HERE) if n.startswith("browser-agent")]
        cands = [c for c in cands if os.path.isfile(os.path.join(c, "manifest.json"))]
    except OSError:
        cands = []
    return sorted(cands)[-1] if cands else None


EXT_DIR = resolve_ext_dir()
# native-host 两种布局：仓库里在扩展树下；交付包里是包根的独立目录
NATIVE_DIR = (os.path.join(EXT_DIR, NATIVE_DIR_NAME) if EXT_DIR
              else os.path.join(HERE, NATIVE_DIR_NAME))

# 模型调用信息（三个模型角色的端点 + 网关鉴权）从外面传入，不在扩展里写死：
# 唯一填写处 = browser-agent-mcp/mcp.json 的 env（随包走，客户只改这一个文件）；
# deploy 把它写进 GTS 的 mcp_config.json，并转发给 17902 持有实例。
MODEL_ENV_KEYS = [
    "BAGENT_DECISION_URL", "BAGENT_DECISION_HW_APPKEY", "BAGENT_DECISION_HW_ID",
    "BAGENT_GROUNDING_URL", "BAGENT_VERIFICATION_URL",
    "BAGENT_CLOUD_AUTHORIZATION", "BAGENT_CLOUD_HW_APPKEY", "BAGENT_CLOUD_HW_ID",
]


def model_env() -> dict:
    """从 browser-agent-mcp/mcp.json 读 BAGENT_* 模型配置（缺文件/缺项 → 空串占位）。
    用 utf-8-sig：客户用记事本编辑 mcp.json 会存出带 BOM 的 UTF-8，裸 utf-8 解析会炸。"""
    values = {k: "" for k in MODEL_ENV_KEYS}
    try:
        with open(os.path.join(MCP_DIR, "mcp.json"), "r", encoding="utf-8-sig") as f:
            env = (json.load(f).get("mcpServers", {}).get("browser-agent", {}) or {}).get("env", {})
        for k in MODEL_ENV_KEYS:
            if isinstance(env.get(k), str):
                values[k] = env[k].strip()
    except Exception:
        pass
    return values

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


def detached_run(cmd: str):
    """启动即脱离的命令（cmd /c start …）专用。

    绝不能用 run() 的管道捕获：被拉起的进程（Chrome / 持有实例）会继承管道
    写端且长期不退出，communicate() 会永远阻塞（17:24 的卡死就是这样）。
    stdio 一律 DEVNULL，外层 cmd 退出即返回。"""
    subprocess.run(cmd, shell=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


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
    if not EXT_DIR:
        return [WS_PORT]  # 交付包模式：无源码可读；CRX 与桥同源构建，端口一致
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
    step("1/9 环境检查")
    if sys.version_info >= (3, 10):
        ok(f"Python {sys.version.split()[0]}")
    else:
        warn(f"Python {sys.version.split()[0]} 偏旧（建议 3.10+，native-host 需要）")
    if not os.path.isfile(MCP_SCRIPT):
        warn(f"未找到 MCP 脚本 {MCP_SCRIPT} —— 请确认拷贝了完整项目目录")
        sys.exit(1)
    if EXT_DIR:
        if not os.path.isfile(os.path.join(EXT_DIR, "manifest.json")):
            warn(f"未找到扩展目录 {EXT_DIR}")
            sys.exit(1)
    else:
        ok("交付包模式：扩展以 CRX 提供（源码树不随包走）")
        if latest_crx():
            ok(f"CRX 就位：{os.path.basename(latest_crx())}")
        else:
            warn("包里没有 browser-agent-<版本>.crx——策略装机将无法下载扩展")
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
    step("2/9 清理旧冲突（旧 daemon 会抢 17902 端口）")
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
    if not EXT_DIR:
        return None  # 交付包模式：扩展是 CRX 安装，无目录可匹配；调用方用固定 ID 兜底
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
    step("3/9 注册项目日志组件（任务派发的硬依赖）")
    native_manifest = os.path.join(NATIVE_DIR, "com.yaero.project_logs.json")
    # 1) 自动识别扩展 ID（识别不到就用固定值——manifest "key" 已把 ID 钉死，
    #    无论解压加载还是 CRX 安装都是同一个）
    ext_id = find_extension_id()
    if ext_id:
        ok(f"已识别扩展 ID：{ext_id}")
    else:
        ext_id = FIXED_EXT_ID
        ok(f"未识别到已加载扩展，使用固定扩展 ID：{ext_id}")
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
    step("4/9 拉起 17902 持有实例")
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
    ext_env = f"set BROWSER_AGENT_EXT_DIR={EXT_DIR.replace(chr(92), '/')}&& " if EXT_DIR else ""
    # 模型配置转发给持有实例：mcp.json 里填了凭证，扩展不连 GTS 也能用模型
    menv = model_env()
    model_env_str = "".join(f"set {k}={v}&& " for k, v in menv.items() if v)
    # cmd start 让它拥有独立控制台：stdin 不会 EOF，父进程退出不影响它
    # （必须 detached_run：管道捕获会被长期存活的持有进程堵死）
    detached_run(f'cmd /c start "" /min cmd /c "set BAGENT_WS_PORT={WS_PORT}&& {ext_env}{model_env_str}'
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


# ---------------------------------------------------------------- 策略装机
def latest_crx() -> str | None:
    """版本号最大的 browser-agent-<版本>.crx 完整路径（仓库在 dist/，交付包在包根；没有则 None）。"""
    best, best_key = None, None
    for d in (os.path.join(HERE, "dist"), HERE):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            m = re.match(r"^browser-agent-([\d.]+)\.crx$", n)
            if not m:
                continue
            key = tuple(int(x) for x in m.group(1).split("."))
            if best_key is None or key > best_key:
                best, best_key = os.path.join(d, n), key
    return best


BROWSERS = (("Chrome", "Google/Chrome", "chrome.exe"),
            ("Edge", "Microsoft/Edge", "msedge.exe"))


def _browser_running(exe: str) -> bool:
    try:
        out = run(f'tasklist /FI "IMAGENAME eq {exe}" /FO CSV /NH', timeout=15)
        return exe.lower() in (out.stdout or "").lower()
    except Exception:
        return True  # 拿不准就当它在跑（保守：不动扩展）


def _ver_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))) if v else None


def _profile_dirs(ud: str) -> list[str]:
    try:
        return [n for n in os.listdir(ud) if n == "Default" or n.startswith("Profile")]
    except OSError:
        return []


def _read_ext_entry(ud: str, name: str):
    """读某 profile 里本扩展的注册记录，返回 (完整prefs数据, 本扩展条目)；读不了返回 (None, None)。"""
    try:
        with open(os.path.join(ud, name, "Secure Preferences"), "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data, (data.get("extensions", {}).get("settings") or {}).get(FIXED_EXT_ID)
    except Exception:
        return None, None


def extension_state(latest_key) -> dict:
    """只读扫描各浏览器本扩展的状态（浏览器开着也能查）：
    current=最新且文件完好 / old=旧版 / dangling=记录在文件没了 / missing=没装过。"""
    local = os.environ.get("LOCALAPPDATA", "")
    out = {}
    for label, browser, exe in BROWSERS:
        ud = os.path.join(local, browser, "User Data")
        st = "missing"
        for name in _profile_dirs(ud):
            _, entry = _read_ext_entry(ud, name)
            has_files = os.path.isdir(os.path.join(ud, name, "Extensions", FIXED_EXT_ID))
            if entry is None and not has_files:
                continue  # 该 profile 没装过
            rec = _ver_key((entry or {}).get("manifest", {}).get("version")) if entry else None
            if entry is not None and not has_files:
                st = "dangling"
            elif entry is not None and rec and rec >= latest_key:
                st = "current"
            else:
                st = "old"  # 旧版记录，或只有孤儿文件
            break
        out[label] = st
    return out


def close_browsers(labels) -> list:
    """优雅关闭指定浏览器：先发关闭消息（Chrome/Edge 自己保存会话），后台残留
    进程等几秒后强杀。返回实际被关掉的 label（本来就没开的不算）。"""
    closed = []
    for label, browser, exe in BROWSERS:
        if label not in labels or not _browser_running(exe):
            continue
        run(f"taskkill /IM {exe} /T >nul 2>&1", timeout=60)
        for _ in range(12):
            if not _browser_running(exe):
                break
            time.sleep(1)
        if _browser_running(exe):  # 后台模式进程没有窗口，收不到关闭消息 → 强杀
            run(f"taskkill /F /IM {exe} /T >nul 2>&1", timeout=60)
            for _ in range(6):
                if not _browser_running(exe):
                    break
                time.sleep(1)
        if _browser_running(exe):
            warn(f"{label} 关不掉——跳过它本次的升级")
        else:
            closed.append(label)
            ok(f"{label} 已关闭")
    return closed


def reopen_browsers(closed):
    """部署收尾：把被我们关闭的浏览器重新打开（自检步骤已拉起的不重复开）。"""
    for label, browser, exe in BROWSERS:
        if label not in closed or _browser_running(exe):
            continue
        if label == "Chrome":
            path = find_chrome()
            if path:
                detached_run(f'cmd /c start "" "{path}"')
        else:
            detached_run('cmd /c start "" msedge')  # App Paths 注册表解析
        ok(f"{label} 已重新打开")


def auto_restart_browsers(newly_policied: set) -> list:
    """按需自动重启浏览器（部署完由 reopen_browsers 重开）：
    - old/dangling → 关掉后清理，重启必然全新安装最新版（确定性升级）
    - 策略刚写入且扩展未装 → 重启触发策略装机
    - current → 完全不碰（重复部署不打扰正在用的浏览器）
    返回实际被我们关闭的浏览器列表。"""
    latest = latest_crx()
    latest_key = _ver_key(re.search(r"browser-agent-([\d.]+)\.crx$", latest or "").group(1)) if latest else None
    if not latest_key:
        warn("没有可用 .crx——跳过扩展升级检查")
        return []
    states = extension_state(latest_key)
    reasons = {}
    for label, browser, exe in BROWSERS:
        st = states.get(label)
        if st == "old":
            reasons[label] = "装着旧版扩展，需升级到最新"
        elif st == "dangling":
            reasons[label] = "扩展记录悬空（文件缺失），需重装"
        elif st == "missing" and label in newly_policied:
            reasons[label] = "装机策略刚写入，重启后自动安装扩展"
    if not reasons:
        return []
    print("  部署需要重启以下浏览器（标签页会话自动恢复，未保存的网页内容请立即保存）：")
    for label, why in reasons.items():
        print(f"    - {label}：{why}")
    print("  3 秒后自动关闭……（Ctrl+C 可中止）")
    time.sleep(3)
    closed = close_browsers(list(reasons))
    clean_stale_extension()
    return closed


def clean_stale_extension():
    """旧版扩展「文件 + 注册记录」一起清，下次启动浏览器必然全新安装最新版。

    为什么这么干：策略装机只在扩展「缺失」时立即安装；已装旧版要等浏览器
    约 5 小时一轮的扩展更新周期，客户等不起。注意**只删文件不删记录会留下
    悬空扩展**——Chrome 启动只看 Secure Preferences 里的记录、不校验文件在
    不在，记录在就不重装，点扩展会报 ERR_FILE_NOT_FOUND。把记录一起清掉后，
    策略装机下次启动发现缺失 → 立刻从本机桥拉最新 CRX 全新安装（本机制已在
    临时 profile 实测：0.15.120 → 清理 → 重启 → 0.15.121 全新安装成功）。

    安全边界：只动本扩展自己的条目（其余条目有完整性校验，乱动会连累整个
    扩展配置）；配置记录读不出来就整个跳过该 profile（宁可不升级也不留悬空）；
    已是最新版不动（免得每次部署都重装）。浏览器在跑时不动（文件占用+配置
    会被写回）——auto_restart_browsers 会先把它关掉再走到这里。

    顺带检测残留的「解压加载」旧扩展（与策略安装同 ID 会冲突）——只能提示
    手动移除，脚本不代改。"""
    latest = latest_crx()
    latest_key = _ver_key(re.search(r"browser-agent-([\d.]+)\.crx$", latest or "").group(1)) if latest else None
    if not latest_key:
        warn("没有可用 .crx，跳过旧版扩展清理（清了也没新版可装）")
        return
    local = os.environ.get("LOCALAPPDATA", "")
    for label, browser, exe in BROWSERS:
        ud = os.path.join(local, browser, "User Data")
        if not os.path.isdir(ud):
            continue
        # 残留的解压加载项：提示手动移除（同 ID 会顶掉策略安装）
        for name in _profile_dirs(ud):
            try:
                with open(os.path.join(ud, name, "Secure Preferences"), "r", encoding="utf-8-sig") as f:
                    settings = (json.load(f).get("extensions", {}).get("settings") or {})
            except Exception:
                continue
            for cfg in settings.values():
                path = str(cfg.get("path") or "")
                if cfg.get("location") in (4, 10) and "browser-agent" in path.lower().replace("/", "\\"):
                    warn(f"{label} {name}：还挂着解压加载的旧扩展（{path}）——"
                         f"请到扩展管理页手动「移除」，否则会与策略安装的同 ID 扩展冲突")
        # 先只读扫一遍：确实有旧版/悬空才动手，已是最新版连「在运行」都不提（免噪音）
        work = []
        for name in _profile_dirs(ud):
            ext_dir = os.path.join(ud, name, "Extensions", FIXED_EXT_ID)
            pref = os.path.join(ud, name, "Secure Preferences")
            data, entry = _read_ext_entry(ud, name)
            if entry is None and not os.path.isdir(ext_dir):
                continue  # 这个 profile 从没装过
            if entry is not None and data is None:
                warn(f"{label} {name}：配置记录读不出来，跳过（避免清了文件留悬空扩展）")
                continue
            rec_key = _ver_key((entry or {}).get("manifest", {}).get("version"))
            if entry is not None and rec_key and rec_key >= latest_key and os.path.isdir(ext_dir):
                continue  # 已是最新版且文件完好
            work.append((name, ext_dir, pref, data, entry))
        if not work:
            ok(f"{label}：扩展已是最新版/未安装，无需清理")
            continue
        if _browser_running(exe):
            warn(f"{label} 正在运行且装着旧版扩展——本次未清理；重跑本脚本可自动关闭浏览器完成升级")
            continue
        acted = 0
        for name, ext_dir, pref, data, entry in work:
            try:
                if os.path.isdir(ext_dir):
                    shutil.rmtree(ext_dir)
                if entry is not None:
                    data["extensions"]["settings"].pop(FIXED_EXT_ID, None)
                    with open(pref, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                acted += 1
            except OSError as e:
                warn(f"{label} {name}：旧版扩展清理失败：{e}")
        if acted:
            ok(f"{label}：已清理 {acted} 个 profile 的旧版扩展（文件+记录）——浏览器启动时自动全新安装最新版")


def forcelist_entries(root, subkey: str) -> dict:
    """读 ExtensionInstallForcelist 的 {值名: 数据}（键不存在返回空 dict）。"""
    out = {}
    try:
        with winreg.OpenKey(root, rf"Software\Policies\{subkey}\ExtensionInstallForcelist") as k:
            i = 0
            while True:
                try:
                    name, data, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                out[name] = str(data)
                i += 1
    except OSError:
        pass
    return out


def _has_our_entry(root, subkey: str) -> bool:
    return any(v.split(";")[0].strip().lower() == FIXED_EXT_ID
               for v in forcelist_entries(root, subkey).values())


def _free_value_name(root, subkey: str) -> str:
    """挑一个没被占用的数字值名（从 101 起，避开公司管控常用的 66/99/100）。"""
    used = set(forcelist_entries(root, subkey))
    n = 101
    while str(n) in used:
        n += 1
    return str(n)


def step_extension_policy() -> list:
    """返回本次部署中被自动关闭的浏览器列表（main 收尾时重开）。"""
    step("5/9 注册表策略装机（Chrome/Edge 重启后自动装扩展，免商店免拖拽）")
    # 1) 得先有 CRX；仓库布局没有就现场打包（交付包自带 CRX，不需要也不能打包）
    if not latest_crx():
        if EXT_DIR and os.path.isfile(os.path.join(HERE, "package-crx.py")):
            print("  没有 .crx，先打包：python package-crx.py")
            try:
                subprocess.run([sys.executable, os.path.join(HERE, "package-crx.py")], timeout=300)
            except Exception as e:
                warn(f"打包脚本没跑起来：{e}")
        if not latest_crx():
            warn("没有可用的 .crx——策略仍会写入；把 CRX 放到 dist/ 或包根后重启浏览器即可")
    entry = f"{FIXED_EXT_ID};http://127.0.0.1:{WS_PORT}/extension/update.xml"
    browsers = [("Chrome", r"Google\Chrome"), ("Edge", r"Microsoft\Edge")]
    pending = [(label, sub) for label, sub in browsers
               if not (_has_our_entry(winreg.HKEY_LOCAL_MACHINE, sub) or _has_our_entry(winreg.HKEY_CURRENT_USER, sub))]
    for label, sub in browsers:
        if (label, sub) not in pending:
            ok(f"{label} 策略已存在，跳过")
    if not pending:
        # 策略都在 → 仍可能需要升级已装的旧版扩展（按需自动重启浏览器）
        return auto_restart_browsers(set())
    # 2) 一次 UAC 提权写 HKLM（公司管控机 HKLM 优先、HKCU 会被同名策略覆盖，必须提权）
    cmds = " & ".join(
        f'reg add "HKLM\\Software\\Policies\\{sub}\\ExtensionInstallForcelist"'
        f' /v {_free_value_name(winreg.HKEY_LOCAL_MACHINE, sub)} /t REG_SZ /d "{entry}" /f'
        for _, sub in pending)
    print("  需要管理员权限写 HKLM 策略——屏幕会弹 UAC 确认框，请点「是」")
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f"/c {cmds}", None, 0)
    time.sleep(2)
    # 3) 逐个核对；没写上的（UAC 被拒/失败）退回 HKCU（仅对 HKLM 未定义同名策略的机器生效）
    written = set()
    for label, sub in pending:
        if _has_our_entry(winreg.HKEY_LOCAL_MACHINE, sub):
            ok(f"{label} HKLM 策略已写入")
            written.add(label)
            continue
        print(f"  [!!] {'UAC 被取消' if rc <= 32 else 'HKLM 写入未生效'}，"
              f"{label} 改写 HKCU（公司管控机上 HKLM 优先，HKCU 可能不生效）")
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Policies\{sub}\ExtensionInstallForcelist") as k:
                winreg.SetValueEx(k, _free_value_name(winreg.HKEY_CURRENT_USER, sub), 0, winreg.REG_SZ, entry)
            ok(f"{label} HKCU 策略已写入")
            written.add(label)
        except OSError as e:
            warn(f"{label} 策略写入失败：{e}")
            warn(f"  手动执行（管理员）：{cmds}")
    # 4) 按需自动重启浏览器：旧版/悬空扩展 → 关闭清理（重启必然装最新版）；
    #    策略刚写入且扩展未装 → 重启触发装机；已是最新 → 完全不碰
    return auto_restart_browsers(written)


def step_install_skill():
    step("6/9 安装 DSH 技能 browser-web-tasks → ~/.dsh/skills/")
    # 源目录两种布局：仓库 .dsh/skills/… 或交付包 browser-web-tasks/
    src = None
    for cand in (os.path.join(HERE, ".dsh", "skills", "browser-web-tasks"),
                 os.path.join(HERE, "browser-web-tasks")):
        if os.path.isfile(os.path.join(cand, "SKILL.md")):
            src = cand
            break
    if not src:
        warn("未找到 browser-web-tasks 技能源（.dsh/skills/ 或包内 browser-web-tasks/）——"
             "DSH 用户可手动复制 SKILL.md 到 ~/.dsh/skills/browser-web-tasks/")
        return
    dest = os.path.join(os.path.expanduser("~"), ".dsh", "skills", "browser-web-tasks")
    os.makedirs(dest, exist_ok=True)
    shutil.copyfile(os.path.join(src, "SKILL.md"), os.path.join(dest, "SKILL.md"))
    ok(f"已安装 → {dest}")
    ok("DSH 热加载技能，新会话即可用；GTS/Claude/Cursor 不需要技能文件（调用协议已内置 MCP 服务说明）")


def step_verify():
    step("7/9 链路自检（最多等 150s——清理后的全新安装会慢一点）")
    deadline = time.time() + 150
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
            # （必须 detached_run：Chrome 会继承管道写端且不退出，run() 会永远阻塞）
            probed = True
            chrome = find_chrome()
            if chrome:
                detached_run(f'cmd /c start "" "{chrome}" about:blank')
                print("  （已打开 Chrome 空白页唤醒扩展；若首次使用请先完成扩展加载步骤 A）")
            else:
                warn("未找到 chrome.exe——请手动打开 Chrome 唤醒扩展")
        time.sleep(3)
    warn("插件未连上。请确认：① Chrome 已完全重启（策略装机与 native-host 都在启动时生效）；"
         "② 若策略装机不可用，手动加载已解压的 browser-agent-flat；③ 扩展详情页里无错误")
    return False


def step_configure_gts(node: str):
    step("8/9 自动配置 GTS 的 MCP 注册（browser-agent 段写入 mcp_config.json）")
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
    old_env = ((servers.get("browser-agent") or {}).get("env") or {})
    env = {"BAGENT_WS_PORT": str(WS_PORT)}
    if EXT_DIR:
        env["BROWSER_AGENT_EXT_DIR"] = EXT_DIR.replace("\\", "/")
    # 模型调用信息随配置走（扩展内不写死）：mcp.json 是唯一填写处，这里原样带入。
    # 注意：模板空值不覆盖机器上已填的真实凭证——凭证只填一次，重跑部署不丢
    for k, v in model_env().items():
        env[k] = v if v else old_env.get(k, "")
    if not all(env.get(k) for k in ("BAGENT_DECISION_URL", "BAGENT_GROUNDING_URL", "BAGENT_VERIFICATION_URL")):
        warn("模型端点未配全（browser-agent-mcp/mcp.json 的 BAGENT_*_URL）——"
             "任务会报「MCP 模型未就绪」；填好后重跑本脚本或直接改 GTS 配置")
    entry = {
        "type": "stdio",
        "command": node,
        "args": [MCP_SCRIPT.replace("\\", "/")],
        "env": env,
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
    step("9/9 MCP 客户端配置（若上面的自动配置不适用，手动复制以下片段）")
    mcp_path = MCP_SCRIPT.replace("\\", "/")
    node_path = node.replace("\\", "/") if node else "node"
    # 交付包模式没有扩展源码目录，BROWSER_AGENT_EXT_DIR 整行省略（桥按需自动探测）
    gts_ext = f',"BROWSER_AGENT_EXT_DIR": "{EXT_DIR.replace(chr(92), chr(47))}"' if EXT_DIR else ""
    dsh_ext = (f'\n      BROWSER_AGENT_EXT_DIR: "{EXT_DIR.replace(chr(92), chr(47))}"' if EXT_DIR else "")
    # 模型调用信息（BAGENT_*）：从 browser-agent-mcp/mcp.json 带入，凭证不进仓库
    menv = model_env()
    gts_model = "".join(f',\n        "{k}": "{v}"' for k, v in menv.items())
    dsh_model = "".join(f'\n      {k}: "{v}"' for k, v in menv.items())
    print(f"""
── GTS（mcp_config.json 里 mcpServers 下加一段）────────────────────
{{
  "browser-agent": {{
    "type": "stdio",
    "command": "{node_path}",
    "args": ["{mcp_path}"],
    "env": {{ "BAGENT_WS_PORT": "{WS_PORT}"{gts_ext}{gts_model} }},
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
      BAGENT_WS_PORT: "{WS_PORT}"{dsh_ext}{dsh_model}
    toolCallTimeoutMs: 300000

注意：
- timeout 必须 > 240s（wait_browser_flow 的最长等待窗口）。
- BAGENT_* 模型配置的填写处是 browser-agent-mcp/mcp.json（端点可留模板值，
  凭证 *_HW_APPKEY / *_HW_ID / *_CLOUD_AUTHORIZATION 按网关发放值填写）。
  扩展内不再保存任何模型地址与凭证；配置缺失时任务会明确报「MCP 模型未就绪」。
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
    closed_browsers = step_extension_policy()
    step_install_skill()
    plugin_ok = step_verify()
    step_configure_gts(node or "node")
    step_print_config(node or "node")
    reopen_browsers(closed_browsers)
    print("\n" + "=" * 46)
    if plugin_ok:
        if closed_browsers:
            print("全部就绪。浏览器已自动重启，扩展为最新版——登录 w3.huawei.com 即可开跑。")
        else:
            print("全部就绪。别忘了：")
            print("  A. 完全重启 Chrome（策略装机 + native-host 都在启动时生效）")
            print("  B. 登录 w3.huawei.com")
    else:
        print("桥已就绪但插件未连——完全重启 Chrome 后重跑：")
        print("  python deploy-new-pc.py --check")


if __name__ == "__main__":
    main()
