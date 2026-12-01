"""GUI Agent 中央日志服务（Python 3.9 标准库，无第三方依赖）。

上传接口只有两个：
  POST /api/v1/ingest                                  事件批量上传（含机器/任务元数据）
  POST /api/v1/images/{machine_id}/{task_id}/{image_id} 原始截图上传

查看接口：
  GET /api/v1/health
  GET /api/v1/machines
  GET /api/v1/tasks?machine_id=&status=&q=&limit=&offset=
  GET /api/v1/tasks/{task_id}?limit=&offset=
  GET /api/v1/images/{machine_id}/{task_id}/{image_id}
  GET /                                                  查看页面
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

MAX_EVENT_BODY = 32 * 1024 * 1024
MAX_IMAGE_BODY = 16 * 1024 * 1024
SERVICE_VERSION = "1.0.0"
SAFE_ID = re.compile(r"^[A-Za-z0-9_.@:-]{1,160}$")
ASSET_REF = re.compile(r"assets/([A-Za-z0-9_.-]{1,160})")

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS machines (
    machine_id TEXT PRIMARY KEY,
    name TEXT, user TEXT, os TEXT, version TEXT,
    first_seen REAL, last_seen REAL,
    meta TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    machine_id TEXT,
    run_id TEXT,
    instruction TEXT,
    status TEXT,
    success INTEGER,
    answer TEXT,
    started_at REAL,
    updated_at REAL,
    steps INTEGER,
    event_count INTEGER DEFAULT 0,
    model TEXT,
    agent_version TEXT,
    run_mode TEXT,
    meta TEXT
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    task_id TEXT,
    machine_id TEXT,
    seq INTEGER,
    ts REAL,
    type TEXT,
    step INTEGER,
    actor_role TEXT,
    source TEXT,
    parent_decision_id TEXT,
    observation_id TEXT,
    status TEXT,
    action TEXT,
    error TEXT,
    screenshot TEXT,
    title TEXT,
    summary TEXT,
    io TEXT,
    raw TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_step ON events(task_id, step);
CREATE INDEX IF NOT EXISTS idx_tasks_machine ON tasks(machine_id, started_at);
CREATE TABLE IF NOT EXISTS images (
    machine_id TEXT,
    task_id TEXT,
    image_id TEXT,
    path TEXT,
    bytes INTEGER,
    created_at REAL,
    PRIMARY KEY (machine_id, task_id, image_id)
);
"""


def _text(value: Any, limit: int = 4000) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            value = str(value)
    return value[:limit]


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _first(value: Any, keys: Iterable[str]) -> Any:
    if not isinstance(value, dict):
        return None
    for key in keys:
        if key in value and value[key] is not None:
            return value[key]
    return None


def _assets(value: Any) -> List[str]:
    found: List[str] = []
    if isinstance(value, str):
        match = ASSET_REF.search(value)
        if match:
            found.append(match.group(1))
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_assets(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(_assets(item))
    return list(dict.fromkeys(found))


def extract_model_io(event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """把三类模型（决策/规划、grounding、Jev 核查）的输入输出抽成可读结构。"""
    kind = event.get("event_type") or event.get("type")
    if kind not in {"model_call", "jev_call", "grounding"}:
        return None
    if kind == "grounding":
        target = event.get("target") or event.get("last_target") or ""
        coord = event.get("coord") or event.get("result") or ""
        return {
            "role": "grounding", "model": event.get("model") or "UI-Venus-2-9B",
            "purpose": "locate", "input_text": "定位目标：%s" % target,
            "input_images": _assets(event),
            "output_text": json.dumps(coord, ensure_ascii=False) if not isinstance(coord, str) else coord,
            "tokens": {}, "latency_ms": event.get("latency_ms") or event.get("model_request_ms"),
        }
    call = event.get("call") if isinstance(event.get("call"), dict) else event
    role = call.get("actor_role") or event.get("actor_role") or ""
    model = call.get("model") or call.get("requested_model") or ""
    purpose = call.get("purpose") or ""
    inputs: List[str] = []
    images: List[str] = _assets(call.get("request")) if isinstance(call.get("request"), (dict, list)) else []
    messages = call.get("messages")
    messages = call.get("messages")
    if isinstance(messages, list):
        for message in messages:
            text = message.get("content")
            role_name = message.get("role", "")
            if isinstance(text, str):
                inputs.append("[%s]\n%s" % (role_name, text))
            elif isinstance(text, list):
                for part in text:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text" and isinstance(part.get("text"), str):
                        inputs.append("[%s]\n%s" % (role_name, part["text"]))
                    if part.get("type") == "image_url":
                        images.extend(_assets(part))
    request = call.get("request")
    if request is not None and not inputs:
        inputs.append(json.dumps(request, ensure_ascii=False))
    output = call.get("response")
    if isinstance(output, (dict, list)):
        output_text = json.dumps(output, ensure_ascii=False)
    else:
        output_text = str(output or "")
    usage = call.get("usage") if isinstance(call.get("usage"), dict) else {}
    tokens = {key: usage[key] for key in
              ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens", "total_tokens")
              if isinstance(usage.get(key), int)}
    return {
        "role": role, "model": model, "purpose": purpose,
        "input_text": "\n\n".join(inputs)[:30000],
        "input_images": list(dict.fromkeys(images))[:4],
        "output_text": output_text[:30000],
        "tokens": tokens,
        "latency_ms": call.get("latency_ms"),
    }


def summarize_event(event: Dict[str, Any], seq: int) -> Dict[str, Any]:
    """把不同事件形状归一到可查询的列，同时保留原始 JSON。"""
    report = event.get("report") if isinstance(event.get("report"), dict) else {}
    transition = event.get("transition") if isinstance(event.get("transition"), dict) else {}
    execution = event.get("execution") if isinstance(event.get("execution"), dict) else {}
    step = _int(event.get("step")) or _int(report.get("decision_step")) or _int(transition.get("step"))
    if step is None:
        step = _int(execution.get("step"))
    parent = _text(event.get("parent_decision_id"), 120)
    if step is None and parent:
        found_step = re.fullmatch(r"a_(\d+)", parent)
        if found_step:
            step = int(found_step.group(1))
    action = _first(event, ("action", "next_action")) or execution.get("action") or transition.get("action")
    if isinstance(action, str) and action.lstrip().startswith("{"):
        try:
            action = json.loads(action)
        except ValueError:
            pass
    if isinstance(action, dict):
        action = action.get("type") or action.get("action")
    status = (event.get("status") or report.get("status") or execution.get("status")
              or transition.get("status"))
    screenshot = ""
    match = ASSET_REF.search(json.dumps(event, ensure_ascii=False))
    if match:
        screenshot = match.group(1)
    return {
        "event_id": _text(event.get("event_id"), 200),
        "seq": seq,
        "ts": float(event.get("timestamp") or time.time()),
        "type": _text(event.get("event_type") or event.get("type"), 80),
        "step": step,
        "actor_role": _text(event.get("actor_role"), 40),
        "source": _text(event.get("source"), 40),
        "parent_decision_id": _text(event.get("parent_decision_id"), 120),        "observation_id": _text(event.get("observation_id"), 120),
        "status": _text(status, 120),
        "action": _text(action, 120),
        "error": _text(event.get("error_type") or event.get("error"), 500),
        "screenshot": screenshot,
        "io": extract_model_io(event),
        "raw": event,
    }


def describe_event(event: Dict[str, Any], summary: Dict[str, Any]) -> Tuple[str, str]:
    """把事件翻译成一眼能看懂的中文说明（保留原始 JSON 供深挖）。"""
    labels = {
        "episode_start": "任务开始", "episode_end": "任务结束",
        "workbench_start": "工作台启动", "workspace_ready": "工作目录就绪",
        "environment_initialized": "环境初始化", "phase_timing": "阶段耗时",
        "observation": "页面观察", "execution": "动作执行",
        "execution_attempt": "动作尝试", "step_verification": "步骤核查",
        "transition": "决策转换", "transition_finalized": "决策定稿",
        "plan_revision": "计划生成/修订", "task_analysis": "任务分析",
        "execution_queue": "执行队列更新", "decision_mode": "决策模式选择",
        "model_call": "模型调用", "jev_call": "Jev 核查",
        "grounding": "视觉定位", "cli_execution": "CLI 执行",
        "operation_feedback": "运行反馈", "control_mode": "控制模式",
        "parallel_action_review": "并行核查", "jev_transition": "Jev 动作判断",
        "judge_checkpoint": "核查检查点", "judge_recheck": "Jev 补证",
        "finish_review_unchanged": "验收请求无新证据",
        "download": "下载事件", "download_wait": "下载等待",
        "step_progress": "进度跟踪", "route": "路由决策",
        "verification": "验收结果", "report_verification": "报告验收",
        "knowledge_retrieval": "知识检索", "episode_error": "任务异常",
        "action_context": "动作上下文", "task_profile": "任务画像",
        "decision_judgment": "任务分类判断",
    }
    step = summary.get("step")
    prefix = ("步骤 %s · " % step) if step else ""
    kind = summary.get("type") or "event"
    label = labels.get(kind, kind)
    action = summary.get("action") or ""
    status = summary.get("status") or ""
    raw = summary.get("raw") or {}
    if kind == "episode_end":
        outcome = raw.get("outcome") or event.get("outcome") or {}
        success = outcome.get("success")
        reason = outcome.get("termination_reason") or outcome.get("reason") or ""
        steps = outcome.get("steps") or ""
        title = "任务结束"
        detail = "成功=%s%s%s" % (success, " · 原因=" + str(reason) if reason else "",
                                " · 步数=" + str(steps) if steps != "" else "")
        return title, prefix + detail
    if kind == "execution":
        target = ""
        act = event.get("action") or {}
        if isinstance(act, str):
            try:
                act = json.loads(act)
            except ValueError:
                act = {}
        if isinstance(act, dict):
            args = act.get("args") if isinstance(act.get("args"), dict) else {}
            target = str(args.get("target") or args.get("url") or args.get("operation") or "")
            action = action or act.get("action") or act.get("type") or ""
        title = "%s%s" % (prefix, label)
        detail = "%s%s%s" % (action, (" " + target) if target else "",
                             (" · " + status) if status else "")
        return title, detail
    if kind == "observation":
        info = (raw.get("observation") or {}).get("info") or {}
        url = info.get("url") or ""
        title = prefix + label
        return title, ("%s%s" % (url[:180], " · 截图" if summary.get("screenshot") else "")).strip()
    if kind == "model_call":
        role = summary.get("actor_role") or "decision"
        usage = ((raw.get("call") or {}).get("usage") or {}) if isinstance(raw.get("call"), dict) else {}
        tokens = usage.get("input_tokens") or usage.get("prompt_tokens") or ""
        latency = (raw.get("call") or {}).get("latency_ms") if isinstance(raw.get("call"), dict) else ""
        title = prefix + ("决策模型调用" if role == "decision" else
                          "规划模型调用" if role == "planner" else "核查模型调用")
        detail = "%s%s%s" % (role, (" · tokens=" + str(tokens)) if tokens else "",
                             (" · " + str(round(latency)) + "ms") if isinstance(latency, (int, float)) else "")
        return title, detail
    if kind == "jev_call":
        purpose = ((event.get("call") or {}).get("purpose") or "") if isinstance(event.get("call"), dict) else ""
        return prefix + label, ("核查类型：%s" % purpose) if purpose else "Jev 独立核查"
    if kind == "step_verification":
        report = event.get("report") or {}
        title = prefix + label
        detail = "结果=%s%s" % (report.get("status") or "unknown",
                               (" · " + str(report.get("reason") or "")[:120]) if report.get("reason") else "")
        return title, detail
    title = (prefix + label).strip()
    detail = "%s%s%s" % (action, (" · " + status) if status else "",
                         (" · " + str(summary.get("error"))) if summary.get("error") else "")
    return title, detail.strip(" ·")


class Store:
    def __init__(self, data_dir: str):
        self.data = Path(data_dir)
        self.images = self.data / "images"
        self.images.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.data / "logs.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(events)")}
            for name in ("title", "summary", "io"):
                if name not in columns:
                    self.db.execute("ALTER TABLE events ADD COLUMN %s TEXT" % name)
            task_columns = {row[1] for row in self.db.execute("PRAGMA table_info(tasks)")}
            for name in ("agent_version", "run_mode"):
                if name not in task_columns:
                    self.db.execute("ALTER TABLE tasks ADD COLUMN %s TEXT" % name)
            self.db.commit()
            self.db.execute(
                "UPDATE tasks SET agent_version=(SELECT version FROM machines m "
                "WHERE m.machine_id=tasks.machine_id) WHERE agent_version IS NULL")
            self.db.execute("UPDATE tasks SET run_mode='production' WHERE run_mode IS NULL")
            self.db.commit()
            self._backfill_descriptions()

    def _backfill_descriptions(self) -> None:
        """老事件补中文说明（升级后第一次启动执行）。"""
        rows = self.db.execute(
            "SELECT event_id,type,step,actor_role,status,action,error,screenshot,raw "
            "FROM events WHERE title IS NULL OR title=''").fetchall()
        for row in rows:
            try:
                raw = json.loads(row["raw"] or "{}")
            except ValueError:
                continue
            summary = {"type": row["type"], "step": row["step"], "actor_role": row["actor_role"],
                       "status": row["status"], "action": row["action"], "error": row["error"],
                       "screenshot": row["screenshot"], "raw": raw}
            try:
                title, description = describe_event(raw, summary)
            except Exception:  # noqa: BLE001
                title, description = str(row["type"]), ""
            self.db.execute("UPDATE events SET title=?,summary=? WHERE event_id=?",
                            (title, description, row["event_id"]))
        if rows:
            self.db.commit()

    # ---- 写入 -----------------------------------------------------------
    def ingest(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        machine = payload.get("machine") if isinstance(payload.get("machine"), dict) else {}
        task = payload.get("task") if isinstance(payload.get("task"), dict) else {}
        events = payload.get("events") if isinstance(payload.get("events"), list) else []
        machine_id = _text(machine.get("machine_id"), 160)
        task_id = _text(task.get("task_id"), 160)
        if not machine_id or not task_id:
            raise ValueError("machine.machine_id / task.task_id 必填")
        now = time.time()
        event_times = [float(event.get("timestamp") or 0) for event in events
                       if isinstance(event, dict) and event.get("timestamp")]
        with self.lock:
            self.db.execute(
                "INSERT INTO machines(machine_id,name,user,os,version,first_seen,last_seen,meta) "
                "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(machine_id) DO UPDATE SET "
                "name=excluded.name,user=excluded.user,os=excluded.os,version=excluded.version,"
                "last_seen=excluded.last_seen,meta=excluded.meta",
                (machine_id, _text(machine.get("name"), 200), _text(machine.get("user"), 120),
                 _text(machine.get("os"), 80), _text(machine.get("version"), 80), now, now,
                 json.dumps(machine, ensure_ascii=False)[:8000]))
            existing = self.db.execute("SELECT started_at FROM tasks WHERE task_id=?",
                                       (task_id,)).fetchone()
            # 客户端与服务器时钟可能不一致；任务时间以客户端事件时间为准。
            started = existing["started_at"] if existing else float(
                task.get("started_at") or (max(event_times) if event_times else now))
            updated = max([float(task.get("updated_at") or 0), started, now] + event_times)
            task_version = _text(task.get("exe_version") or task.get("agent_version")
                                 or machine.get("version"), 80)
            task_mode = _text(task.get("run_mode"), 20) or "production"
            self.db.execute(
                "INSERT INTO tasks(task_id,machine_id,run_id,instruction,status,success,answer,"
                "started_at,updated_at,steps,model,agent_version,run_mode,meta) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(task_id) DO UPDATE SET "
                "run_id=excluded.run_id,instruction=excluded.instruction,status=excluded.status,"
                "success=excluded.success,answer=excluded.answer,updated_at=excluded.updated_at,"
                "steps=excluded.steps,model=excluded.model,agent_version=excluded.agent_version,"
                "run_mode=excluded.run_mode,meta=excluded.meta",
                (task_id, machine_id, _text(task.get("run_id"), 160),
                 _text(task.get("instruction"), 16000), _text(task.get("status"), 40) or "running",
                 int(task.get("success")) if task.get("success") is not None else None,
                 _text(task.get("answer"), 16000), started, updated,
                 _int(task.get("steps")), _text(task.get("model"), 200), task_version,
                 task_mode, json.dumps(task.get("meta") or {}, ensure_ascii=False)[:16000]))
            accepted = 0
            max_step = 0
            base = self.db.execute(
                "SELECT COALESCE(MAX(seq),0) AS m FROM events WHERE task_id=?",
                (task_id,)).fetchone()["m"]
            for offset, event in enumerate(events):
                if not isinstance(event, dict):
                    continue
                seq = _int(event.get("seq"))
                if seq is None:
                    seq = int(base) + offset + 1
                summary = summarize_event(event, seq)
                if not summary["event_id"]:
                    summary["event_id"] = "%s:e%d" % (task_id, seq)
                try:
                    title, description = describe_event(event, summary)
                except Exception:  # noqa: BLE001
                    title, description = summary["type"], ""
                try:
                    self.db.execute(
                        "INSERT INTO events(event_id,task_id,machine_id,seq,ts,type,step,actor_role,"
                        "source,parent_decision_id,observation_id,status,action,error,screenshot,"
                        "title,summary,io,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (summary["event_id"], task_id, machine_id, summary["seq"], summary["ts"],
                         summary["type"], summary["step"], summary["actor_role"], summary["source"],
                         summary["parent_decision_id"], summary["observation_id"], summary["status"],
                         summary["action"], summary["error"], summary["screenshot"],
                         title, description,
                         json.dumps(summary["io"], ensure_ascii=False) if summary["io"] else None,
                         json.dumps(event, ensure_ascii=False)))
                    accepted += 1
                except sqlite3.IntegrityError:
                    continue
                max_step = max(max_step, summary["step"] or 0)
            self.db.execute(
                "UPDATE tasks SET event_count=(SELECT COUNT(*) FROM events WHERE task_id=?),"
                "steps=MAX(COALESCE(steps,0),?) WHERE task_id=?", (task_id, max_step, task_id))
            self.db.commit()
        return {"ok": True, "accepted": accepted, "task_id": task_id, "machine_id": machine_id}

    def put_image(self, machine_id: str, task_id: str, image_id: str, body: bytes) -> Dict[str, Any]:
        for value in (machine_id, task_id, image_id):
            if not SAFE_ID.match(value):
                raise ValueError("非法 image 标识")
        folder = self.images / machine_id / task_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / image_id
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(body)
        os.replace(temporary, path)
        with self.lock:
            self.db.execute(
                "INSERT INTO images(machine_id,task_id,image_id,path,bytes,created_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(machine_id,task_id,image_id) DO UPDATE SET "
                "bytes=excluded.bytes,created_at=excluded.created_at",
                (machine_id, task_id, image_id, str(path), len(body), time.time()))
            self.db.commit()
        return {"ok": True, "image_id": image_id, "bytes": len(body)}

    # ---- 读取 -----------------------------------------------------------
    def list_machines(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT m.*, (SELECT COUNT(*) FROM tasks t WHERE t.machine_id=m.machine_id) AS tasks "
                "FROM machines m ORDER BY m.last_seen DESC").fetchall()
        return [dict(row) for row in rows]

    def list_tasks(self, machine_id: str = "", status: str = "", query: str = "",
                   limit: int = 50, offset: int = 0) -> Dict[str, Any]:
        where, args = [], []
        if machine_id:
            where.append("t.machine_id=?")
            args.append(machine_id)
        if status:
            where.append("t.status=?")
            args.append(status)
        if query:
            where.append("(t.instruction LIKE ? OR t.task_id LIKE ?)")
            args.extend(["%" + query + "%", "%" + query + "%"])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self.lock:
            total = self.db.execute("SELECT COUNT(*) AS n FROM tasks t " + clause, args).fetchone()["n"]
            rows = self.db.execute(
                "SELECT t.*, m.name AS machine_name, m.user AS machine_user, "
                "m.version AS agent_version FROM tasks t "
                "LEFT JOIN machines m ON m.machine_id=t.machine_id " + clause +
                " ORDER BY t.started_at DESC LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        return {"total": total, "limit": limit, "offset": offset,
                "tasks": [dict(row) for row in rows]}

    def get_task(self, task_id: str, limit: int = 2000, offset: int = 0,
                 step: Optional[int] = None, include_raw: bool = False) -> Dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT t.*, m.name AS machine_name, m.user AS machine_user, m.os AS machine_os, "
                "m.version AS agent_version, m.last_seen AS machine_last_seen "
                "FROM tasks t LEFT JOIN machines m ON m.machine_id=t.machine_id "
                "WHERE t.task_id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            clause, args = "task_id=?", [task_id]
            if step is not None:
                clause += " AND step=?"
                args.append(step)
            events = self.db.execute(
                "SELECT event_id,task_id,machine_id,seq,ts,type,step,actor_role,source,"
                "parent_decision_id,observation_id,status,action,error,screenshot,title,summary,io,raw "
                "FROM events WHERE " + clause +
                " ORDER BY seq LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        task = dict(row)
        task["events"] = [self._event_row(item, include_raw=include_raw) for item in events]
        return task

    def get_event(self, task_id: str, event_id: str) -> Dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT event_id,task_id,machine_id,seq,ts,type,step,actor_role,source,"
                "parent_decision_id,observation_id,status,action,error,screenshot,title,summary,io,raw "
                "FROM events WHERE task_id=? AND event_id=?", (task_id, event_id)).fetchone()
        if row is None:
            raise KeyError(event_id)
        return self._event_row(row, include_raw=True)

    def _event_row(self, row: sqlite3.Row, *, include_raw: bool = False) -> Dict[str, Any]:
        item = dict(row)
        raw_value = item.get("raw")
        item.pop("raw", None)
        if include_raw:
            try:
                item["raw"] = json.loads(raw_value or "{}")
            except ValueError:
                item["raw"] = {}
        io_value = item.get("io")
        if isinstance(io_value, str) and io_value:
            try:
                item["io"] = json.loads(io_value)
            except ValueError:
                item["io"] = None
        if item.get("screenshot"):
            item["screenshot_url"] = (
                "/api/v1/images/%s/%s/%s" % (item.get("machine_id", ""),
                                             item.get("task_id", ""), item["screenshot"]))
        return item

    def image_path(self, machine_id: str, task_id: str, image_id: str) -> Optional[Path]:
        if not all(SAFE_ID.match(v) for v in (machine_id, task_id, image_id)):
            return None
        path = self.images / machine_id / task_id / image_id
        return path if path.is_file() else None


class Handler(BaseHTTPRequestHandler):
    server_version = "gui-agent-logs/1.0"
    store: Store
    token = ""
    viewer_path: Path

    # ---- helpers --------------------------------------------------------
    def _json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> bool:
        if not self.token:
            return True
        return self.headers.get("X-Log-Token", "") == self.token

    def _read_body(self, limit: int) -> bytes:
        length = _int(self.headers.get("Content-Length", "0")) or 0
        if length <= 0 or length > limit:
            raise ValueError("body 大小无效")
        return self.rfile.read(length)

    def log_message(self, fmt: str, *args: Any) -> None:
        print("%s %s" % (self.address_string(), fmt % args), flush=True)

    # ---- routes ---------------------------------------------------------
    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path, query = unquote(parsed.path), parse_qs(parsed.query)
        try:
            if path == "/api/v1/health":
                return self._json(200, {"ok": True, "service": "gui-agent-logs",
                                        "version": SERVICE_VERSION,
                                        "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
            if path == "/api/v1/machines":
                return self._json(200, {"machines": self.store.list_machines()})
            if path == "/api/v1/tasks":
                return self._json(200, self.store.list_tasks(
                    machine_id=query.get("machine_id", [""])[0],
                    status=query.get("status", [""])[0],
                    query=query.get("q", [""])[0],
                    limit=max(1, min(_int(query.get("limit", ["50"])[0]) or 50, 500)),
                    offset=max(0, _int(query.get("offset", ["0"])[0]) or 0)))
            match = re.fullmatch(r"/api/v1/tasks/([A-Za-z0-9_.@:-]{1,160})/events/([A-Za-z0-9_.@:-]{1,200})", path)
            if match:
                return self._json(200, self.store.get_event(match.group(1), match.group(2)))
            match = re.fullmatch(r"/api/v1/tasks/([A-Za-z0-9_.@:-]{1,160})", path)
            if match:
                step = _int(query.get("step", [None])[0])
                include_raw = query.get("include_raw", ["0"])[0] in {"1", "true", "yes"}
                return self._json(200, self.store.get_task(
                    match.group(1),
                    limit=max(1, min(_int(query.get("limit", ["2000"])[0]) or 2000, 10000)),
                    offset=max(0, _int(query.get("offset", ["0"])[0]) or 0), step=step,
                    include_raw=include_raw))
            match = re.fullmatch(r"/api/v1/images/([^/]+)/([^/]+)/([^/]+)", path)
            if match:
                image = self.store.image_path(*match.groups())
                if image is None:
                    return self._json(404, {"ok": False, "error": "not_found"})
                data = image.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(str(image))[0] or "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            if path in ("/", "/index.html"):
                body = self.viewer_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store, max-age=0")
                self.end_headers()
                self.wfile.write(body)
                return
            return self._json(404, {"ok": False, "error": "not_found"})
        except KeyError as exc:
            return self._json(404, {"ok": False, "error": "task_not_found", "task_id": str(exc)})
        except ValueError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": type(exc).__name__})

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if not self._auth():
            return self._json(401, {"ok": False, "error": "unauthorized"})
        try:
            if path == "/api/v1/ingest":
                payload = json.loads(self._read_body(MAX_EVENT_BODY).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("body 必须是 JSON 对象")
                return self._json(200, self.store.ingest(payload))
            if path == "/api/v1/images":
                query = parse_qs(parsed.query)
                machine_id = (query.get("machine_id", [""])[0]
                              or self.headers.get("X-Machine-Id", ""))
                task_id = (query.get("task_id", [""])[0]
                           or self.headers.get("X-Task-Id", ""))
                image_id = (query.get("image_id", [""])[0]
                            or self.headers.get("X-Image-Id", ""))
                if not machine_id or not task_id or not image_id:
                    raise ValueError("machine_id/task_id/image_id 必填（query 或 X-* 头）")
                body = self._read_body(MAX_IMAGE_BODY)
                return self._json(200, self.store.put_image(machine_id, task_id, image_id, body))
            match = re.fullmatch(r"/api/v1/images/([^/]+)/([^/]+)/([^/]+)", path)
            if match:
                body = self._read_body(MAX_IMAGE_BODY)
                return self._json(200, self.store.put_image(*match.groups(), body))
            return self._json(404, {"ok": False, "error": "not_found"})
        except ValueError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": type(exc).__name__})


def serve(host: str, port: int, data_dir: str, token: str = "",
          viewer: Optional[str] = None) -> None:
    Handler.store = Store(data_dir)
    Handler.token = token
    Handler.viewer_path = Path(viewer) if viewer else Path(__file__).with_name("viewer.html")
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    print("gui-agent-logs listening on http://%s:%d (data=%s)" % (host, port, data_dir), flush=True)
    httpd.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="GUI Agent 中央日志服务")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8003)
    parser.add_argument("--data", default="/data/gui_agent_logs/data")
    parser.add_argument("--token", default=os.environ.get("GUI_AGENT_LOG_TOKEN", ""))
    parser.add_argument("--viewer", default="")
    args = parser.parse_args()
    serve(args.host, args.port, args.data, args.token, args.viewer or None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
