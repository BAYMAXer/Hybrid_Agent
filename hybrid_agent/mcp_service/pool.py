# -*- coding: utf-8 -*-
"""并发 worker 池：每个任务在隔离子进程中执行。

隔离：GUI_AGENT_HOME（settings/runs/Chrome profile）+ GUI_AGENT_BROWSER_PORT。
浏览器动作全走 CDP（不占用物理鼠标/键盘），多 Chrome 实例并发互不干扰。

slot 在池初始化时准备：独立 home、复制 settings.json、播种 chrome-profile
（保留 W3 登录态；被 Chrome 锁定的文件跳过，SSO 仍可自动登录）。

进程生命周期：
- 取消 = 结束 worker 进程树（taskkill /T）；子进程内没有跨进程的取消事件，
  只杀主进程会留下孤儿 Chrome；
- 服务退出 = shutdown() 结束仍在运行的 worker，并回收各 slot 的常驻 Chrome
  （Chrome 的启动者 worker 早已退出，只有池能按端口/配置归属代为关闭）。
"""
from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..runtime_settings import RuntimeSettings

LOG = logging.getLogger("gui_agent.pool")


def _seed_profile(src: Path, dst: Path) -> None:
    """尽力复制 Chrome profile（跳过被锁文件），保留登录态。"""
    if not src.is_dir():
        return
    def ignore(path, names):
        skipped = set()
        for name in names:
            if name in {"lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie",
                        "LOCK", "LOG", "LOG.old", "MANIFEST-000001", "000003.log"}:
                skipped.add(name)
        return skipped
    try:
        shutil.copytree(src, dst, ignore=ignore, dirs_exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("profile 播种部分失败（SSO 自动登录兜底）：%s", exc)


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """结束 worker 及其全部子进程（Chrome 等）；只杀主进程会留下孤儿浏览器。"""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def _close_slot_browser(port: int, profile: Path, log) -> None:
    """回收 slot 常驻 Chrome：先 CDP Browser.close（干净落盘），失败再按配置强杀。"""
    import socket
    with socket.socket() as probe:
        probe.settimeout(0.3)
        if probe.connect_ex(("127.0.0.1", int(port))) != 0:
            return  # 端口没开，本来就没有浏览器
    try:
        from playwright.sync_api import sync_playwright
        from ..utils import cdp_websocket_endpoint
        with sync_playwright() as runtime:
            browser = runtime.chromium.connect_over_cdp(
                cdp_websocket_endpoint("localhost", int(port)), timeout=3000)
            try:
                browser.new_browser_cdp_session().send("Browser.close")
            finally:
                try:
                    browser.close()
                except Exception:  # noqa: BLE001
                    pass
        time.sleep(1.0)
        return
    except Exception as exc:  # noqa: BLE001
        log.info("slot 浏览器 CDP 关闭失败（回退强杀）：%s", exc)
    try:
        from ..run_windows_local import _chrome_processes, _profile_processes
        rows = _chrome_processes() or []
        pids = {row["pid"] for row in _profile_processes(str(profile), rows)}
        for pid in pids:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=10)
    except Exception as exc:  # noqa: BLE001
        log.warning("slot 浏览器强杀失败（端口 %s）：%s", port, exc)


class WorkerSlot:
    def __init__(self, index: int, home: Path, port: int):
        self.index = index
        self.home = home
        self.port = port


class WorkerPool:
    """run(record, cancel, progress) 与 GuiAgentRunner.run 同签名，供 TaskManager 注入。"""

    def __init__(self, settings: RuntimeSettings, logger: Optional[logging.Logger] = None):
        self.settings = settings
        self.log = logger or LOG
        self.count = max(1, int(getattr(settings, "workers", 1)))
        self.base_port = int(getattr(settings, "worker_base_port", 9500))
        self._slots: "queue.Queue[WorkerSlot]" = queue.Queue()
        self._active: "set[subprocess.Popen]" = set()
        self._active_lock = threading.Lock()
        self._closed = False
        self._prepare_slots()

    # ---- slot 准备 -------------------------------------------------------
    def _prepare_slots(self) -> None:
        root = self.settings.data_dir / "workers"
        source_settings = self.settings.data_dir / "settings.json"
        source_profile = self.settings.data_dir / "chrome-profile"
        for index in range(self.count):
            home = root / f"w{index + 1}"
            home.mkdir(parents=True, exist_ok=True)
            target_settings = home / "settings.json"
            if source_settings.is_file() and not target_settings.is_file():
                shutil.copyfile(source_settings, target_settings)
            # 共享物理机身份：否则每个 worker 生成新 machine_id，看板出现重复机器。
            # 注意强制覆盖而不是“不存在才复制”：旧版本 worker home 里可能已残留
            # 各自生成的错误身份，条件复制会让错误 ID 永远得不到纠正。
            # 主 home 尚无 machine.json（全新安装）时跳过，由
            # remote_logs.machine_identity 的规范位置回退兜底。
            source_machine = self.settings.data_dir / "machine.json"
            if source_machine.is_file():
                shutil.copyfile(source_machine, home / "machine.json")
            profile = home / "chrome-profile"
            if source_profile.is_dir() and not profile.is_dir():
                _seed_profile(source_profile, profile)
            self._slots.put(WorkerSlot(index + 1, home, self.base_port + index))
        self.log.info("WorkerPool 就绪：workers=%d base_port=%d root=%s",
                      self.count, self.base_port, root)

    # ---- 执行 ------------------------------------------------------------
    def run(self, record, cancel: threading.Event, progress) -> Dict[str, Any]:
        slot = self._slots.get()  # 阻塞等待空闲 slot
        try:
            return self._run_in_slot(slot, record, cancel, progress)
        finally:
            self._slots.put(slot)

    def _run_in_slot(self, slot: WorkerSlot, record, cancel, progress) -> Dict[str, Any]:
        spec = {
            "task_id": record.task_id,
            "instruction": record.instruction,
            "max_steps": record.max_steps,
            "expected_files": list(record.expected_files or []),
            "output_dir": record.output_dir or "",
            "run_mode": record.run_mode or "production",
        }
        spec_path = slot.home / f"task-{record.task_id}.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        env = os.environ.copy()
        env["GUI_AGENT_HOME"] = str(slot.home)
        env["GUI_AGENT_BROWSER_PORT"] = str(slot.port)
        env["PYTHONIOENCODING"] = "utf-8"
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--worker", "--spec", str(spec_path)]
        else:
            command = [sys.executable, "-m", "hybrid_agent.mcp_service.worker_main",
                       "--spec", str(spec_path)]
        package_root = Path(__file__).resolve().parents[2]
        self.log.info("任务 %s → worker w%d（home=%s port=%d）",
                      record.task_id, slot.index, slot.home, slot.port)
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace",
                                env=env, cwd=str(package_root))
        with self._active_lock:
            self._active.add(proc)
        result: Dict[str, Any] = {"success": False, "steps": 0, "answer": "",
                                  "termination_reason": "task_error", "error": "worker 无输出"}

        def cancel_watcher():
            # 全程盯取消：早期实现只等 5 秒，分钟级任务发出 cancel 时
            # watcher 早已退出，子进程根本停不下来（worker 内也没有
            # 跨进程取消事件，取消只能靠杀进程树）。
            while proc.poll() is None and not cancel.wait(0.5):
                pass
            if cancel.is_set():
                self.log.info("任务 %s 收到取消，结束 worker 进程树", record.task_id)
                _kill_process_tree(proc)

        watcher = threading.Thread(target=cancel_watcher, daemon=True)
        watcher.start()
        stderr_lines: list[str] = []

        def drain_stderr():
            try:
                for line in proc.stderr:
                    stderr_lines.append(line)
            except Exception:  # noqa: BLE001
                pass

        err_thread = threading.Thread(target=drain_stderr, daemon=True)
        err_thread.start()
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message.get("progress"), dict) and progress is not None:
                    try:
                        progress(message["progress"])
                    except Exception:  # noqa: BLE001
                        pass
                if isinstance(message.get("result"), dict):
                    result = message["result"]
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.log.warning("任务 %s worker 输出结束后 60s 未退出，结束进程树",
                                 record.task_id)
        finally:
            _kill_process_tree(proc)
            watcher.join(timeout=5)
            err_thread.join(timeout=2)
            with self._active_lock:
                self._active.discard(proc)
            if stderr_lines:
                tail = "".join(stderr_lines[-20:])
                self.log.info("任务 %s worker stderr 尾部：\n%s", record.task_id, tail[-2000:])
            try:
                spec_path.unlink()
            except OSError:
                pass
        if cancel.is_set() and not result.get("success"):
            result["termination_reason"] = "cancelled"
        return result

    def shutdown(self) -> None:
        """服务退出时清理：结束仍在运行的 worker，回收各 slot 的常驻 Chrome。

        worker 由 daemon 线程派生，主进程退出不会带走它们；slot Chrome 的
        启动者（首个 worker）也早已退出，只有池能按端口/配置归属代为关闭。
        """
        if self._closed:
            return
        self._closed = True
        with self._active_lock:
            procs = list(self._active)
        for proc in procs:
            self.log.info("服务退出：结束仍在运行的 worker 子进程 pid=%s", proc.pid)
            _kill_process_tree(proc)
        root = self.settings.data_dir / "workers"
        for index in range(self.count):
            home = root / f"w{index + 1}"
            _close_slot_browser(self.base_port + index, home / "chrome-profile", self.log)
