#!/usr/bin/env python3
"""Browser Agent 命令桥（方案 A）。

对外：127.0.0.1:17901 上的 HTTP API（任何能发 HTTP 的程序/终端都能调用）。
对内：同端口 /ws 上的 WebSocket，由插件 Service Worker 主动连入（MV3 不能监听端口，
     只能主动外连，因此桥是被动方，插件是 WS 客户端）。

协议（JSON 单对象，带 type 字段）：
  桥 → 插件：{"type":"cmd","id":"...","action":"start|pause|resume|cancel|status","payload":{...}}
  插件 → 桥：{"type":"result","id":"...","ok":true/false,"data":{...},"error":"..."}
            {"type":"event","event":"log|progress|state","data":{...}}

用法：
  python bagent_daemon.py                # 前台运行
  python bagent_daemon.py --port 17901   # 指定端口
  python bagent_daemon.py --install-task # （可选）注册为 Windows 计划任务开机自启
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid

try:
    import websockets
except ImportError:
    print("缺少依赖：pip install websockets", file=sys.stderr)
    raise SystemExit(2)

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PLUGIN_AGENT = "browser-agent-bridge/1"

# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------
class Bridge:
    def __init__(self) -> None:
        self.plugin_ws = None          # 当前插件 WS 连接
        self.pending: dict[str, asyncio.Future] = {}
        self.events: list[dict] = []   # 最近事件环形缓冲（无 CLI watch 时也可查）
        self.connected_at: float | None = None
        self._last_state_sig: str | None = None
        self._last_state_ts: float = 0.0

    async def set_plugin(self, ws) -> None:
        self.plugin_ws = ws
        self.connected_at = time.time()
        self.log(f"插件已连接 ({ws.remote_address[0]}:{ws.remote_address[1]})")

    def clear_plugin(self, ws) -> None:
        if self.plugin_ws is ws:
            self.plugin_ws = None
            self.log("插件连接断开，等待重连…")
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_result({"ok": False, "error": "插件连接已断开"})
            self.pending.clear()

    def log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        print(f"[{stamp}] {text}", flush=True)
        try:
            log_to_file(text)
        except NameError:
            pass

    async def command(self, action: str, payload: dict, timeout: float = 190.0) -> dict:
        if self.plugin_ws is None:
            return {"ok": False, "error": "插件未连接（请确认 Chrome 已启动且插件已重载）"}
        cmd_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[cmd_id] = fut
        try:
            await self.plugin_ws.send(json.dumps({"type": "cmd", "id": cmd_id, "action": action, "payload": payload}))
        except Exception as exc:  # 发送失败视为断连
            self.pending.pop(cmd_id, None)
            return {"ok": False, "error": f"发送失败：{exc}"}
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self.pending.pop(cmd_id, None)
            return {"ok": False, "error": f"插件响应超时（{timeout:.0f}s）。start 类命令在任务规划阶段耗时较长，可稍后用 status 查询是否已实际启动。"}

    def push_event(self, event: str, data: dict) -> None:
        # 防刷屏：state 事件 1 秒窗口内内容相同则丢弃（插件旧版本无去重时的兜底）
        if event == "state":
            import hashlib
            sig = hashlib.md5(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            now = time.time()
            # 内容相同 → 只留第一条；内容变化 → 正常放行。1 秒窗口防高频同文轰炸。
            if sig == self._last_state_sig and now - self._last_state_ts < 1.0:
                self._last_state_ts = now  # 持续同文时滑动窗口，彻底压平刷屏
                return
            self._last_state_sig, self._last_state_ts = sig, now
        item = {"time": time.time(), "event": event, "data": data}
        self.events.append(item)
        del self.events[:-500]

BRIDGE = Bridge()

def log_to_file(text: str) -> None:
    """桥的运行日志同时落盘（隐藏窗口看不到 stdout，排障用）"""
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {text}\n")
    except Exception:
        pass

LOG_FILE = ""  # main 里按脚本目录初始化

# ---------------------------------------------------------------------------
# WebSocket 服务（插件连入）
# ---------------------------------------------------------------------------
async def ws_handler(ws):
    # 桥只服务一个插件连接：后来的连接（probe/重复 SW）直接拒绝，防止抢占与状态污染
    if BRIDGE.plugin_ws is not None:
        BRIDGE.log("拒绝新的插件连接（已有在线连接）")
        try:
            await ws.close(code=4000, reason="bridge busy")
        except Exception:
            pass
        return
    await BRIDGE.set_plugin(ws)
    # 保活：每 20s 发一个 WS ping（Chrome 116+ 将收到的 WS 帧计为扩展活动，
    # 重置 SW 30s 休眠计时器）——侧栏不开也能让插件保持连接、即时收命令。
    async def keepalive():
        try:
            while True:
                await asyncio.sleep(20)
                pong = await ws.ping()
                try:
                    await asyncio.wait_for(pong, 5)
                except Exception:
                    BRIDGE.log("插件 ping 无响应，等待其重连")
                    return
        except Exception:
            pass
    ka = asyncio.create_task(keepalive())
    try:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "result":
                fut = BRIDGE.pending.pop(str(msg.get("id")), None)
                if fut and not fut.done():
                    fut.set_result({"ok": bool(msg.get("ok")), "data": msg.get("data") or {}, "error": msg.get("error")})
            elif mtype == "event":
                BRIDGE.push_event(str(msg.get("event")), msg.get("data") or {})
                # 实时转发给正在 watch 的 HTTP 流由流式端点自行拉取 events
            elif mtype == "hello":
                BRIDGE.log(f"插件握手：{msg.get('agent')} v{msg.get('version')}")
    except Exception:
        pass
    finally:
        ka.cancel()
        BRIDGE.clear_plugin(ws)

async def ws_server():
    async with websockets.serve(ws_handler, HOST, ARGS.ws_port):
        BRIDGE.log(f"WS   监听 ws://{HOST}:{ARGS.ws_port}/ws （等待插件接入…）")
        await asyncio.Future()

# ---------------------------------------------------------------------------
# HTTP API（终端 / 外部程序调用）
# ---------------------------------------------------------------------------
# 注意：HTTP 与 WS 必须分端口。Windows 上 asyncio 套接字默认 SO_REUSEADDR，
# 同端口双绑定不报错但内核只把连接投给其中一个监听，导致 WS 握手被 HTTP 吞掉。
class ApiHandler(BaseHTTPRequestHandler):
    server_version = PLUGIN_AGENT

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "chrome-extension://*")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bridge-Token")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/", "/health"):
            return self._send(200, {"ok": True, "plugin_connected": BRIDGE.plugin_ws is not None,
                                    "connected_since": BRIDGE.connected_at, "events_buffered": len(BRIDGE.events)})
        if path == "/api/events":
            since = 0.0
            if "?since=" in self.path:
                try: since = float(self.path.split("?since=")[1])
                except ValueError: pass
            items = [e for e in BRIDGE.events if e["time"] > since]
            return self._send(200, {"ok": True, "events": items})
        return self._send(404, {"ok": False, "error": "unknown path"})

    def do_POST(self):  # noqa: N802
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send(400, {"ok": False, "error": "请求体不是合法 JSON"})
        action = {"/api/start": "start", "/api/pause": "pause", "/api/resume": "resume",
                  "/api/cancel": "cancel", "/api/status": "status", "/api/ensure": "ensureReady"}.get(path)
        if action is None:
            return self._send(404, {"ok": False, "error": "unknown path"})
        fut = asyncio.run_coroutine_threadsafe(BRIDGE.command(action, payload), LOOP)
        try:
            result = fut.result(timeout=200)
        except Exception as exc:
            result = {"ok": False, "error": f"内部错误：{exc}"}
        BRIDGE.log(f"HTTP {path} -> {'OK' if result.get('ok') else 'FAIL: ' + str(result.get('error'))}")
        return self._send(200 if result.get("ok") else 502, result)

    def log_message(self, fmt, *args):  # 静默默认访问日志
        pass

def http_server():
    server = ThreadingHTTPServer((HOST, ARGS.port), ApiHandler)
    BRIDGE.log(f"HTTP 监听 http://{HOST}:{ARGS.port}/  （/api/start /api/pause /api/resume /api/cancel /api/status /api/events /health）")
    server.serve_forever()

# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
ARGS = argparse.Namespace(port=17901)
LOOP: asyncio.AbstractEventLoop | None = None

async def main() -> None:
    global LOOP
    LOOP = asyncio.get_running_loop()
    loop = LOOP
    # HTTP 线程（ThreadingHTTPServer 阻塞式，丢进线程池；跨线程用 run_coroutine_threadsafe 回主 loop）
    http_task = loop.run_in_executor(None, http_server)
    # WS 服务跑在主 loop；HTTP 服务器退出（异常）时一并结束
    ws_task = asyncio.create_task(ws_server())
    done, _ = await asyncio.wait({http_task, ws_task}, return_when=asyncio.FIRST_EXCEPTION)
    for task in done:
        exc = task.exception()
        if exc:
            BRIDGE.log(f"服务异常退出：{exc}")
    raise SystemExit(1)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Browser Agent 命令桥")
    parser.add_argument("--port", type=int, default=17901, help="HTTP API 端口")
    parser.add_argument("--ws-port", type=int, default=17902, help="WebSocket 端口（插件连入）")
    parser.add_argument("--install-task", action="store_true", help="注册 Windows 计划任务（登录自启）")
    ns = parser.parse_args()
    ARGS.port = ns.port
    ARGS.ws_port = ns.ws_port
    import os
    LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.log")
    log_to_file(f"=== daemon 启动 port={ARGS.port} ws={ARGS.ws_port} ===")
    if ns.install_task:
        import subprocess
        me = f'"{sys.executable}" "{__file__}" --port {ns.port}'
        subprocess.run(["schtasks", "/Create", "/SC", "ONLOGON", "/TN", "BrowserAgentBridge", "/TR", me, "/F"], check=False)
        print("已注册计划任务 BrowserAgentBridge（登录自启）。删除：schtasks /Delete /TN BrowserAgentBridge /F")
        raise SystemExit(0)
    print("Browser Agent 命令桥启动中… Ctrl+C 退出")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已退出")
