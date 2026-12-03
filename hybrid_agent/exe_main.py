"""gui-agent.exe 入口。

用法：
    gui-agent.exe                     # 常驻 Streamable HTTP MCP（默认 127.0.0.1:8791/mcp）
    gui-agent.exe --stdio             # stdio MCP（由客户端拉起，兼容标准 mcpServers 配置）
    gui-agent.exe --task "打开..."     # 单次任务，结果打印到 stdout（调试用）
    gui-agent.exe --status            # 查询常驻服务健康状态
    gui-agent.exe --install           # 写入开机自启
    gui-agent.exe --uninstall         # 移除开机自启
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import socket
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from .runtime_settings import RuntimeSettings, data_dir, load_runtime_settings, logs_dir

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
LOG = logging.getLogger("gui_agent")


def _setup_logging(level: str = "INFO") -> None:
    logs_dir().mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        logs_dir() / "gui-agent.log", maxBytes=5 * 1024 * 1024, backupCount=3,
        encoding="utf-8")
    stream = logging.StreamHandler()  # 默认 stderr；stdio 模式绝不能写 stdout
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[handler, stream], force=True)
    if os.environ.get("GUI_AGENT_HTTP_LOG", "").lower() not in {"1", "true", "yes"}:
        # 每次模型/网关调用都打一行 httpx 日志会把跑批日志淹没；需要时显式打开。
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)


def _inject_system_ca() -> None:
    """内网 CA 通常在 Windows 证书库里；httpx 默认只信 certifi。"""
    try:
        import truststore
        truststore.inject_into_ssl()
        LOG.debug("已注入 Windows 系统证书库")
    except Exception as exc:  # noqa: BLE001  CA 注入失败不应阻止启动
        LOG.warning("系统证书库注入失败（%s）；如需内网 CA 请设置 BAGENT_CA_BUNDLE", exc)


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def _executable() -> Path:
    return Path(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]).resolve()


# --------------------------------------------------------------------------- #
# 常驻 HTTP 模式
# --------------------------------------------------------------------------- #
def run_http(settings: RuntimeSettings, host: str, port: int) -> int:
    import uvicorn
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from .mcp_service.server import build_service

    if host not in LOOPBACK and os.environ.get("GUI_AGENT_ALLOW_REMOTE", "").lower() not in {"1", "true", "yes"}:
        raise SystemExit("拒绝监听非回环地址；如确需局域网访问，设置 GUI_AGENT_ALLOW_REMOTE=1")

    if _port_open(host, port):
        LOG.error("端口 %s:%s 已被占用（可能已有 gui-agent 在运行）", host, port)
        return 2

    bundle = build_service(settings)
    app = bundle.server.streamable_http_app(streamable_http_path="/mcp", host=host)

    async def health(_request):
        return JSONResponse(bundle.health())

    async def index(_request):
        return JSONResponse({
            "service": "gui-agent", "version": bundle.health()["version"],
            "mcp": f"http://{host}:{port}/mcp", "health": f"http://{host}:{port}/health",
            "hint": "在 MCP 客户端里把 gui-agent 指向 /mcp（Streamable HTTP）。"})

    app.router.routes.append(Route("/health", health, methods=["GET"]))
    app.router.routes.append(Route("/", index, methods=["GET"]))

    LOG.info("gui-agent %s 启动：MCP http://%s:%s/mcp（日志 %s）",
             bundle.health()["version"], host, port, logs_dir())
    try:
        uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)
    finally:
        bundle.shutdown()
    return 0


# --------------------------------------------------------------------------- #
# stdio 模式
# --------------------------------------------------------------------------- #
def run_stdio(settings: RuntimeSettings) -> int:
    from .mcp_service.server import build_service

    bundle = build_service(settings)
    LOG.info("gui-agent %s 以 stdio MCP 启动", bundle.health()["version"])
    try:
        bundle.server.run(transport="stdio")
    finally:
        bundle.shutdown()
    return 0


# --------------------------------------------------------------------------- #
# 单次任务 / 状态
# --------------------------------------------------------------------------- #
def run_once(settings: RuntimeSettings, instruction: str, max_steps: int, wait_s: float,
             expected_files: Optional[Sequence[str]] = None,
             output_dir: str = "", run_mode: str = "local") -> int:
    from .mcp_service.server import build_service

    if not settings.ready:
        print(json.dumps({"success": False, "error": "模型配置未就绪",
                          "errors": settings.errors}, ensure_ascii=False, indent=2))
        return 2
    bundle = build_service(settings)
    try:
        record = bundle.manager.submit(instruction, max_steps or settings.max_steps,
                                       list(expected_files or []), output_dir, run_mode)
        result = bundle.manager.wait(record.task_id, wait_s)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "succeeded" else 1
    finally:
        bundle.shutdown()


def self_check(settings: RuntimeSettings) -> int:
    """安装自检：配置、Playwright driver、浏览器 CDP、MCP 端口占用。"""
    from .mcp_service.runner import find_browser

    report: Dict[str, Any] = {
        "config_ready": settings.ready,
        "errors": list(settings.errors),
        "data_dir": str(settings.data_dir),
        "mcp_url": f"http://{settings.mcp_host}:{settings.mcp_port}/mcp",
    }
    ok = settings.ready

    try:
        import playwright  # noqa: F401
        from playwright.sync_api import sync_playwright
        report["playwright"] = True
    except Exception as exc:  # noqa: BLE001
        report["playwright"] = f"{type(exc).__name__}: {exc}"
        ok = False
        sync_playwright = None

    chrome = find_browser(settings.chrome_path)
    report["chrome"] = chrome
    if not chrome:
        ok = False
    elif sync_playwright is not None:
        profile = None
        try:
            from .run_windows_local import close_test_chrome, ensure_chrome
            from .utils import cdp_websocket_endpoint
            started, profile = ensure_chrome(settings.browser_port, chrome)
            endpoint = cdp_websocket_endpoint("localhost", settings.browser_port, timeout=4)
            runtime = sync_playwright().start()
            try:
                browser = runtime.chromium.connect_over_cdp(endpoint, timeout=8000)
                browser.close()
            finally:
                runtime.stop()
            report["cdp"] = True
        except Exception as exc:  # noqa: BLE001
            report["cdp"] = f"{type(exc).__name__}: {exc}"
            ok = False
        finally:
            if profile:
                try:
                    from .run_windows_local import close_test_chrome
                    close_test_chrome(settings.browser_port, profile)
                except Exception:  # noqa: BLE001
                    pass

    report["ok"] = ok
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def print_status(settings: RuntimeSettings) -> int:
    import httpx

    url = f"http://{settings.mcp_host}:{settings.mcp_port}/health"
    try:
        response = httpx.get(url, timeout=3, trust_env=False)
        response.raise_for_status()
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "url": url, "error": type(exc).__name__},
                         ensure_ascii=False, indent=2))
        return 2


# --------------------------------------------------------------------------- #
# 开机自启
# --------------------------------------------------------------------------- #
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "GuiAgent"


def _launcher_vbs(exe: Path, port: int) -> Path:
    path = data_dir() / "gui-agent-launch.vbs"
    path.parent.mkdir(parents=True, exist_ok=True)
    script = (
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f'sh.Run """{exe}"" --serve --port {int(port)}", 0, False\r\n')
    # WSH 支持带 BOM 的 UTF-16 脚本；这样安装路径含中文也不会乱码。
    path.write_text(script, encoding="utf-16")
    return path


def install_autostart(port: int) -> int:
    if sys.platform != "win32":
        raise SystemExit("开机自启仅支持 Windows")
    if not getattr(sys, "frozen", False):
        LOG.warning("当前不是打包后的 exe；写入的自启项仍指向 Python 解释器，仅用于调试")
    exe = _executable()
    vbs = _launcher_vbs(exe, port)
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ,
                          f'wscript.exe //B //Nologo "{vbs}"')
    LOG.info("已写入开机自启：%s -> %s", _RUN_NAME, vbs)
    print(f"已安装开机自启：{vbs}")
    return 0


def uninstall_autostart() -> int:
    if sys.platform != "win32":
        raise SystemExit("开机自启仅支持 Windows")
    import winreg

    removed = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _RUN_NAME)
            removed = True
    except FileNotFoundError:
        pass
    try:
        (data_dir() / "gui-agent-launch.vbs").unlink()
    except FileNotFoundError:
        pass
    print("已移除开机自启" if removed else "没有找到开机自启项")
    return 0


# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gui-agent", description="GUI 桌面/浏览器智能体 MCP 服务")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true", help="常驻 Streamable HTTP MCP（默认）")
    mode.add_argument("--stdio", action="store_true", help="stdio MCP，由客户端拉起")
    mode.add_argument("--task", metavar="INSTRUCTION", help="单次任务（调试用）")
    mode.add_argument("--status", action="store_true", help="查询常驻服务健康状态")
    mode.add_argument("--self-check", action="store_true", help="安装自检（配置/浏览器/Playwright）")
    mode.add_argument("--install", action="store_true", help="写入开机自启")
    mode.add_argument("--uninstall", action="store_true", help="移除开机自启")
    parser.add_argument("--host", default="", help="HTTP 监听地址（默认取 GUI_AGENT_MCP_HOST 或 127.0.0.1）")
    parser.add_argument("--port", type=int, default=0, help="HTTP 端口（默认取 GUI_AGENT_MCP_PORT 或 8791）")
    parser.add_argument("--max-steps", type=int, default=0, help="单次任务步数预算")
    parser.add_argument("--expect-file", action="append", default=[],
                        help="任务结束必须存在的文件；可重复传入")
    parser.add_argument("--output-dir", default="",
                        help="浏览器下载/任务产物目录（默认用户下载目录）")
    parser.add_argument("--run-mode", choices=("local", "production"), default="",
                        help="任务来源标记；--task 默认 local，常驻服务默认 production")
    parser.add_argument("--wait", type=float, default=900.0, help="--task 最长等待秒数")
    parser.add_argument("--log-level", default=os.environ.get("GUI_AGENT_LOG_LEVEL", "INFO"))
    parser.add_argument("--settings", default="", help="设置文件路径（默认 %%LOCALAPPDATA%%\\GuiAgent\\settings.json）")
    parser.add_argument("--version", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    # 并发 worker 子进程入口（由常驻服务的 WorkerPool 启动）。
    actual = list(argv) if argv is not None else list(sys.argv[1:])
    if actual and actual[0] == "--worker":
        from .mcp_service.worker_main import main as worker_main
        return worker_main(actual[1:])
    args = _parser().parse_args(actual)
    _setup_logging(args.log_level)

    if args.version:
        from .mcp_service.server import SERVICE_VERSION
        print(f"gui-agent {SERVICE_VERSION}")
        return 0
    if args.install:
        return install_autostart(args.port or _port_from_env())
    if args.uninstall:
        return uninstall_autostart()

    _inject_system_ca()
    if args.settings:
        os.environ["GUI_AGENT_SETTINGS"] = args.settings
    try:
        settings = load_runtime_settings()
    except ValueError as exc:
        LOG.error("配置无效：%s", exc)
        return 2
    port = args.port or settings.mcp_port
    host = args.host or settings.mcp_host
    settings.mcp_host, settings.mcp_port = host, port

    if args.status:
        return print_status(settings)
    if args.self_check:
        return self_check(settings)
    if args.task:
        return run_once(settings, args.task, args.max_steps, args.wait,
                        args.expect_file, args.output_dir,
                        args.run_mode or "local")
    if args.stdio:
        return run_stdio(settings)
    return run_http(settings, host, port)


def _port_from_env() -> int:
    try:
        return int(os.environ.get("GUI_AGENT_MCP_PORT") or 8791)
    except ValueError:
        return 8791


if __name__ == "__main__":
    sys.exit(main())
