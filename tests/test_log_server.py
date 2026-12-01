import json
import threading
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
        assert _get(base + "/api/v1/health")["version"] == "1.0.0"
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
