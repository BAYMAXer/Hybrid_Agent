"""MCP 任务队列：单任务串行执行，避免同一个 Agent / 浏览器会话被并发重入。

任务状态：queued → running → succeeded / failed / cancelled。
取消是协作式的：运行中的任务在下一个决策步前检查事件，已执行的动作不会被回滚。
"""
from __future__ import annotations

import queue
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..artifact_contract import infer_artifact_contract

MAX_INSTRUCTION_CHARS = 8000
TERMINAL = {"succeeded", "failed", "cancelled"}


class TaskCancelled(RuntimeError):
    """Runner 观察到取消事件后抛出，用于把任务标记为 cancelled。"""


@dataclass
class TaskRecord:
    task_id: str
    instruction: str
    max_steps: int
    status: str = "queued"
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    cancel_requested: bool = False
    progress: Dict[str, Any] = field(default_factory=dict)
    result: Optional[Dict[str, Any]] = None
    error: str = ""
    expected_files: List[str] = field(default_factory=list)
    output_dir: str = ""
    run_mode: str = "production"

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL

    def to_dict(self) -> Dict[str, Any]:
        elapsed = (self.finished_at or time.time()) - (self.started_at or self.created_at)
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "status": self.status,
            "max_steps": self.max_steps,
            "created_at": round(self.created_at, 3),
            "started_at": None if self.started_at is None else round(self.started_at, 3),
            "finished_at": None if self.finished_at is None else round(self.finished_at, 3),
            "elapsed_s": round(max(0.0, elapsed), 3),
            "cancel_requested": self.cancel_requested,
            "progress": dict(self.progress),
            "result": self.result,
            "error": self.error,
            "expected_files": list(self.expected_files),
            "output_dir": self.output_dir,
            "run_mode": self.run_mode,
        }


class TaskManager:
    """任务队列；worker_count=1 时单 worker 串行，>1 时并发执行。"""

    def __init__(self, run_fn: Callable[[TaskRecord, threading.Event, Callable[[Dict[str, Any]], None]], Dict[str, Any]],
                 *, max_records: int = 100, name: str = "gui-agent",
                 worker_count: int = 1):
        self._run = run_fn
        self._max_records = max(100, int(max_records))
        self._lock = threading.Lock()
        self._records: "OrderedDict[str, TaskRecord]" = OrderedDict()
        self._cancel: Dict[str, threading.Event] = {}
        self._done: Dict[str, threading.Event] = {}
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._running: Dict[str, str] = {}  # task_id -> worker name
        self._stopping = threading.Event()
        self._workers = [threading.Thread(target=self._loop, name=f"{name}-worker-{i + 1}",
                                          kwargs={"worker_name": f"w{i + 1}"}, daemon=True)
                         for i in range(max(1, int(worker_count)))]
        for worker in self._workers:
            worker.start()

    # ---- 对外 API -------------------------------------------------------
    def submit(self, instruction: str, max_steps: int = 0,
               expected_files: Optional[List[str]] = None,
               output_dir: str = "", run_mode: str = "production") -> TaskRecord:
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError("instruction 不能为空")
        text = instruction.strip()
        if len(text) > MAX_INSTRUCTION_CHARS:
            raise ValueError(f"instruction 超过 {MAX_INSTRUCTION_CHARS} 字符")
        if type(max_steps) is not int or max_steps < 0:
            raise ValueError("max_steps 必须是非负整数")
        expected: List[str] = []
        for value in expected_files or []:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("expected_files 必须是非空字符串列表")
            expected.append(value.strip())
        if output_dir and (not isinstance(output_dir, str) or len(output_dir) > 1000):
            raise ValueError("output_dir 必须是路径字符串")
        if run_mode not in {"production", "local"}:
            raise ValueError("run_mode 只能是 production 或 local")
        inferred_dir, inferred_expected = infer_artifact_contract(text, output_dir, expected)
        output_dir = output_dir or inferred_dir
        if not expected:
            expected = inferred_expected
        record = TaskRecord(task_id=uuid.uuid4().hex[:12], instruction=text,
                            max_steps=max_steps, expected_files=expected,
                            output_dir=(output_dir or "").strip(), run_mode=run_mode)
        with self._lock:
            self._records[record.task_id] = record
            self._cancel[record.task_id] = threading.Event()
            self._done[record.task_id] = threading.Event()
            self._trim()
        self._queue.put(record.task_id)
        return record

    def get(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            return self._records.get(task_id)

    def list(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            records = list(self._records.values())[-max(1, min(int(limit), 100)):]
            return [record.to_dict() for record in reversed(records)]

    def cancel(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            record = self._records.get(task_id)
            if record is None:
                raise KeyError(task_id)
            if record.terminal:
                return {"task_id": task_id, "status": record.status, "cancel_requested": False,
                        "reason": "already_finished"}
            record.cancel_requested = True
            self._cancel[task_id].set()
            if record.status == "queued":
                record.status = "cancelled"
                record.finished_at = time.time()
                record.error = "cancelled_before_start"
                self._done[task_id].set()
            return {"task_id": task_id, "status": record.status, "cancel_requested": True,
                    "reason": "cancellation_requested"}

    def wait(self, task_id: str, timeout_seconds: float = 240.0) -> Dict[str, Any]:
        with self._lock:
            record = self._records.get(task_id)
            done = self._done.get(task_id)
        if record is None:
            raise KeyError(task_id)
        if done is not None:
            done.wait(max(0.0, float(timeout_seconds)))
        with self._lock:
            return record.to_dict()

    def latest(self, *, prefer_active: bool = True) -> Optional[TaskRecord]:
        """最近的任务；优先返回仍在运行/排队的任务。"""
        with self._lock:
            records = list(self._records.values())
            if prefer_active:
                active = [record for record in records if not record.terminal]
                if active:
                    return active[-1]
            return records[-1] if records else None

    def status(self) -> Dict[str, Any]:
        with self._lock:
            running = [self._records[tid] for tid in self._running
                       if (rec := self._records.get(tid)) is not None]
            queued = sum(1 for r in self._records.values() if r.status == "queued")
            return {
                "queue_depth": queued,
                "running_task": running[0].to_dict() if running else None,
                "running_tasks": [r.to_dict() for r in running],
                "workers": len(self._workers),
                "tasks": len(self._records),
                "worker_alive": all(w.is_alive() for w in self._workers),
            }

    def shutdown(self, timeout: float = 5.0) -> None:
        self._stopping.set()
        for _ in self._workers:
            self._queue.put(None)
        for worker in self._workers:
            worker.join(timeout=timeout)

    # ---- 内部 -----------------------------------------------------------
    def _progress(self, task_id: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            record = self._records.get(task_id)
            if record is not None and not record.terminal:
                record.progress.update(payload)

    def _loop(self, worker_name: str = "w1") -> None:
        while not self._stopping.is_set():
            try:
                task_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if task_id is None:
                break
            with self._lock:
                record = self._records.get(task_id)
                if record is None or record.status == "cancelled":
                    self._done.setdefault(task_id, threading.Event()).set()
                    continue
                record.status = "running"
                record.started_at = time.time()
                self._running[task_id] = worker_name
                cancel = self._cancel[task_id]
            try:
                result = self._run(record, cancel, lambda payload: self._progress(task_id, payload))
                with self._lock:
                    record.result = result
                    if cancel.is_set() or result.get("termination_reason") == "cancelled":
                        record.status = "cancelled"
                        record.error = "cancelled"
                    elif result.get("success"):
                        record.status = "succeeded"
                    else:
                        record.status = "failed"
                        record.error = str(result.get("error") or result.get("termination_reason")
                                           or "task_failed")[:500]
            except TaskCancelled:
                with self._lock:
                    record.status = "cancelled"
                    record.error = "cancelled"
                    record.result = {"success": False, "termination_reason": "cancelled",
                                     "answer": "任务已取消"}
            except Exception as exc:  # noqa: BLE001  任务失败不能拖垮 MCP 服务
                with self._lock:
                    record.status = "failed"
                    record.error = f"{type(exc).__name__}: {exc}"[:500]
                    record.result = {"success": False, "error": record.error,
                                     "termination_reason": "task_error"}
            finally:
                with self._lock:
                    if record.finished_at is None:
                        record.finished_at = time.time()
                    self._running.pop(task_id, None)
                    self._trim()
                self._done[task_id].set()

    def _trim(self) -> None:
        terminal = [tid for tid, rec in self._records.items() if rec.terminal]
        while len(self._records) > self._max_records and terminal:
            oldest = terminal.pop(0)
            self._records.pop(oldest, None)
            self._cancel.pop(oldest, None)
            self._done.pop(oldest, None)
