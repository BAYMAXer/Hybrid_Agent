import json
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from log_server.agent_log_server import Handler, Store


def _start(tmp_path):
    Handler.store = Store(str(tmp_path / "data"))
    Handler.token = ""
    Handler.viewer_path = Path("log_server/viewer.html").resolve()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, f"http://127.0.0.1:{httpd.server_port}"


def _post(url, payload, raw=False):
    data = payload if raw else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def _post_image(url, body, machine_id, task_id, image_id):
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/octet-stream",
                 "X-Machine-Id": machine_id, "X-Task-Id": task_id,
                 "X-Image-Id": image_id})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read())


def test_ingest_and_view(tmp_path):
    httpd, base = _start(tmp_path)
    try:
        machine = {"machine_id": "m1", "name": "PC-1", "user": "alice", "os": "Windows", "version": "1"}
        task = {"task_id": "t1", "run_id": "r1", "instruction": "打开百度",
                "status": "running", "started_at": 1000, "model": "common",
                "exe_version": "1.0.0", "run_mode": "local"}
        events = [
            {"event_id": "e1", "event_type": "observation", "timestamp": 1001, "step": 1,
             "screenshot": "assets/abc.png", "action": "goto", "status": "executed"},
            {"event_id": "e2", "event_type": "model_call", "timestamp": 1002, "step": 1,
             "call": {"actor_role": "decision", "model": "common", "purpose": "decide",
                      "messages": [{"role": "user", "content": "打开百度"}],
                      "response": '{"action":"goto"}',
                      "usage": {"input_tokens": 10, "output_tokens": 2}, "latency_ms": 12.5}},
            {"event_id": "e3", "event_type": "episode_end", "timestamp": 1003,
             "outcome": {"success": True, "final_answer": "ok", "steps": 1}},
        ]
        assert _post(base + "/api/v1/ingest", {"machine": machine, "task": task,
                                               "events": events})["accepted"] == 3
        assert _post_image(base + "/api/v1/images", b"\x89PNGdata", "m1", "t1", "abc.png")["ok"]
        detail = _get(base + "/api/v1/tasks/t1")
        assert detail["machine_name"] == "PC-1"
        assert detail["agent_version"] == "1.0.0"
        assert detail["run_mode"] == "local"
        assert len(detail["events"]) == 3
        assert detail["events"][0]["screenshot_url"] == "/api/v1/images/m1/t1/abc.png"
        assert detail["events"][0]["step"] == 1
        assert detail["events"][0]["title"]
        assert "raw" not in detail["events"][0]
        raw_event = _get(base + "/api/v1/tasks/t1/events/e2")
        assert raw_event["raw"]["event_type"] == "model_call"
        with_raw = _get(base + "/api/v1/tasks/t1?include_raw=1")
        assert with_raw["events"][0]["raw"]["event_type"] == "observation"
        assert detail["events"][1]["io"]["input_text"].find("打开百度") >= 0
        assert "goto" in detail["events"][1]["io"]["output_text"]
        assert detail["events"][2]["title"] == "任务结束"
        listing = _get(base + "/api/v1/tasks?machine_id=m1")
        assert listing["total"] == 1
        assert listing["tasks"][0]["task_id"] == "t1"
        machines = _get(base + "/api/v1/machines")["machines"]
        assert machines[0]["machine_id"] == "m1"
        assert _get(base + "/api/v1/health")["ok"]
        assert _get(base + "/api/v1/health")["version"] == "2.1.0"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_insight_overview_and_issues(tmp_path):
    """新版看板读接口：步骤聚合、模型摘要、假成功识别。"""
    httpd, base = _start(tmp_path)
    try:
        now = time.time()
        payload = {
            "machine": {"machine_id": "m1", "name": "PC-1", "version": "2.0.0"},
            "task": {"task_id": "t2", "instruction": "点按钮", "status": "succeeded",
                     "started_at": now - 20, "updated_at": now, "run_mode": "production"},
            "events": [
                {"event_id": "a1", "event_type": "model_call", "timestamp": now - 18, "step": 1,
                 "call": {"actor_role": "decision", "model": "common", "purpose": "decide",
                          "messages": [{"role": "user", "content": "点按钮"}],
                          "response": {"next_action": {"type": "click",
                                                       "target": "按钮"},
                                       "summary": "点击按钮提交"},
                          "usage": {"input_tokens": 10, "output_tokens": 5},
                          "latency_ms": 30}},
                {"event_id": "a2", "event_type": "execution", "timestamp": now - 17, "step": 1,
                 "action": '{"action": "click", "args": {"target": "按钮"}}',
                 "status": "executed", "summary": "click 按钮"},
                {"event_id": "a3", "event_type": "step_verification", "timestamp": now - 16,
                 "step": 1, "status": "passed", "summary": "结果=passed · 已满足"},
                {"event_id": "a4", "event_type": "decision_format_error",
                 "timestamp": now - 15, "step": 1, "status": "retry",
                 "error_type": "missing_expected_artifacts",
                 "summary": "retry · missing_expected_artifacts"},
                {"event_id": "a5", "event_type": "episode_end", "timestamp": now - 14, "step": 1,
                 "outcome": {"success": False, "termination_reason": "stalled",
                             "elapsed_s": 6.0,
                             "verification": {"status": "unknown", "reason": "证据不足"}}},
            ],
        }
        _post(base + "/api/v1/ingest", payload)
        insight = _get(base + "/api/v1/tasks/t2/insight")
        assert insight["task"]["task_id"] == "t2"
        assert insight["stats"]["model_calls"] == 1
        assert insight["stats"]["tokens"] == 15
        assert insight["outcome"]["reason"] == "stalled"
        step = insight["steps"][-1]
        assert step["step"] == 1
        assert step["action"] == "click"
        assert step["decision"]["summary"] == "点击按钮提交"
        assert step["verification"]["status"] == "passed"
        kinds = {issue["kind"] for issue in insight["issues"]}
        assert "format_retry" in kinds
        assert "mismatch" in kinds  # 客户端 succeeded，但 episode 未成功
        models = insight["models"]
        assert models[0]["role"] == "decision"
        assert models[0]["tokens_in"] == 10

        events = _get(base + "/api/v1/tasks/t2/events")
        assert events["total"] == 5
        assert "raw" not in events["events"][0]

        one = _get(base + "/api/v1/tasks/t2/events/a1?raw=0")
        assert "raw" not in one
        assert one["io"]["output_text"].find("点击按钮提交") >= 0

        overview = _get(base + "/api/v1/overview?days=365")
        assert overview["totals"]["tasks"] == 1
        assert overview["totals"]["mismatch"] == 1
        assert overview["totals"]["failed"] == 1
        assert overview["totals"]["succeeded"] == 0
        assert overview["reasons"][0]["reason"] == "stalled"

        issues = _get(base + "/api/v1/issues?days=365")
        assert issues["total"] == 1
        assert issues["issues"][0]["mismatch"] is True

        listing = _get(base + "/api/v1/tasks?brief=1")
        assert listing["tasks"][0]["outcome_failed"] is True
        assert listing["tasks"][0]["model_calls"] == 1
        # 搜索覆盖指令、任务 ID 与机器名（count 查询必须带 machines join）
        assert _get(base + "/api/v1/tasks?brief=1&q=%E7%82%B9%E6%8C%89%E9%92%AE")["total"] == 1
        assert _get(base + "/api/v1/tasks?brief=1&q=PC-1")["total"] == 1
        assert _get(base + "/api/v1/tasks?brief=1&q=nothing")["total"] == 0
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_ingest_is_idempotent(tmp_path):
    httpd, base = _start(tmp_path)
    try:
        payload = {"machine": {"machine_id": "m1"}, "task": {"task_id": "t1"},
                   "events": [{"event_id": "e1", "event_type": "x", "timestamp": 1}]}
        _post(base + "/api/v1/ingest", payload)
        _post(base + "/api/v1/ingest", payload)
        detail = _get(base + "/api/v1/tasks/t1")
        assert len(detail["events"]) == 1
    finally:
        httpd.shutdown()
        httpd.server_close()
