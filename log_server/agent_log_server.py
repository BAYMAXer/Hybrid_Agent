"""GUI Agent 中央日志服务（Python 3.9 标准库，无第三方依赖）。

上传接口只有两个：
  POST /api/v1/ingest                                  事件批量上传（含机器/任务元数据）
  POST /api/v1/images/{machine_id}/{task_id}/{image_id} 原始截图上传

发布制品接口（release）：
  POST /api/v1/release/upload?filename=x.whl           上传 wheel/zip（X-Log-Token 认证）
  GET  /api/v1/release/list                            制品列表（名称/大小/时间/sha256）
  GET  /api/v1/release/latest                          最新制品信息
  GET  /api/v1/release/download/<filename>             下载制品（免认证，uvx 无头拉取）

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
import gzip
import hashlib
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
# wheel ~0.6MB、分发 zip ~85MB；留足余量。
MAX_RELEASE_BODY = 200 * 1024 * 1024
RELEASE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,200}$")
RELEASE_EXT = (".whl", ".zip", ".tar.gz", ".tgz", ".gz")
# 索引页下载链接写死网关完整地址（外部 uvx 无头拉取的唯一入口）。
RELEASE_DOWNLOAD_BASE = "https://knowledge-a-net.his.huawei.com/GUIAgent"
SERVICE_VERSION = "2.1.0"
SAFE_ID = re.compile(r"^[A-Za-z0-9_.@:-]{1,160}$")
ASSET_REF = re.compile(r"assets/([A-Za-z0-9_.-]{1,160})")
TERMINATION = re.compile(r"原因=([A-Za-z0-9_]+)")

# 模型调用类事件：看板“看模型”的主对象。
MODEL_EVENT_TYPES = ("model_call", "jev_call", "grounding")
# 高频过程事件：默认折叠，避免把人类阅读轨迹淹没在噪声里。
NOISE_EVENT_TYPES = {
    "phase_timing", "step_progress", "execution_queue", "action_context", "route",
    "decision_mode", "parallel_action_review", "parallel_preparation",
    "environment_initialized", "workbench_start", "workspace_ready", "control_mode",
    "replan_context", "replan_strategy", "framework_wait",
}
ROLE_LABELS = {
    "decision": "决策", "planner": "规划", "verifier": "核查", "grounding": "定位",
    "grounder": "定位", "verification": "验收", "jev": "Jev",
}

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


# ---- 看板用的轻量视图 ---------------------------------------------------

def _json_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _strip_fence(text: str) -> str:
    """模型输出偶尔带 ```json 围栏，剥掉后再解析。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def decision_view(text: str) -> Dict[str, str]:
    """从决策模型输出里抽出“模型想干什么”的一句话。"""
    data = _json_value(_strip_fence(_text(text, 60000)))
    if not isinstance(data, dict):
        return {}
    action = data.get("next_action")
    if isinstance(action, str):
        action = _json_value(_strip_fence(action)) or {"type": action}
    action = action if isinstance(action, dict) else {}
    summary = data.get("summary") or data.get("reasoning") or data.get("thought") or ""
    target = action.get("target") or action.get("url") or action.get("answer") or ""
    return {
        "summary": _text(summary, 400),
        "action": _text(action.get("type"), 60),
        "target": _text(target, 200),
    }


def io_tokens(io: Optional[Dict[str, Any]]) -> Tuple[int, int]:
    tokens = io.get("tokens") if isinstance(io, dict) and isinstance(io.get("tokens"), dict) else {}
    raw_in = tokens.get("prompt_tokens") or tokens.get("input_tokens") or 0
    raw_out = tokens.get("completion_tokens") or tokens.get("output_tokens") or 0
    try:
        return int(raw_in), int(raw_out)
    except (TypeError, ValueError):
        return 0, 0


def io_excerpt(io: Optional[Dict[str, Any]]) -> str:
    """模型调用一行的摘要：决策看“想干什么”，核查看结论，定位看目标。"""
    if not isinstance(io, dict):
        return ""
    role = (io.get("role") or "").lower()
    text = io.get("output_text") or ""
    if role in ("decision", "planner"):
        view = decision_view(text)
        if view.get("summary"):
            return view["summary"][:200]
    data = _json_value(_strip_fence(_text(text, 60000)))
    if isinstance(data, dict):
        status = data.get("status") or ""
        answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
        labels = []
        for key, value in list(answers.items())[:3]:
            if isinstance(value, dict):
                label = value.get("label") or value.get("choice") or ""
                if label:
                    labels.append("%s=%s" % (key, label))
        if status or labels:
            return ("%s%s" % (status, (" · " + " ".join(labels)) if labels else ""))[:200]
    return _text(text, 200)


def event_brief(row: Dict[str, Any], io: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """事件列表里一行的紧凑表示（不含 raw / 完整 io）。"""
    role = (io or {}).get("role") or ""
    item = {
        "id": row.get("event_id"),
        "seq": row.get("seq"),
        "ts": row.get("ts"),
        "type": row.get("type"),
        "step": row.get("step"),
        "status": row.get("status") or "",
        "action": row.get("action") or "",
        "error": row.get("error") or "",
        "summary": row.get("summary") or "",
        "shot": row.get("screenshot") or "",
        "role": role,
    }
    if row.get("screenshot"):
        item["shot_url"] = "/api/v1/images/%s/%s/%s" % (
            row.get("machine_id", ""), row.get("task_id", ""), row["screenshot"])
    return item


class Store:
    def __init__(self, data_dir: str):
        self.data = Path(data_dir)
        self.images = self.data / "images"
        self.images.mkdir(parents=True, exist_ok=True)
        self.releases = self.data / "releases"
        self.releases.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.data / "logs.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.cache_lock = threading.Lock()
        self._cache: Dict[Any, Tuple[float, Any]] = {}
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

    # ---- 发布制品（release） --------------------------------------------
    def put_release(self, filename: str, body: bytes) -> Dict[str, Any]:
        """上传发布制品（wheel/zip）；同名覆盖，原子落盘，返回 sha256。"""
        if not RELEASE_NAME.match(filename or ""):
            raise ValueError("非法制品文件名")
        if not filename.endswith(RELEASE_EXT):
            raise ValueError("仅支持 %s 制品" % "/".join(RELEASE_EXT))
        path = self.releases / filename
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(body)
        os.replace(temporary, path)
        digest = hashlib.sha256(body).hexdigest()
        return {"ok": True, "filename": filename, "bytes": len(body),
                "sha256": digest, "url": "/api/v1/release/download/" + filename}

    def list_releases(self) -> List[Dict[str, Any]]:
        items = []
        for path in sorted(self.releases.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            stat = path.stat()
            items.append({"filename": path.name, "bytes": stat.st_size,
                          "modified_at": stat.st_mtime,
                          "url": "/api/v1/release/download/" + path.name})
        return items

    def release_path(self, filename: str) -> Optional[Path]:
        if not RELEASE_NAME.match(filename or ""):
            return None
        path = self.releases / filename
        return path if path.is_file() else None

    def latest_release(self, suffix: str = ".whl") -> Optional[Path]:
        """最新的指定类型制品（按修改时间）；无制品返回 None。"""
        candidates = [p for p in self.releases.iterdir()
                      if p.is_file() and p.name.endswith(suffix) and not p.name.endswith(".tmp")]
        if not candidates:
            return None
        return max(candidates, key=lambda p: p.stat().st_mtime)

    def index_page(self) -> str:
        """PEP 503 简单索引：uv/pip 据此自动解析最新版本，无需在 URL 里写版本。

        下载链接写死网关完整 URL（https://knowledge-a-net.his.huawei.com/...）：
        索引可能从网关域名访问，相对路径会拼错域名（实测 404），
        绝对 URL 任何访问入口都直接可用。
        """
        base = RELEASE_DOWNLOAD_BASE
        wheels = sorted(p.name for p in self.releases.iterdir()
                        if p.is_file() and p.name.endswith(".whl"))
        links = "\n".join(
            '    <a href="%s/release/download/%s">%s</a>' % (base, name, name)
            for name in wheels)
        return ("<!DOCTYPE html><html><head><title>gui-agent releases</title></head>"
                "<body>\n%s\n</body></html>" % links)

    # ---- 读取 -----------------------------------------------------------
    def list_machines(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT m.*, (SELECT COUNT(*) FROM tasks t WHERE t.machine_id=m.machine_id) AS tasks "
                "FROM machines m ORDER BY m.last_seen DESC").fetchall()
        return [dict(row) for row in rows]

    def list_tasks(self, machine_id: str = "", status: str = "", query: str = "",
                   limit: int = 50, offset: int = 0, run_mode: str = "",
                   brief: bool = False) -> Dict[str, Any]:
        where, args = [], []
        if machine_id:
            where.append("t.machine_id=?")
            args.append(machine_id)
        if status:
            where.append("t.status=?")
            args.append(status)
        if run_mode:
            where.append("t.run_mode=?")
            args.append(run_mode)
        if query:
            where.append("(t.instruction LIKE ? OR t.task_id LIKE ? OR m.name LIKE ?)")
            args.extend(["%" + query + "%", "%" + query + "%", "%" + query + "%"])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self.lock:
            total = self.db.execute(
                "SELECT COUNT(*) AS n FROM tasks t "
                "LEFT JOIN machines m ON m.machine_id=t.machine_id " + clause,
                args).fetchone()["n"]
            rows = self.db.execute(
                "SELECT t.*, m.name AS machine_name, m.user AS machine_user, "
                "COALESCE(t.agent_version, m.version) AS agent_version FROM tasks t "
                "LEFT JOIN machines m ON m.machine_id=t.machine_id " + clause +
                " ORDER BY t.started_at DESC LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        tasks = []
        usage = self._task_usage() if brief else {}
        outcomes = self._episode_outcomes() if brief else {}
        for row in rows:
            item = dict(row)
            if brief:
                item["instruction"] = _text(item.get("instruction"), 240)
                item.pop("meta", None)
                # 列表带结果摘要：看板一眼可见“任务完成，文件已存入…”
                item["answer"] = _text(item.get("answer"), 200)
                stats = usage.get(item["task_id"]) or {}
                item["model_calls"] = stats.get("calls", 0)
                item["tokens"] = stats.get("tokens", 0)
                episode = outcomes.get(item["task_id"]) or {}
                item["outcome_failed"] = bool(episode.get("failed"))
                item["outcome_reason"] = episode.get("reason") or ""
            item["duration_s"] = round((item.get("updated_at") or 0) - (item.get("started_at") or 0), 1)
            tasks.append(item)
        return {"total": total, "limit": limit, "offset": offset, "tasks": tasks}

    # ---- 聚合 / 洞察 -----------------------------------------------------
    def _cache_get(self, key: Any, ttl: float) -> Any:
        now = time.time()
        with self.cache_lock:
            hit = self._cache.get(key)
            if hit and hit[0] > now:
                return hit[1]
        return None

    def _cache_put(self, key: Any, value: Any, ttl: float) -> Any:
        with self.cache_lock:
            if len(self._cache) > 96:
                now = time.time()
                for stale in [k for k, v in self._cache.items() if v[0] <= now][:48]:
                    self._cache.pop(stale, None)
            self._cache[key] = (time.time() + ttl, value)
        return value

    def _episode_outcomes(self) -> Dict[str, Dict[str, Any]]:
        """每个任务的 episode 结论（成功/失败/原因），缓存 45s。

        客户端上报的 status 可能和 episode 真实结论不一致：任务列表显示 succeeded，
        但结束事件里 success=False。看板要把这种“假成功”单独暴露出来。
        """
        cached = self._cache_get("episode_outcomes", 45)
        if cached is not None:
            return cached
        with self.lock:
            rows = self.db.execute(
                "SELECT task_id, summary FROM events WHERE type='episode_end'").fetchall()
        result: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            summary = row["summary"] or ""
            match = TERMINATION.search(summary)
            result[row["task_id"]] = {
                "failed": "成功=False" in summary,
                "success": "成功=True" in summary,
                "reason": match.group(1) if match else "",
            }
        return self._cache_put("episode_outcomes", result, 45)

    def _task_usage(self) -> Dict[str, Dict[str, int]]:
        """每个任务累计的模型调用次数与 token（查询结果缓存 60s，用于任务列表）。"""
        cached = self._cache_get("task_usage", 60)
        if cached is not None:
            return cached
        with self.lock:
            rows = self.db.execute(
                "SELECT task_id, COUNT(*) AS calls, "
                "SUM(COALESCE(json_extract(io,'$.tokens.prompt_tokens'), "
                "             json_extract(io,'$.tokens.input_tokens'), 0) + "
                "    COALESCE(json_extract(io,'$.tokens.completion_tokens'), "
                "             json_extract(io,'$.tokens.output_tokens'), 0)) AS tokens "
                "FROM events WHERE io IS NOT NULL GROUP BY task_id").fetchall()
        usage = {row["task_id"]: {"calls": int(row["calls"] or 0),
                                  "tokens": int(row["tokens"] or 0)} for row in rows}
        return self._cache_put("task_usage", usage, 60)

    def _model_rollup(self, since: float) -> Dict[str, Any]:
        """按角色/模型聚合调用量、token、延迟（看板“模型用量”卡片）。"""
        key = ("model_rollup", int(since // 60))
        cached = self._cache_get(key, 60)
        if cached is not None:
            return cached
        with self.lock:
            rows = self.db.execute(
                "SELECT COALESCE(json_extract(io,'$.role'),'') AS role, "
                "       COALESCE(json_extract(io,'$.model'),'') AS model, "
                "       COUNT(*) AS calls, "
                "       SUM(COALESCE(json_extract(io,'$.tokens.prompt_tokens'), "
                "                    json_extract(io,'$.tokens.input_tokens'), 0)) AS tin, "
                "       SUM(COALESCE(json_extract(io,'$.tokens.completion_tokens'), "
                "                    json_extract(io,'$.tokens.output_tokens'), 0)) AS tout, "
                "       AVG(json_extract(io,'$.latency_ms')) AS lat "
                "FROM events WHERE io IS NOT NULL AND ts >= ? "
                "GROUP BY role, model ORDER BY calls DESC", (since,)).fetchall()
        models = []
        for row in rows:
            calls = int(row["calls"] or 0)
            latency = row["lat"]
            models.append({
                "role": row["role"] or "unknown",
                "role_label": ROLE_LABELS.get(row["role"], row["role"] or "其他"),
                "model": row["model"] or "-",
                "calls": calls,
                "tokens_in": int(row["tin"] or 0),
                "tokens_out": int(row["tout"] or 0),
                "tokens": int((row["tin"] or 0) + (row["tout"] or 0)),
                "avg_latency_ms": round(float(latency), 0) if latency is not None else None,
            })
        return self._cache_put(key, models, 60)

    def overview(self, days: int = 7) -> Dict[str, Any]:
        """总览：成功/失败、耗时、每日趋势、失败原因、模型用量。"""
        cached = self._cache_get(("overview", days), 10)
        if cached is not None:
            return cached
        now = time.time()
        since = now - max(1, days) * 86400
        with self.lock:
            rows = self.db.execute(
                "SELECT task_id, machine_id, status, success, steps, event_count, started_at, "
                "updated_at, run_mode, instruction FROM tasks WHERE started_at >= ? "
                "ORDER BY started_at DESC", (since,)).fetchall()
            machines = self.db.execute("SELECT * FROM machines ORDER BY last_seen DESC").fetchall()
            screenshots = self.db.execute(
                "SELECT COUNT(*) AS n FROM events WHERE screenshot != '' AND ts >= ?",
                (since,)).fetchone()["n"]
        outcomes = self._episode_outcomes()
        tasks = [dict(row) for row in rows]
        counts = {"succeeded": 0, "failed": 0, "running": 0, "cancelled": 0}
        mismatch = 0
        finished = 0
        durations = []
        steps = []
        reasons: Dict[str, int] = {}
        failed_tasks: List[Dict[str, Any]] = []
        by_day: Dict[str, Dict[str, int]] = {}
        for task in tasks:
            status = task.get("status") or "unknown"
            episode = outcomes.get(task["task_id"]) or {}
            if status == "succeeded" and episode.get("failed"):
                mismatch += 1
                status = "failed"
            counts[status] = counts.get(status, 0) + 1
            if status != "running":
                finished += 1
            duration = (task.get("updated_at") or 0) - (task.get("started_at") or 0)
            if status != "running" and duration > 0:
                durations.append(duration)
            if task.get("steps"):
                steps.append(task["steps"])
            if status == "failed":
                reason = episode.get("reason") or "failed"
                reasons[reason] = reasons.get(reason, 0) + 1
                failed_tasks.append({
                    "task_id": task["task_id"], "machine_id": task["machine_id"],
                    "status": task.get("status"), "reason": reason,
                    "mismatch": task.get("status") == "succeeded",
                    "steps": task.get("steps") or 0,
                    "updated_at": task.get("updated_at"),
                    "instruction": _text(task.get("instruction"), 150),
                })
            day_key = time.strftime("%Y-%m-%d", time.localtime(task.get("started_at") or now))
            bucket = by_day.setdefault(day_key, {
                "date": time.strftime("%m-%d", time.localtime(task.get("started_at") or now)),
                "total": 0, "succeeded": 0, "failed": 0, "running": 0, "cancelled": 0})
            bucket["total"] += 1
            if status in bucket:
                bucket[status] += 1
        # 补齐没有任务的日期，趋势图不会出现“跳天”。
        for offset in range(days + 1):
            stamp = since + offset * 86400
            key = time.strftime("%Y-%m-%d", time.localtime(stamp))
            by_day.setdefault(key, {"date": time.strftime("%m-%d", time.localtime(stamp)),
                                    "total": 0, "succeeded": 0, "failed": 0,
                                    "running": 0, "cancelled": 0})
        usage = self._task_usage()
        model_calls = sum(int(item["calls"]) for item in usage.values())
        tokens = sum(int(item["tokens"]) for item in usage.values())
        series = [by_day[key] for key in sorted(by_day)][-days:]
        stale = [{"task_id": t["task_id"], "machine_id": t["machine_id"],
                  "instruction": _text(t.get("instruction"), 160),
                  "updated_at": t.get("updated_at"), "steps": t.get("steps") or 0}
                 for t in tasks
                 if t.get("status") == "running" and (now - (t.get("updated_at") or 0)) > 600]
        reason_list = [{"reason": key, "count": value} for key, value in
                       sorted(reasons.items(), key=lambda kv: -kv[1])]
        total_finished = max(finished, 1)
        result = {
            "window_days": days,
            "generated_at": now,
            "totals": {
                "tasks": len(tasks),
                "succeeded": counts.get("succeeded", 0),
                "failed": counts.get("failed", 0),
                "running": counts.get("running", 0),
                "cancelled": counts.get("cancelled", 0),
                "mismatch": mismatch,
                "success_rate": round(counts.get("succeeded", 0) / total_finished, 4),
                "avg_duration_s": round(sum(durations) / len(durations), 1) if durations else 0,
                "avg_steps": round(sum(steps) / len(steps), 1) if steps else 0,
                "model_calls": model_calls,
                "tokens": tokens,
                "screenshots": int(screenshots or 0),
                "machines": len(machines),
                "events": sum(int(t.get("event_count") or 0) for t in tasks),
            },
            "by_day": series,
            "reasons": reason_list,
            "models": self._model_rollup(since),
            "machines": [{"machine_id": m["machine_id"], "name": m["name"], "user": m["user"],
                          "version": m["version"], "last_seen": m["last_seen"],
                          "tasks": sum(1 for t in tasks if t["machine_id"] == m["machine_id"])}
                         for m in machines],
            "recent": [{"task_id": t["task_id"], "machine_id": t["machine_id"],
                        "status": t.get("status"), "steps": t.get("steps") or 0,
                        "started_at": t.get("started_at"), "duration_s": round(
                            (t.get("updated_at") or 0) - (t.get("started_at") or 0), 1),
                        "instruction": _text(t.get("instruction"), 150)}
                       for t in tasks[:8]],
            "attention": stale[:8],
            "failures": failed_tasks[:6],
        }
        return self._cache_put(("overview", days), result, 10)

    def list_issues(self, days: int = 30, limit: int = 100) -> Dict[str, Any]:
        """问题任务列表：失败 / 取消 / 客户端标成功但 episode 未成功。"""
        now = time.time()
        since = now - max(1, days) * 86400
        with self.lock:
            rows = self.db.execute(
                "SELECT t.task_id, t.machine_id, t.status, t.success, t.steps, t.event_count, "
                "t.instruction, t.started_at, t.updated_at, m.name AS machine_name "
                "FROM tasks t LEFT JOIN machines m ON m.machine_id=t.machine_id "
                "WHERE t.started_at >= ? ORDER BY t.started_at DESC LIMIT 800", (since,)).fetchall()
        outcomes = self._episode_outcomes()
        items = []
        for row in rows:
            episode = outcomes.get(row["task_id"]) or {}
            reason = episode.get("reason") or ("未结束" if row["status"] == "running" else "")
            outcome_failed = bool(episode.get("failed"))
            if row["status"] not in ("failed", "cancelled") and not outcome_failed:
                continue
            items.append({
                "task_id": row["task_id"],
                "machine_id": row["machine_id"],
                "machine_name": row["machine_name"] or row["machine_id"],
                "status": row["status"],
                "reason": reason or row["status"],
                "mismatch": row["status"] == "succeeded" and outcome_failed,
                "steps": row["steps"] or 0,
                "events": row["event_count"] or 0,
                "started_at": row["started_at"],
                "duration_s": round((row["updated_at"] or 0) - (row["started_at"] or 0), 1),
                "instruction": _text(row["instruction"], 220),
            })
        grouped: Dict[str, int] = {}
        for item in items:
            grouped[item["reason"]] = grouped.get(item["reason"], 0) + 1
        return {"total": len(items), "groups": [{"reason": k, "count": v} for k, v in
                                                sorted(grouped.items(), key=lambda kv: -kv[1])],
                "issues": items[:limit]}

    def list_events(self, task_id: str, step: Optional[int] = None,
                    limit: int = 300, offset: int = 0) -> Dict[str, Any]:
        clause = "task_id=?"
        args: List[Any] = [task_id]
        if step is not None:
            clause += " AND step=?"
            args.append(step)
        with self.lock:
            total = self.db.execute("SELECT COUNT(*) AS n FROM events WHERE " + clause,
                                    args).fetchone()["n"]
            rows = self.db.execute(
                "SELECT event_id,task_id,machine_id,seq,ts,type,step,status,action,error,"
                "screenshot,summary,io FROM events WHERE " + clause +
                " ORDER BY seq LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        events = []
        for row in rows:
            item = dict(row)
            io = _json_value(item.pop("io", None))
            events.append(event_brief(item, io))
        return {"total": total, "limit": limit, "offset": offset, "events": events}

    def insight(self, task_id: str) -> Dict[str, Any]:
        """任务阅读视图：按步骤聚合的轨迹 + 模型调用 + 自动发现的问题。"""
        cached = self._cache_get(("insight", task_id), 8)
        if cached is not None:
            return cached
        with self.lock:
            row = self.db.execute(
                "SELECT t.*, m.name AS machine_name, m.user AS machine_user, m.os AS machine_os, "
                "m.last_seen AS machine_last_seen FROM tasks t "
                "LEFT JOIN machines m ON m.machine_id=t.machine_id WHERE t.task_id=?",
                (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            events = self.db.execute(
                "SELECT event_id,seq,ts,type,step,actor_role,status,action,error,screenshot,"
                "title,summary,io,parent_decision_id FROM events WHERE task_id=? ORDER BY seq",
                (task_id,)).fetchall()
            end_raw = self.db.execute(
                "SELECT raw FROM events WHERE task_id=? AND type='episode_end' "
                "ORDER BY seq DESC LIMIT 1", (task_id,)).fetchone()
            detail_rows = self.db.execute(
                "SELECT event_id, raw FROM events WHERE task_id=? AND type IN "
                "('framework_recovery','decision_format_error')", (task_id,)).fetchall()
        recovery_detail: Dict[str, str] = {}
        for detail in detail_rows:
            raw = _json_value(detail["raw"]) or {}
            failure_class = raw.get("failure_class") or raw.get("error_type") or ""
            if failure_class:
                count = raw.get("failure_count")
                text = failure_class + (" ×%s" % count if count else "")
                reason = raw.get("reason") or raw.get("failure_reason") or ""
                if reason:
                    text += " · " + _text(reason, 220)
                recovery_detail[detail["event_id"]] = text
        task = dict(row)
        outcome = {}
        if end_raw is not None:
            raw = _json_value(end_raw["raw"]) or {}
            outcome = raw.get("outcome") if isinstance(raw.get("outcome"), dict) else {}
        steps: Dict[Any, Dict[str, Any]] = {}
        models: List[Dict[str, Any]] = []
        issues: List[Dict[str, Any]] = []
        screenshot_count = 0
        retries = 0
        verifier_errors = 0
        tokens_total = 0

        def bucket(step: Any, ts: float) -> Dict[str, Any]:
            item = steps.get(step)
            if item is None:
                item = steps[step] = {
                    "step": step, "start_ts": ts, "end_ts": ts, "duration_ms": 0,
                    "events": [], "models": [], "noise": 0, "decision": None,
                    "execution": None, "verification": None, "action": "",
                    "target": "", "shot": "", "status": "",
                    "flags": [],
                }
            item["end_ts"] = max(item["end_ts"], ts)
            return item

        for record in events:
            event = dict(record)
            event["task_id"] = task_id
            event["machine_id"] = task.get("machine_id")
            io = _json_value(event.get("io"))
            kind = event.get("type") or "event"
            ts = float(event.get("ts") or 0)
            step = event.get("step")
            screenshot = event.get("screenshot") or ""
            if screenshot:
                screenshot_count += 1
            box = bucket(step, ts)
            if screenshot:
                box["shot"] = screenshot
            if kind in MODEL_EVENT_TYPES and isinstance(io, dict):
                role = io.get("role") or event.get("actor_role") or ""
                tin, tout = io_tokens(io)
                tokens_total += tin + tout
                latency = io.get("latency_ms")
                model_item = {
                    "id": event.get("event_id"), "seq": event.get("seq"), "step": step,
                    "ts": ts, "type": kind, "role": role,
                    "role_label": ROLE_LABELS.get(role, role or "模型"),
                    "model": io.get("model") or "", "purpose": io.get("purpose") or "",
                    "tokens_in": tin, "tokens_out": tout, "latency_ms": latency,
                    "excerpt": io_excerpt(io), "shot": screenshot,
                }
                models.append(model_item)
                if role in ("verifier", "jev") and '"error_type"' in (io.get("output_text") or ""):
                    verifier_errors += 1
                box["models"].append({"id": model_item["id"], "role": role,
                                      "role_label": model_item["role_label"],
                                      "model": model_item["model"], "tokens": tin + tout,
                                      "latency_ms": latency})
                if role == "decision":
                    view = decision_view(io.get("output_text") or "")
                    box["decision"] = {
                        "event_id": event.get("event_id"), "summary": view.get("summary", ""),
                        "action": view.get("action", ""), "target": view.get("target", ""),
                        "model": model_item["model"], "tokens": tin + tout,
                        "latency_ms": latency, "ts": ts,
                    }
            if kind in NOISE_EVENT_TYPES:
                box["noise"] += 1
                continue
            brief = event_brief(event, io)
            box["events"].append(brief)
            if kind == "execution":
                action = event.get("action") or ""
                summary = event.get("summary") or ""
                target = summary[len(action):].strip(" ·") if action and summary.startswith(action) else summary
                box["execution"] = {"event_id": event.get("event_id"), "action": action,
                                    "target": target, "status": event.get("status") or "",
                                    "ts": ts}
                box["action"] = action
                box["target"] = target
            elif kind == "step_verification":
                summary = event.get("summary") or ""
                box["verification"] = {"event_id": event.get("event_id"),
                                       "status": event.get("status") or "",
                                       "reason": _text(summary.replace("结果=", ""), 300)}
                if event.get("status"):
                    box["status"] = event["status"]
            elif kind == "verification" and not box["verification"]:
                # 没有步骤核查时才用任务级验收兜底，避免把已 passed 的步骤覆盖成 unknown。
                summary = event.get("summary") or ""
                box["verification"] = {"event_id": event.get("event_id"),
                                       "status": event.get("status") or "",
                                       "reason": _text(summary.replace("结果=", ""), 300)}
                if event.get("status"):
                    box["status"] = event["status"]
            elif kind == "transition" and not box["action"]:
                action = event.get("action") or ""
                box["action"] = action
                box["target"] = _text(event.get("summary"), 200)
            elif kind == "decision_format_error":
                retries += 1
                box["flags"].append("retry")
                issues.append({"level": "warn", "kind": "format_retry", "step": step,
                               "event_id": event.get("event_id"),
                               "title": "决策格式不合法，框架重试",
                               "detail": recovery_detail.get(event.get("event_id"))
                               or event.get("summary") or ""})
            elif kind == "framework_recovery":
                box["flags"].append("stall")
                issues.append({"level": "bad", "kind": "stalled", "step": step,
                               "event_id": event.get("event_id"),
                               "title": "步骤长时间无进展",
                               "detail": recovery_detail.get(event.get("event_id"))
                               or event.get("summary") or ""})
            elif kind in ("episode_error",):
                box["flags"].append("error")
                issues.append({"level": "bad", "kind": "error", "step": step,
                               "event_id": event.get("event_id"),
                               "title": "任务异常", "detail": event.get("summary") or ""})
            if event.get("error"):
                box["flags"].append("error")
        # 连续相同动作 + 相同目标（尤其是没有目标名的 run_browser_js）常常意味着原地打转。
        if steps:
            ordered = [steps[key] for key in sorted(
                steps, key=lambda k: (k is not None, k if k is not None else 0))]
            run_key, run_action, run_len, run_start = "", "", 0, None
            for item in ordered:
                action = item.get("action") or ""
                target = item.get("target") or ""
                key = (action + "|" + target) if action else ""
                same = key and key == run_key
                if same:
                    run_len += 1
                else:
                    if run_len >= 4 and run_action:
                        issues.append({"level": "warn", "kind": "loop", "step": run_start,
                                       "event_id": None, "title": "疑似原地打转",
                                       "detail": "连续 %d 步执行 %s%s，未产生新的有效进展" % (
                                           run_len, run_action,
                                           (" → " + target) if target else "")})
                        if run_start in steps:
                            steps[run_start]["flags"].append("loop")
                    run_key, run_action, run_len, run_start = key, action, 1, item.get("step")
            if run_len >= 4 and run_action:
                issues.append({"level": "warn", "kind": "loop", "step": run_start,
                               "event_id": None, "title": "疑似原地打转",
                               "detail": "连续 %d 步执行 %s，未产生新的有效进展" % (run_len, run_action)})
                if run_start in steps:
                    steps[run_start]["flags"].append("loop")
        # 验证器调用失败（例如 System One 500）已在上面的循环里按 error_type 统计。
        success = outcome.get("success")
        reason = outcome.get("termination_reason") or ""
        if success is False:
            issues.insert(0, {"level": "bad", "kind": "outcome", "step": task.get("steps"),
                              "event_id": None,
                              "title": "任务未成功：%s" % (reason or "未知原因"),
                              "detail": (outcome.get("verification") or {}).get("reason", "")
                              if isinstance(outcome.get("verification"), dict) else ""})
            if task.get("status") == "succeeded":
                issues.insert(0, {"level": "warn", "kind": "mismatch", "step": None,
                                  "event_id": None, "title": "状态与结果不一致",
                                  "detail": "任务列表标记为 succeeded，但 episode 未通过验收"})
        merged_issues: List[Dict[str, Any]] = []
        seen_issues: Dict[Any, Dict[str, Any]] = {}
        for issue in issues:
            key = (issue.get("kind"), issue.get("step"), issue.get("title"))
            existing = seen_issues.get(key)
            if existing is None:
                seen_issues[key] = issue
                merged_issues.append(issue)
            elif issue.get("detail") and issue["detail"] not in existing.get("detail", ""):
                existing["detail"] = (existing.get("detail", "") + " · " + issue["detail"]).strip(" ·")
        issues = merged_issues
        ordered_steps = [steps[key] for key in sorted(
            steps, key=lambda k: (k is not None, k if k is not None else 0))]
        for item in ordered_steps:
            item["duration_ms"] = int(max(0, item["end_ts"] - item["start_ts"]) * 1000)
            item["event_count"] = len(item["events"]) + item["noise"]
            item.pop("end_ts", None)
            if item["step"] is None:
                item["label"] = "准备"
            else:
                item["label"] = "步骤 %s" % item["step"]
            if not item["status"]:
                item["status"] = "passed" if item["verification"] and \
                    item["verification"]["status"] == "passed" else ""
        result = {
            "task": {key: task.get(key) for key in (
                "task_id", "machine_id", "machine_name", "machine_user", "machine_os",
                "run_id", "instruction", "status", "success", "answer", "started_at",
                "updated_at", "steps", "event_count", "model", "agent_version", "run_mode",
                "meta")},
            "outcome": {"success": success, "reason": reason,
                        "elapsed_s": outcome.get("elapsed_s"),
                        "verification": outcome.get("verification") if isinstance(
                            outcome.get("verification"), dict) else {},
                        "final_answer": _text(outcome.get("final_answer"), 2000)},
            "stats": {
                "duration_s": round((task.get("updated_at") or 0) - (task.get("started_at") or 0), 1),
                "steps": len([s for s in ordered_steps if s["step"] is not None]),
                "model_calls": len(models),
                "tokens": tokens_total,
                "screenshots": screenshot_count,
                "retries": retries,
                "verifier_errors": verifier_errors,
                "events": len(events),
                "issues": len(issues),
            },
            "steps": ordered_steps,
            "models": models,
            "issues": issues,
        }
        return self._cache_put(("insight", task_id), result, 8)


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

    def get_event(self, task_id: str, event_id: str, include_raw: bool = True) -> Dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT event_id,task_id,machine_id,seq,ts,type,step,actor_role,source,"
                "parent_decision_id,observation_id,status,action,error,screenshot,title,summary,io,raw "
                "FROM events WHERE task_id=? AND event_id=?", (task_id, event_id)).fetchone()
        if row is None:
            raise KeyError(event_id)
        return self._event_row(row, include_raw=include_raw)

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
    server_version = "gui-agent-logs/2.0"
    # HTTP/1.1 才能复用连接：每次请求少一次握手，看板轮询更顺。
    protocol_version = "HTTP/1.1"
    # 空闲长连接最多占用线程 30 秒，避免浏览器标签页长期挂着不释放。
    timeout = 30
    store: Store
    token = ""
    # 直接构造 Handler（例如测试）时也有默认页面路径，serve() 会覆盖。
    dashboard_path: Path = Path(__file__).with_name("dashboard.html")

    # ---- helpers --------------------------------------------------------
    def _write(self, body: bytes) -> bool:
        """写响应体；客户端提前断开（刷新/关页）时不要抛栈。"""
        try:
            self.wfile.write(body)
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
            return False

    def _json(self, status: int, payload: Dict[str, Any], max_age: int = 0) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = [("Content-Type", "application/json; charset=utf-8")]
        if len(body) > 1400 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower():
            body = gzip.compress(body, 5)
            headers.append(("Content-Encoding", "gzip"))
            headers.append(("Vary", "Accept-Encoding"))
        etag = '"%s"' % hashlib.md5(body).hexdigest()
        cache = "no-store" if max_age <= 0 else "private, max-age=%d" % max_age
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self._write(body)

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
    def _normalize(self, path: str) -> str:
        """网关前缀归一：/api/GUIAgent/xxx → /api/v1/xxx（网关纯透传模式）。

        网关只做一条通配路由把 /api/GUIAgent/* 原样转给后端；后端自己认识
        网关前缀，无需网关改写路径、无需响应体重写。直连 8003 的
        /api/v1/xxx 老路径继续可用（本地调试/看板）。
        """
        if path.startswith("/api/GUIAgent/"):
            return "/api/v1/" + path[len("/api/GUIAgent/"):]
        return path

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path, query = unquote(parsed.path), parse_qs(parsed.query)
        path = self._normalize(path)
        try:
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/api/v1/health":
                return self._json(200, {"ok": True, "service": "gui-agent-logs",
                                        "version": SERVICE_VERSION,
                                        "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
            if path == "/api/v1/machines":
                return self._json(200, {"machines": self.store.list_machines()})
            if path == "/api/v1/release/list":
                return self._json(200, {"releases": self.store.list_releases()},
                                 max_age=10)
            match = re.fullmatch(
                r"(?:/api/v1|/api/GUIAgent)/release/(?:index|indexall)(?:/([A-Za-z0-9_.-]+))?/?", path)
            if match:
                # PEP 503 简单索引：uv --index 指到这里，自动解析最新版本。
                # indexall 网关路径（knowledge-a-net）：所有项目名子路径统一
                # 返回本索引列表——依赖解析时 uv 在本索引找不到可装版本，
                # 会报 no versions 并提示用户而不是错误安装（我们的场景
                # --index 只被 gui-agent 使用；依赖走 --extra-index 策略时
                # 由客户端决定）。内部 /index 路径保持 404 过滤以防依赖劫持。
                project = (match.group(1) or "").lower().replace("_", "-")
                internal = "/release/index" in path and "indexall" not in path
                if internal and match.group(1) and project != "gui-agent":
                    return self._json(404, {"ok": False, "error": "package_not_in_index"})
                body = self.store.index_page().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self._write(body)
                return
            if path == "/api/v1/release/latest":
                items = self.store.list_releases()
                return self._json(200, items[0] if items else {"releases": []}, max_age=10)
            if path in ("/api/v1/release/wheel", "/api/v1/release/latest.whl"):
                # 固定路径 → 302 到真实版本文件。uv 要求 URL 以带版本的合法
                # wheel 文件名结尾（latest.whl 直接返回字节会被拒），重定向
                # 后 uv 拿到真实文件名即可通过校验；升级时重定向目标自动变。
                artifact = self.store.latest_release(".whl")
                if artifact is None:
                    return self._json(404, {"ok": False, "error": "no_release_uploaded"})
                self.send_response(302)
                self.send_header("Location",
                                 "/api/v1/release/download/" + artifact.name)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            match = re.fullmatch(r"/api/v1/release/download/([A-Za-z0-9_.-]{1,200})", path)
            if match:
                # 免认证：uvx/pip 无头拉取无法带自定义头；网关层控制可达性。
                artifact = self.store.release_path(match.group(1))
                if artifact is None:
                    return self._json(404, {"ok": False, "error": "release_not_found"})
                data = artifact.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=300")
                self.end_headers()
                self._write(data)
                return
            if path == "/api/v1/overview":
                return self._json(200, self.store.overview(
                    days=max(1, min(_int(query.get("days", ["7"])[0]) or 7, 90))), max_age=20)
            if path == "/api/v1/issues":
                return self._json(200, self.store.list_issues(
                    days=max(1, min(_int(query.get("days", ["30"])[0]) or 30, 365)),
                    limit=max(1, min(_int(query.get("limit", ["100"])[0]) or 100, 500))),
                    max_age=20)
            if path == "/api/v1/tasks":
                return self._json(200, self.store.list_tasks(
                    machine_id=query.get("machine_id", [""])[0],
                    status=query.get("status", [""])[0],
                    run_mode=query.get("run_mode", [""])[0],
                    query=query.get("q", [""])[0],
                    brief=query.get("brief", ["0"])[0] in {"1", "true", "yes"},
                    limit=max(1, min(_int(query.get("limit", ["50"])[0]) or 50, 500)),
                    offset=max(0, _int(query.get("offset", ["0"])[0]) or 0)))
            match = re.fullmatch(
                r"/api/v1/tasks/([A-Za-z0-9_.@:-]{1,160})/insight", path)
            if match:
                return self._json(200, self.store.insight(match.group(1)), max_age=5)
            match = re.fullmatch(r"/api/v1/tasks/([A-Za-z0-9_.@:-]{1,160})/events", path)
            if match:
                return self._json(200, self.store.list_events(
                    match.group(1), step=_int(query.get("step", [None])[0]),
                    limit=max(1, min(_int(query.get("limit", ["300"])[0]) or 300, 2000)),
                    offset=max(0, _int(query.get("offset", ["0"])[0]) or 0)))
            match = re.fullmatch(r"/api/v1/tasks/([A-Za-z0-9_.@:-]{1,160})/events/([A-Za-z0-9_.@:-]{1,200})", path)
            if match:
                include_raw = query.get("raw", ["1"])[0] not in {"0", "false", "no"}
                return self._json(200, self.store.get_event(
                    match.group(1), match.group(2), include_raw=include_raw))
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
                self._write(data)
                return
            if path in ("/dashboard", "/dashboard/", "/dashboard.html"):
                if not self.dashboard_path.is_file():
                    return self._json(404, {"ok": False, "error": "dashboard_not_found"})
                body = self.dashboard_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store, max-age=0")
                self.end_headers()
                self._write(body)
                return
            if path in ("/", "/index.html", "/viewer", "/viewer.html"):
                # 旧查看器已下线：统一入口为 /dashboard。
                self.send_response(302)
                self.send_header("Location", "/dashboard")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._json(404, {"ok": False, "error": "not_found"})
        except KeyError as exc:
            return self._json(404, {"ok": False, "error": "task_not_found", "task_id": str(exc)})
        except ValueError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": type(exc).__name__})

    def do_HEAD(self) -> None:
        """uv/pip 下载制品前会先 HEAD 探测（大小/存在性）；必须支持。"""
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        path = self._normalize(path)
        match = re.fullmatch(r"/api/v1/release/download/([A-Za-z0-9_.-]{1,200})", path)
        artifact = None
        if match:
            artifact = self.store.release_path(match.group(1))
        elif path in ("/api/v1/release/wheel", "/api/v1/release/latest.whl"):
            artifact = self.store.latest_release(".whl")
        if artifact is not None:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(artifact.stat().st_size))
            self.send_header("X-Release-Filename", artifact.name)
            self.end_headers()
            return
        if match or path in ("/api/v1/release/wheel", "/api/v1/release/latest.whl"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(405)
        self.send_header("Content-Length", "0")
        self.end_headers()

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
            if path == "/api/v1/release/upload":
                query = parse_qs(parsed.query)
                filename = (query.get("filename", [""])[0]
                            or self.headers.get("X-Release-Filename", ""))
                if not filename:
                    raise ValueError("filename 必填（query 或 X-Release-Filename 头）")
                body = self._read_body(MAX_RELEASE_BODY)
                return self._json(200, self.store.put_release(filename, body))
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
          dashboard: Optional[str] = None) -> None:
    Handler.store = Store(data_dir)
    Handler.token = token
    Handler.dashboard_path = (Path(dashboard) if dashboard
                              else Path(__file__).with_name("dashboard.html"))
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
    parser.add_argument("--dashboard", default="")
    args = parser.parse_args()
    serve(args.host, args.port, args.data, args.token,
          args.dashboard or None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
