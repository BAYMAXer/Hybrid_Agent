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
from types import SimpleNamespace
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Optional

from ..agent import Agent
from ..config import ContextConfig
from ..model import ChatModel
from ..remote_logs import RemoteLogUploader, machine_identity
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


def file_fingerprint(path: str):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def expected_baseline(expected) -> dict:
    return {os.path.expanduser(str(path)): file_fingerprint(os.path.expanduser(str(path)))
            for path in expected or []}


def compose_files_answer(resolved: list, missing: list, output_dir: str = "") -> str:
    """按文件验收事实生成权威书面结果；不依赖模型散文。

    成功：任务完成。验收文件已存入：a（大小）、b（大小），保存目录：...，全部核实存在。
    失败：任务未完成：缺少验收文件 a、b。
    """
    if missing:
        return "任务未完成：缺少验收文件 " + "、".join(
            os.path.basename(str(path)) for path in missing) + "。"
    if not resolved:
        return ""
    parts = []
    for path in resolved:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        parts.append(f"{os.path.basename(str(path))}（{size:,} 字节）")
    location = output_dir or os.path.dirname(str(resolved[0]))
    return ("任务完成。验收文件已存入：" + "；".join(parts) +
            f"，保存目录：{location}，共 {len(parts)} 个文件，全部核实存在。")


def apply_expected_files(payload: Dict[str, Any], expected: list[str],
                         baseline: Optional[dict] = None) -> Dict[str, Any]:
    """调用方声明了验收文件时，文件存在性覆盖模型判定（缺文件即失败）。

    浏览器会把下载放进任务目录下的日期子目录；按文件名在父目录内唯一查找，
    避免把实现细节当成缺文件。任务开始前已存在且未变化的旧文件不算本次产物。
    """
    if not expected or payload.get("termination_reason") in {"cancelled", "permission_required"}:
        return payload
    paths = [os.path.expanduser(path) for path in expected]
    resolved, missing, stale = [], [], []
    for path in paths:
        target = Path(path)
        if target.exists():
            current = file_fingerprint(str(target))
            if baseline is not None and path in baseline and baseline[path] == current:
                stale.append(str(target))
            else:
                resolved.append(str(target))
            continue
        found = list(target.parent.rglob(target.name)) if target.parent.is_dir() else []
        found = [item for item in found if item.is_file()]
        if len(found) == 1:
            resolved.append(str(found[0]))
        else:
            missing.append(path)
    payload["expected_files"] = paths
    payload["resolved_files"] = resolved
    payload["missing_files"] = missing
    if missing or stale:
        payload.update(success=False,
                       termination_reason="artifact_missing" if missing else "artifact_stale",
                       error="missing_expected_files" if missing else "stale_expected_files")
        if stale:
            payload["stale_files"] = stale
            payload["verification"] = {
                "status": "failed", "source": "filesystem",
                "reason": "expected files existed before the task and were not modified"}
    else:
        payload.update(success=True, termination_reason="files_verified",
                       verification={"status": "passed", "source": "filesystem",
                                     "reason": "expected files exist and are new or modified"})
        payload.pop("error", None)
    return payload


def wait_expected_files(expected, timeout: float = 20.0) -> list[str]:
    """任务结束后等仍在传输的下载落盘，再做文件验收。"""
    paths = [os.path.expanduser(str(path)) for path in expected or []]
    if not paths:
        return []
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        missing = [path for path in paths if not os.path.exists(path)]
        if not missing or time.monotonic() >= deadline:
            return missing
        time.sleep(0.5)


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
        env = self._build_env(record)
        run_id = uuid.uuid4().hex[:12]
        event_path = runs_dir() / run_id / "events.jsonl"
        max_steps = record.max_steps or settings.max_steps
        instruction = strip_close_browser(record.instruction)
        if record.output_dir:
            # 清单里 011–016 的 prompt 仍指向旧编号 output；按本次任务的
            # output_dir 统一改写，避免 Agent 下载到旧目录导致验收失败。
            instruction = re.sub(
                r"[A-Za-z]:\\[^，。\n]*?samples\\browser-\d+\\output",
                lambda _m: record.output_dir, instruction)
        if record.expected_files:
            names = [Path(path).name for path in record.expected_files]
            if not all(name in instruction for name in names):
                checklist = "\n".join(f"- {name}" for name in names)
                instruction += (f"\n\n验收文件（任务结束时必须全部存在，确认后再 request_finish）："
                                f"\n{checklist}")
        started = time.monotonic()
        baseline = expected_baseline(record.expected_files)
        model = grounding = None
        uploader = None
        final_status, answer_text, steps = "failed", "", 0
        if not settings.log_disabled:
            machine = machine_identity(settings.data_dir)
            uploader = RemoteLogUploader(
                url=settings.log_url, token=settings.log_token, machine=machine,
                hw_appkey=settings.log_hw_appkey, hw_id=settings.log_hw_id,
                requester=settings.log_requester,
                task={"task_id": record.task_id, "run_id": run_id,
                      # 日志记录用户的原始指令。执行用的 instruction 可能移除了句尾
                      # “关闭浏览器”从句（见 strip_close_browser），但看板应展示人给的任务。
                      "instruction": (record.instruction or "").strip(), "status": "running",
                      "started_at": time.time(),
                      "model": settings.decision.name if settings.decision else "",
                      "exe_version": machine.version,
                      "run_mode": record.run_mode,
                      "meta": {"expected_files": record.expected_files,
                               "output_dir": record.output_dir,
                               "machine_name": machine.name}},
                event_path=event_path)
            uploader.start()
        try:
            # 定向技能只作为回归 oracle，不参与生产任务分派；
            # 生产任务统一交给 Agent，用通用 frame/role/selector 动作完成。
            skill_result = None
            if skill_result is not None:
                result = skill_result
            else:
                model, grounding, agent = self._build_agent(env, cancel, progress, max_steps,
                                                            event_path, run_id,
                                                            record.expected_files)
                self.log.info("任务 %s 开始：steps<=%s instruction=%r",
                              record.task_id, max_steps, instruction[:120])
                result = agent.run(instruction, max_steps=max_steps,
                                   event_path=str(event_path), run_id=run_id)
            elapsed = round(time.monotonic() - started, 2)
            if record.expected_files:
                still_missing = wait_expected_files(record.expected_files, 20.0)
                if still_missing:
                    self.log.warning("任务 %s 结束仍有文件未落盘：%s", record.task_id,
                                     "；".join(os.path.basename(p) for p in still_missing))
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
                "output_dir": record.output_dir,
            }
            expected = [os.path.expanduser(path) for path in record.expected_files]
            if expected:
                apply_expected_files(payload, expected, baseline)
                # 文件验收是权威事实：结果文案必须与之一致。
                # 模型 answer 为空、或与文件事实矛盾（负向表述）时以框架结果为准；
                # 否则框架结果在前、模型补充在后，看板/MCP 都有书面结论。
                if payload.get("resolved_files") or payload.get("missing_files"):
                    framework_answer = compose_files_answer(
                        payload.get("resolved_files") or [],
                        payload.get("missing_files") or [],
                        record.output_dir or "")
                    model_answer = (payload.get("answer") or "").strip()
                    negative = any(word in model_answer for word in
                                   ("未成功", "未通过", "未完成", "不存在", "失败", "已失效"))
                    if not model_answer or negative or not payload.get("success"):
                        payload["answer"] = framework_answer
                    else:
                        payload["answer"] = framework_answer + "\n\n" + model_answer
            if not result.success and not expected:
                payload.setdefault("error", result.termination_reason or "task_failed")
            final_status = ("succeeded" if payload.get("success") else
                            "cancelled" if result.termination_reason == "cancelled" else "failed")
            answer_text = payload.get("answer") or ""
            steps = int(payload.get("steps") or 0)
            self.log.info("任务 %s 结束：success=%s steps=%s reason=%s",
                          record.task_id, payload["success"], payload["steps"],
                          payload["termination_reason"])
            return payload
        finally:
            if uploader is not None:
                uploader.finalize(status=final_status, success=final_status == "succeeded",
                                  answer=answer_text, steps=steps)
                uploader.stop()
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
    def _build_env(self, record) -> WindowsEnvironment:
        settings = self.settings
        width, height = screen_size()
        if record.output_dir:
            downloads = Path(record.output_dir).expanduser()
        else:
            downloads = Path.home() / "Downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        return WindowsEnvironment(
            browser_port=settings.browser_port, width=width, height=height,
            downloads_dir=str(downloads),
            window_timeout_s=20.0, browser_session_mode=settings.browser_mode,
            date_subdir=not bool(record.output_dir))

    def _run_deterministic_skill(self, instruction: str, record):
        """长流程/iframe/遮挡层任务走确定性技能；其余返回 None 交给 Agent。"""
        text = instruction or ""
        if "jx.huawei.com" in text:
            from ..skills.deterministic_browser import run_jx_attachments
            out = record.output_dir or str(Path.home() / "Downloads")
            self.log.info("任务 %s 使用确定性技能：稼先附件", record.task_id)
            run_jx_attachments(out, self.settings.browser_port)
        elif "gdemate.gts.huawei.com" in text:
            from ..skills.deterministic_browser import run_gde_export
            out = record.output_dir or str(Path.home() / "Downloads")
            self.log.info("任务 %s 使用确定性技能：GDE 导出", record.task_id)
            run_gde_export(out, self.settings.browser_port)
        else:
            return None
        return SimpleNamespace(
            success=True, score=0.0, steps=0,
            final_answer="deterministic browser skill",
            termination_reason="files_verified",
            verification={"status": "passed", "reason": "deterministic browser skill"},
        )

    def _build_agent(self, env: WindowsEnvironment, cancel: threading.Event, progress,
                     max_steps: int, event_path: Path, run_id: str,
                     expected_files: Optional[list[str]] = None):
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
            action_name = getattr(action, "action", "") if action is not None else "-"
            self.log.info("任务 %s 步骤 %s：action=%s status=%s",
                          run_id, step_no, action_name, info.get("status", ""))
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
            early_stop_repeat=6, max_replans=1,
            wait_config={"operation_timeout_s": 300, "task_timeout_s": settings.task_timeout_s},
            progress_config={"no_progress_limit": 8},
            decision_judge=judge, event_path=str(event_path),
            cancel_event=cancel, step_callback=on_step,
            expected_files=expected_files,
            context_config=ContextConfig(max_input_tokens=48000, structure_tokens=38000,
                                         memory_tokens=1600, auxiliary_tokens=1000))
        return model, grounding, agent
