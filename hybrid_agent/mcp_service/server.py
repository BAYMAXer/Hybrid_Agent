"""MCP 服务端：任务工具 + 状态工具，stdio / Streamable HTTP 双传输。

工具返回的字典直接作为结构化结果；stdout 只留给 MCP 协议（stdio 模式），
日志统一走 stderr / 文件，避免污染 JSON-RPC。
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

from mcp.server.mcpserver import MCPServer

from ..runtime_settings import RuntimeSettings
from .runner import GuiAgentRunner
from .tasks import TaskManager, TaskRecord

MAX_WAIT_SECONDS = 240


def _version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(
            encoding="utf-8").strip() or "0.2.0"
    except OSError:
        return "0.2.0"


SERVICE_VERSION = _version()
_STARTED_AT = time.time()


def _contract(record: TaskRecord) -> Dict[str, Any]:
    """浏览器扩展桥的 browser-agent/v1 结果形状，方便现有技能直接复用。"""
    if isinstance(record, dict):
        # manager.wait() 返回 dict；别名工具也必须能吃这种结果。
        record = SimpleNamespace(**record)
    if record.status in {"queued", "running"}:
        return {"kind": "pending", "task_id": record.task_id, "status": record.status,
                "progress": dict(record.progress)}
    if record.status == "succeeded":
        result = record.result or {}
        return {"kind": "complete_text", "task_id": record.task_id,
                "answer": result.get("answer", ""), "success": True,
                "steps": result.get("steps", 0), "duration_s": result.get("duration_s"),
                "verification": result.get("verification")}
    if record.status == "cancelled":
        return {"kind": "failed", "task_id": record.task_id,
                "error": {"code": "cancelled", "message": "任务已取消"}}
    result = record.result or {}
    return {"kind": "failed", "task_id": record.task_id,
            "error": {"code": str(result.get("termination_reason") or "task_failed"),
                      "message": record.error or "任务未通过验收"}}


@dataclass
class ServiceBundle:
    server: MCPServer
    manager: TaskManager
    runner: GuiAgentRunner
    settings: RuntimeSettings
    pool: Optional[Any] = None  # WorkerPool；串行模式为 None

    def health(self) -> Dict[str, Any]:
        return {
            "service": "gui-agent",
            "version": SERVICE_VERSION,
            "ok": self.settings.ready,
            "uptime_s": round(time.time() - _STARTED_AT, 1),
            "config": self.settings.describe(),
            "browser": self.runner.browser_state(),
            "queue": self.manager.status(),
        }

    def shutdown(self) -> None:
        self.manager.shutdown()
        if self.pool is not None:
            self.pool.shutdown()
        self.runner.shutdown()


def build_service(settings: RuntimeSettings,
                  runner: Optional[GuiAgentRunner] = None) -> ServiceBundle:
    runner = runner or GuiAgentRunner(settings)
    pool = None
    if settings.workers > 1:
        # 并发模式：每任务一个隔离子进程（独立 home/浏览器端口/profile）。
        from .pool import WorkerPool
        pool = WorkerPool(settings)
        manager = TaskManager(pool.run, worker_count=settings.workers)
    else:
        manager = TaskManager(runner.run)

    def bounded_wait(wait_seconds: int) -> float:
        if type(wait_seconds) not in (int, float) or wait_seconds < 0:
            raise ValueError("wait_seconds 必须是非负数")
        return min(float(wait_seconds), MAX_WAIT_SECONDS)

    def submit(instruction: str,
               expected_files: Optional[list[str]] = None, output_dir: str = "") -> TaskRecord:
        if not settings.ready:
            raise RuntimeError("模型配置未就绪：" + "；".join(settings.errors))
        # 步数预算不暴露给调用方：外部 LLM 会乱猜（实测猜 5 导致任务半途重跑）。
        # 服务端默认（settings.max_steps）+ 墙钟 + 文件齐自动结束 + cancel_task 足够。
        return manager.submit(instruction, settings.max_steps, expected_files, output_dir)

    server = MCPServer(
        "gui-agent", version=SERVICE_VERSION,
        instructions=(
            "GUI/desktop agent on this Windows machine. Call run_task with a natural-language "
            "instruction; the agent drives the local Chrome/desktop itself. Use wait_task to "
            "block until the task finishes (max 240s per call) and get_task for polling. "
            "Tasks may run concurrently depending on service configuration; pass distinct "
            "output_dir/expected_files per task (overlapping expected files are rejected). "
            "Do not ask the agent to expose credentials."
        ))

    @server.tool(name="run_task")
    def run_task(instruction: str, wait_seconds: int = 0,
                 expected_files: Optional[list[str]] = None,
                 output_dir: str = "") -> Dict[str, Any]:
        """Start a GUI/browser task on the local machine.

        Args:
            instruction: Natural-language task for the agent.
            wait_seconds: 0 returns immediately with a task_id; >0 waits up to 240s.
            expected_files: Optional absolute paths that must exist when the task ends.
                Recommended for download tasks (catches wrong/missing files, ends the
                task early). When omitted for download/export tasks, the framework
                verifies the actual downloaded files instead.
            output_dir: Optional directory for browser downloads / task artifacts.
        """
        record = submit(instruction, expected_files, output_dir)
        if wait_seconds:
            return manager.wait(record.task_id, bounded_wait(wait_seconds))
        return record.to_dict()

    @server.tool(name="wait_task")
    def wait_task(task_id: str, timeout_seconds: int = 240) -> Dict[str, Any]:
        """Wait for a task to reach a terminal state and return its result."""
        return manager.wait(task_id, bounded_wait(timeout_seconds))

    @server.tool(name="get_task")
    def get_task(task_id: str) -> Dict[str, Any]:
        """Return the current state of one task without waiting."""
        record = manager.get(task_id)
        if record is None:
            raise ValueError(f"未知任务：{task_id}")
        return record.to_dict()

    @server.tool(name="list_tasks")
    def list_tasks(limit: int = 10) -> Dict[str, Any]:
        """List recent tasks, newest first."""
        return {"tasks": manager.list(limit), "queue": manager.status()}

    @server.tool(name="cancel_task")
    def cancel_task(task_id: str = "") -> Dict[str, Any]:
        """Request cancellation. Empty task_id cancels the running task (single-worker only)."""
        target = task_id
        if not target:
            running = manager.status().get("running_tasks") or []
            if len(running) > 1:
                # 多 worker 并发时“当前任务”有歧义：明确要求带 task_id，
                # 好过悄悄取消一个调用方没打算取消的任务。
                return {"cancelled": False, "reason": "ambiguous_multiple_running",
                        "running_tasks": [item.get("task_id") for item in running],
                        "message": "多个任务正在运行，请指定 task_id"}
            target = (running[0].get("task_id") if running else "")
        if not target:
            return {"cancelled": False, "reason": "no_running_task"}
        return {"cancelled": True, **manager.cancel(target)}

    @server.tool(name="agent_status")
    def agent_status() -> Dict[str, Any]:
        """Report service readiness, model endpoints (no secrets), browser and queue state."""
        return _health()

    # ---- 兼容 browser-agent/v1 的别名（默认关闭，GUI_AGENT_LEGACY_TOOLS=1 开启） ----
    # 对外只暴露 6 个核心工具：别名会让工具列表翻倍、诱导 LLM 选错工具。
    legacy_tools = os.environ.get("GUI_AGENT_LEGACY_TOOLS", "").lower() in {"1", "true", "yes"}
    if legacy_tools:
        @server.tool(name="start_browser_flow")
        def start_browser_flow(raw_user_message: str, wait_seconds: int = 0) -> Dict[str, Any]:
            """Start a browser/GUI flow; returns browser-agent/v1 contract shape."""
            record = submit(raw_user_message)
            if wait_seconds:
                return _contract(manager.wait(record.task_id, bounded_wait(wait_seconds)))
            return _contract(record)

        @server.tool(name="wait_browser_flow")
        def wait_browser_flow(task_id: str, wait_seconds: int = 240) -> Dict[str, Any]:
            """Wait for a flow and return browser-agent/v1 contract shape."""
            return _contract(manager.wait(task_id, bounded_wait(wait_seconds)))

        @server.tool(name="continue_browser_flow")
        def continue_browser_flow(raw_user_message: str = "", task_id: str = "",
                                  wait_seconds: int = 0) -> Dict[str, Any]:
            """Resume the running/recent flow; never silently starts a URL-less task."""
            record = manager.get(task_id) if task_id else manager.latest()
            if record is not None and not record.terminal:
                if wait_seconds:
                    return _contract(manager.wait(record.task_id, bounded_wait(wait_seconds)))
                return _contract(record)
            # 没有可恢复任务：只有明确给了新 URL 才允许新建，避免把“继续”文本变成空白页任务。
            text = (raw_user_message or "").strip()
            if not text:
                raise ValueError("没有可恢复的任务，且未提供新的指令")
            if "http://" in text or "https://" in text:
                return start_browser_flow(text, wait_seconds)
            return {"kind": "failed", "task_id": task_id or (record.task_id if record else ""),
                    "error": {"code": "no_running_task",
                              "message": "原任务已结束；请用 start_browser_flow 重新提交包含目标 URL 的完整任务"}}

        @server.tool(name="browser_status")
        def browser_status(task_id: str = "") -> Dict[str, Any]:
            """Return a flow's contract state; empty task_id uses the latest task."""
            record = manager.get(task_id) if task_id else manager.latest()
            if record is not None:
                return _contract(record)
            return {"kind": "idle", **manager.status()}

        @server.tool(name="browser_cancel")
        def browser_cancel(task_id: str = "") -> Dict[str, Any]:
            """Cancel a flow; empty task_id cancels the running task."""
            result = cancel_task(task_id)
            return {"kind": "cancelled" if result.get("cancelled") else "idle", **result}

        @server.tool(name="browser_bridge_status")
        def browser_bridge_status() -> Dict[str, Any]:
            """Diagnostics: service version, readiness, browser connection and queue."""
            return _health()

    def _health() -> Dict[str, Any]:
        return {
            "service": "gui-agent", "version": SERVICE_VERSION,
            "ok": settings.ready, "uptime_s": round(time.time() - _STARTED_AT, 1),
            "config": settings.describe(), "browser": runner.browser_state(),
            "queue": manager.status(),
        }

    return ServiceBundle(server=server, manager=manager, runner=runner,
                         settings=settings, pool=pool)
