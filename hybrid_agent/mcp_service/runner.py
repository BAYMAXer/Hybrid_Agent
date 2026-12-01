"""把 MCP 任务接到 hybrid_agent 引擎：准备浏览器、模型、环境，跑一个 episode。

浏览器策略：
- ``persistent``（默认）：固定 profile（``%LOCALAPPDATA%\\GuiAgent\\chrome-profile``），
  登录态跨任务保留；Chrome 在服务生命周期内常驻，任务之间不重启。
- ``isolated``：每个任务用临时 profile，任务结束即关闭。

只控制本机 Chrome/Edge 实例；不依赖浏览器扩展、Node 或 Playwright 自带浏览器。
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Optional

from ..agent import Agent
from ..model import ChatModel
from ..runtime_settings import RuntimeSettings, runs_dir
from ..adapters.uivenus2_grounding import UIVenus2Grounding
from ..adapters.windows_env import WindowsEnvironment
from .tasks import TaskCancelled

_CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)

# 常驻服务自己管理浏览器生命周期；任务末尾的「关闭浏览器」会让智能体反复
# Alt+F4（窗口不在前台时关不掉），最终触发 stalled。只在句尾移除这一从句。
_CLOSE_BROWSER = re.compile(
    r"[，,。；;\s]*(?:完成后[，,]?\s*)?(?:请)?(?:关闭|退出)(?:谷歌)?浏览器[。.！!]?\s*$")


def strip_close_browser(instruction: str) -> str:
    adjusted = _CLOSE_BROWSER.sub("", instruction or "").strip()
    return adjusted or (instruction or "").strip()


def find_browser(explicit: str = "") -> str:
    """按显式路径 → 环境变量 → 常见安装位置 → PATH 找 Chrome/Edge。"""
    for candidate in (explicit, os.environ.get("GUI_AGENT_CHROME_PATH", ""),
                      os.environ.get("CHROME_PATH", "")):
        if candidate and os.path.isfile(candidate):
            return candidate
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        for name in ("Google/Chrome/Application/chrome.exe",
                     "Microsoft/Edge/Application/msedge.exe"):
            candidate = os.path.join(local, *name.split("/"))
            if os.path.isfile(candidate):
                return candidate
    for candidate in _CHROME_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    for name in ("chrome.exe", "msedge.exe", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def screen_size() -> tuple[int, int]:
    try:
        import pyautogui
        width, height = pyautogui.size()
        if width > 0 and height > 0:
            return int(width), int(height)
    except Exception:  # noqa: BLE001  无桌面/无权限时退回保守分辨率
        pass
    return 1920, 1080


class GuiAgentRunner:
    def __init__(self, settings: RuntimeSettings, logger: Optional[logging.Logger] = None):
        self.settings = settings
        self.log = logger or logging.getLogger("gui_agent.runner")
        self._lock = threading.Lock()
        self._browser: Optional[Dict[str, Any]] = None
        self._closed = False

    # ---- 对外 -----------------------------------------------------------
    def run(self, record, cancel: threading.Event, progress) -> Dict[str, Any]:
        settings = self.settings
        if not settings.ready:
            raise RuntimeError("模型配置未就绪：" + "；".join(settings.errors))
        if cancel.is_set():
            raise TaskCancelled()
        self._ensure_browser()
        env = self._build_env()
        run_id = uuid.uuid4().hex[:12]
        event_path = runs_dir() / run_id / "events.jsonl"
        max_steps = record.max_steps or settings.max_steps
        instruction = strip_close_browser(record.instruction)
        started = time.monotonic()
        model = grounding = None
        try:
            model, grounding, agent = self._build_agent(env, cancel, progress, max_steps,
                                                        event_path, run_id)
            self.log.info("任务 %s 开始：steps<=%s instruction=%r",
                          record.task_id, max_steps, instruction[:120])
            result = agent.run(instruction, max_steps=max_steps,
                               event_path=str(event_path), run_id=run_id)
            elapsed = round(time.monotonic() - started, 2)
            verification = result.verification if isinstance(result.verification, dict) else {}
            payload = {
                "success": bool(result.success),
                "score": result.score,
                "steps": result.steps,
                "answer": result.final_answer or "",
                "termination_reason": result.termination_reason,
                "verification": {key: verification.get(key) for key in ("status", "reason")
                                 if verification.get(key) is not None},
                "run_id": run_id,
                "duration_s": elapsed,
                "event_path": str(event_path),
                "instruction_adjusted": instruction != record.instruction.strip(),
            }
            if not result.success:
                payload["error"] = result.termination_reason or "task_failed"
            self.log.info("任务 %s 结束：success=%s steps=%s reason=%s",
                          record.task_id, payload["success"], payload["steps"],
                          payload["termination_reason"])
            return payload
        finally:
            if cancel.is_set():
                # 让 TaskManager 以 cancelled 收尾，而不是把半途结果记为失败。
                record.cancel_requested = True
            for resource in (model, grounding):
                close = getattr(resource, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:  # noqa: BLE001
                        pass
            if callable(getattr(env, "close", None)):
                env.close()
            if settings.browser_mode == "isolated":
                self._close_browser()

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._close_browser()

    def browser_state(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return None if self._browser is None else dict(self._browser)

    # ---- 浏览器 ---------------------------------------------------------
    def _ensure_browser(self) -> None:
        with self._lock:
            if self._browser is not None:
                return
            settings = self.settings
            chrome = find_browser(settings.chrome_path)
            if not chrome:
                raise RuntimeError(
                    "找不到 Chrome 或 Edge。请安装 Chrome，或设置 GUI_AGENT_CHROME_PATH。")
            port = settings.browser_port
            platform = "windows" if sys.platform == "win32" else None
            if settings.browser_mode == "persistent":
                from ..persistent_chrome import ensure_persistent_chrome
                profile = settings.data_dir / "chrome-profile"
                profile.parent.mkdir(parents=True, exist_ok=True)
                started, profile_dir = ensure_persistent_chrome(
                    port, chrome, profile_dir=str(profile), platform=platform)
            else:
                from ..run_windows_local import ensure_chrome
                started, profile_dir = ensure_chrome(port, chrome)
            self.log.info("浏览器就绪：port=%s mode=%s started=%s profile=%s",
                          port, settings.browser_mode, started, profile_dir)
            self._browser = {"port": port, "mode": settings.browser_mode,
                             "profile": profile_dir, "started": started}

    def _close_browser(self) -> None:
        browser = self._browser
        if browser is None:
            return
        self._browser = None
        try:
            if browser["mode"] == "persistent":
                from ..persistent_chrome import close_persistent_chrome
                close_persistent_chrome(browser["port"], browser["profile"])
            else:
                from ..run_windows_local import close_test_chrome
                close_test_chrome(browser["port"], browser["profile"])
        except Exception as exc:  # noqa: BLE001  退出清理失败只记录
            self.log.warning("关闭浏览器失败：%s", exc)

    # ---- 组装 -----------------------------------------------------------
    def _build_env(self) -> WindowsEnvironment:
        settings = self.settings
        width, height = screen_size()
        downloads = Path.home() / "Downloads"
        return WindowsEnvironment(
            browser_port=settings.browser_port, width=width, height=height,
            downloads_dir=str(downloads) if downloads.is_dir() else None,
            window_timeout_s=20.0, browser_session_mode=settings.browser_mode)

    def _build_agent(self, env: WindowsEnvironment, cancel: threading.Event, progress,
                     max_steps: int, event_path: Path, run_id: str):
        settings = self.settings
        width, height = env.width, env.height
        model = ChatModel(settings.decision)
        grounding = UIVenus2Grounding(
            url=settings.grounding.url, api_key=settings.grounding.api_key,
            model=settings.grounding.name, width=width, height=height,
            timeout=settings.grounding.timeout,
            endpoint_mode=settings.grounding.endpoint_mode,
            headers=settings.grounding.headers, verify=settings.grounding.verify)
        judge = None
        if settings.judge is not None:
            judge = {**asdict(settings.judge),
                     "selection_policy": settings.judge_selection_policy}

        def on_step(step_no, decision, execution, state) -> None:
            action = getattr(decision, "action", None)
            info = getattr(execution, "info", None) or {}
            progress({
                "step": step_no,
                "action": None if action is None else {
                    "action": getattr(action, "action", ""), "args": getattr(action, "args", {})},
                "status": info.get("status", ""),
                "updated_at": round(time.time(), 3),
            })
            if cancel.is_set():
                # Pipeline 会在下一步开始前检查事件；这里只做日志。
                self.log.info("任务 %s 已请求取消，等待当前步骤结束", run_id)

        agent = Agent(
            decision_model=model, grounding=grounding, env=env,
            max_steps=max_steps, max_retries=3, enable_reflection=False,
            early_stop_repeat=3, max_replans=1,
            wait_config={"operation_timeout_s": 300, "task_timeout_s": settings.task_timeout_s},
            progress_config={"no_progress_limit": 5},
            decision_judge=judge, event_path=str(event_path),
            cancel_event=cancel, step_callback=on_step)
        return model, grounding, agent
