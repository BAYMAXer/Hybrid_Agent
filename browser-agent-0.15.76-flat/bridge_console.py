# -*- coding: utf-8 -*-
"""Browser Agent 桌面控制台。

一个本地窗口软件：输入自然语言指令 → 经命令桥（127.0.0.1:17901）→ 插件执行任务。
依赖：仅 Python 3.10+ 标准库（Tkinter / urllib）；桥守护进程需 `websockets` 包。

用法：
  python bridge_console.py            # 直接启动（要求 bagent_daemon.py 已在运行）
  python bridge_console.py --start-daemon  # 自动拉起守护进程（同目录）
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.request
import tkinter as tk
from tkinter import scrolledtext, ttk

DAEMON = "bagent_daemon.py"
PORT = 17901        # HTTP API
WS_PORT = 17902     # WebSocket（插件连入）
BASE = f"http://127.0.0.1:{PORT}"


def http_post(path: str, payload: dict, timeout: float = 200.0):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_get(path: str, timeout: float = 5.0):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class Console(tk.Tk):
    def __init__(self, auto_daemon: bool = False):
        super().__init__()
        self.title("Browser Agent 控制台")
        self.geometry("780x620")
        self.minsize(640, 520)
        self._poll_health = True
        self._last_state = None
        self._last_step = None
        self._ensured = False
        self._plugin_online = False
        self._build_ui()
        self._force_front()
        if auto_daemon:
            self._ensure_daemon()
        self.after(2000, self._health_loop)

    def _force_front(self):
        """强制置顶弹出并闪烁任务栏，确保双击后窗口一定可见。"""
        def bring_up():
            try:
                self.attributes("-topmost", True)
                self.lift()
                self.focus_force()
                self.after(1200, lambda: self.attributes("-topmost", False))
            except Exception:
                pass
        self.update_idletasks()
        self.after(150, bring_up)

    # ---------------- UI ----------------
    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)

        self.status_dot = tk.Canvas(top, width=14, height=14, highlightthickness=0)
        self.status_dot.pack(side="left")
        self.status_text = ttk.Label(top, text="正在检查桥接服务…")
        self.status_text.pack(side="left", padx=(6, 0))
        self.reconnect_btn = ttk.Button(top, text="重连检测", width=12, command=self._health_now)
        self.reconnect_btn.pack(side="right")

        scope_row = ttk.Frame(self)
        scope_row.pack(fill="x", **pad)
        ttk.Label(scope_row, text="操作范围：").pack(side="left")
        self.scope = tk.StringVar(value="background")
        ttk.Radiobutton(scope_row, text="后台运行（新开页面，不打扰当前浏览）", value="background", variable=self.scope).pack(side="left")
        ttk.Radiobutton(scope_row, text="当前界面（动作直接展示在浏览器页面）", value="current", variable=self.scope).pack(side="left", padx=(10, 0))

        url_row = ttk.Frame(self)
        url_row.pack(fill="x", **pad)
        ttk.Label(url_row, text="起始网址（可选，仅后台）：").pack(side="left")
        self.url_var = tk.StringVar()
        url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        url_entry.pack(side="left", fill="x", expand=True, padx=(6, 0))
        # tk.Entry 无原生 placeholder：空值时灰字提示，聚焦/输入即清除
        url_entry.insert(0, "https://…（留空从空白页开始）")
        url_entry.config(foreground="grey")
        def _url_focus_in(_e):
            if url_entry.get().startswith("https://…"):
                url_entry.delete(0, "end"); url_entry.config(foreground="black")
        def _url_focus_out(_e):
            if not url_entry.get():
                url_entry.insert(0, "https://…（留空从空白页开始）"); url_entry.config(foreground="grey")
        url_entry.bind("<FocusIn>", _url_focus_in); url_entry.bind("<FocusOut>", _url_focus_out)

        ins_row = ttk.LabelFrame(self, text="任务指令（自然语言）")
        ins_row.pack(fill="both", expand=False, **pad)
        self.instruction = tk.Text(ins_row, height=4, wrap="word", font=("Microsoft YaHei", 10))
        self.instruction.pack(fill="both", expand=True, padx=6, pady=6)
        self.instruction.bind("<Control-Return>", lambda e: self.send("start"))

        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        self.start_btn = ttk.Button(btns, text="▶ 启动任务（Ctrl+Enter）", command=lambda: self.send("start"))
        self.start_btn.pack(side="left")
        ttk.Button(btns, text="⏸ 暂停", width=10, command=lambda: self.send("pause")).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="↻ 继续", width=10, command=lambda: self.send("resume")).pack(side="left", padx=(4, 0))
        ttk.Button(btns, text="✖ 取消", width=10, command=lambda: self.send("cancel")).pack(side="left", padx=(4, 0))
        ttk.Button(btns, text="刷新状态", width=10, command=lambda: self.send("status")).pack(side="left", padx=(4, 0))
        self.busy_label = ttk.Label(btns, text="")
        self.busy_label.pack(side="right")

        log_box = ttk.LabelFrame(self, text="执行过程（实时）")
        log_box.pack(fill="both", expand=True, **pad)
        self.log_view = scrolledtext.ScrolledText(log_box, height=14, wrap="word", font=("Consolas", 9), state="disabled")
        self.log_view.pack(fill="both", expand=True, padx=6, pady=6)
        for tag, color in (("info", "#444"), ("ok", "#2e7d32"), ("err", "#b3261e"), ("task", "#1565c0")):
            self.log_view.tag_configure(tag, foreground=color)

        self._dot_color = "#c5c6cb"

    def _set_dot(self, color: str):
        self._dot_color = color
        self.status_dot.delete("all")
        self.status_dot.create_oval(2, 2, 12, 12, fill=color, outline="")

    # ---------------- helpers ----------------
    def log(self, text: str, tag: str = "info"):
        stamp = time.strftime("%H:%M:%S")
        self.log_view.configure(state="normal")
        self.log_view.insert("end", f"[{stamp}] {text}\n", tag)
        self.log_view.see("end")
        self.log_view.configure(state="disabled")

    def _ensure_daemon(self):
        try:
            health = http_get("/health", timeout=2)
            if health.get("ok"):
                return
        except Exception:
            pass
        import os
        here = os.path.dirname(os.path.abspath(__file__))
        subprocess.Popen([sys.executable, DAEMON, "--port", str(PORT), "--ws-port", str(WS_PORT)], cwd=here,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.log("已在后台拉起命令桥守护进程…", "info")

    def _health_now(self):
        threading.Thread(target=self._health_once, daemon=True).start()

    def _health_loop(self):
        if self._poll_health:
            self._health_now()
        self.after(4000, self._health_loop)

    def _health_once(self):
        try:
            health = http_get("/health", timeout=2)
            connected = bool(health.get("plugin_connected"))
        except Exception:
            connected = None
        def apply():
            self._plugin_online = connected is True
            if connected is True:
                self._set_dot("#43a047"); self.status_text.config(text="已连接插件 · 桥 127.0.0.1:%d" % PORT)
                self.ensure_ready()
            elif connected is False:
                self._set_dot("#f9a825"); self.status_text.config(text="桥在运行，但插件未连上（检查 Chrome / 重载插件）")
            else:
                self._set_dot("#e53935"); self.status_text.config(text="桥未运行（点“重连检测”无效时请手动启动 bagent_daemon.py）")
        self.after(0, apply)

    def _send_async(self, path: str, payload: dict, label: str):
        def worker():
            try:
                result = http_post(path, payload)
                ok = bool(result.get("ok"))
                def apply():
                    self.busy_label.config(text="")
                    for btn in (self.start_btn,):
                        btn.state(["!disabled"])
                    if ok:
                        data = result.get("data") or {}
                        state = (data.get("state") or {}).get("state") if isinstance(data.get("state"), dict) else data.get("state")
                        self.log(f"{label} ✔ {('任务状态：' + str(state)) if state else ''}".rstrip(), "ok")
                        self._poll_events()
                    else:
                        self.log(f"{label} ✘ {result.get('error')}", "err")
                self.after(0, apply)
            except Exception as exc:
                def apply_err():
                    self.busy_label.config(text="")
                    self.start_btn.state(["!disabled"])
                    self.log(f"{label} ✘ {exc}", "err")
                self.after(0, apply_err)
        self.busy_label.config(text="处理中…")
        self.start_btn.state(["disabled"])
        threading.Thread(target=worker, daemon=True).start()

    # ---------------- actions ----------------
    def ensure_ready(self):
        """连接引导：插件在线但未引导过时调用一次 ensureReady（自动连接+锚定标签）。"""
        if self._ensured or not self._plugin_online:
            return
        def worker():
            try:
                result = http_post("/api/ensure", {}, timeout=30)
                def apply():
                    if result.get("ok"):
                        self._ensured = True
                        data = result.get("data") or {}
                        state = data.get("state") or {}
                        cur = state.get("state") if isinstance(state, dict) else None
                        self.log(f"引导完成：插件已就绪{('（' + str(cur) + '）') if cur else ''}，可以发送任务。", "ok")
                    else:
                        # 远程模式未配置等情况：不阻塞，用户仍可尝试发送
                        self.log(f"引导未完成：{result.get('error')}（若使用远程任务服务，请先在侧栏设置连接一次）", "err")
                self.after(0, apply)
            except Exception as exc:
                self.after(0, lambda: self.log(f"引导失败：{exc}", "err"))
        threading.Thread(target=worker, daemon=True).start()

    def send(self, action: str):
        instruction = self.instruction.get("1.0", "end").strip()
        if action == "start":
            if not instruction:
                self.log("请先输入任务指令。", "err")
                return
            payload = {"instruction": instruction, "scope": self.scope.get()}
            url = self.url_var.get().strip()
            if url and not url.startswith("https://…"):
                payload["url"] = url
            self.log(f"发送任务（{self.scope.get()}）：{instruction[:80]}{'…' if len(instruction) > 80 else ''}", "task")
            self._send_async("/api/start", payload, "启动")
            self.instruction.delete("1.0", "end")
        else:
            paths = {"pause": "/api/pause", "resume": "/api/resume", "cancel": "/api/cancel", "status": "/api/status"}
            self._send_async(paths[action], {}, action)

    def _poll_events(self):
        def worker():
            try:
                data = http_get("/api/events", timeout=3)
                for event in data.get("events", []):
                    ev, payload = event.get("event"), event.get("data") or {}
                    if ev == "log":
                        kind = str(payload.get("kind") or "info")
                        tag = "err" if kind in ("error", "execution_diagnostic") else ("task" if kind in ("action", "skill", "progress") else "info")
                        self.log(f"[{kind}] {payload.get('message')}", tag)
                    elif ev == "state":
                        state = payload.get("state")
                        if not state:
                            continue
                        step = payload.get("step")
                        prog = payload.get("progress") or {}
                        label = prog.get("label") or ""
                        err = payload.get("error")
                        if state in ("completed",) and state != self._last_state:
                            self.log("━" * 52, "ok")
                            self.log(f"✔ 任务完成{(' · 第%s步' % step) if step else ''}——结果请在浏览器侧栏查看，下载文件在 Chrome 下载列表", "ok")
                            self.log("━" * 52, "ok")
                        elif state in ("paused", "cancelled", "failed") and state != self._last_state:
                            self.log(f"■ 任务状态变为 {state}{('：' + str(err)) if err else ''}", "err")
                        elif state != self._last_state or step != self._last_step:
                            self.log(f"◆ {state}{(' · 第%s步' % step) if step else ''}{(' · ' + label) if label else ''}", "task")
                        self._last_state = state
                        self._last_step = step
            except Exception:
                pass
            self.after(3000, self._poll_events)
        threading.Thread(target=worker, daemon=True).start()


def main():
    parser = argparse.ArgumentParser(description="Browser Agent 桌面控制台")
    parser.add_argument("--start-daemon", action="store_true", help="启动时自动拉起命令桥守护进程")
    ns = parser.parse_args()
    app = Console(auto_daemon=ns.start_daemon)
    app.mainloop()


if __name__ == "__main__":
    main()
