import json
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hybrid_agent.remote_logs import MachineIdentity, RemoteLogUploader, log_endpoints


class _Sink(BaseHTTPRequestHandler):
    events = []
    images = {}
    lock = threading.Lock()

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        body = self.rfile.read(length)
        with _Sink.lock:
            if self.path == "/api/v1/ingest":
                _Sink.events.append(json.loads(body))
            elif self.path.startswith("/api/v1/images"):
                _Sink.images[self.headers.get("X-Image-Id", "")] = body
        payload = b'{"ok":true}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def test_log_endpoints_support_gateway_and_local():
    assert log_endpoints("https://apigw-dgg-b0.huawei.com/api/GUIAgent") == (
        "https://apigw-dgg-b0.huawei.com/api/GUIAgent/ingest",
        "https://apigw-dgg-b0.huawei.com/api/GUIAgent/images")
    assert log_endpoints("http://10.170.31.148:8003") == (
        "http://10.170.31.148:8003/api/v1/ingest",
        "http://10.170.31.148:8003/api/v1/images")


def test_uploader_sends_events_and_images(tmp_path):
    _Sink.events = []
    _Sink.images = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Sink)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    run = tmp_path / "run"
    assets = run / "assets"
    assets.mkdir(parents=True)
    (assets / "shot.png").write_bytes(b"PNGDATA")
    events = [
        {"event_id": "e1", "event_type": "observation", "timestamp": time.time(),
         "step": 1, "screenshot": "assets/shot.png", "status": "executed"},
        {"event_id": "e2", "event_type": "episode_end", "timestamp": time.time(),
         "outcome": {"success": True, "final_answer": "ok", "steps": 1}},
    ]
    (run / "events.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in events) + "\n",
        encoding="utf-8")
    uploader = RemoteLogUploader(
        url="http://127.0.0.1:%d" % httpd.server_port, token="",
        machine=MachineIdentity("m1", "PC", "alice", "Windows", "1"),
        task={"task_id": "t1", "run_id": "r1", "instruction": "x", "status": "running"},
        event_path=run / "events.jsonl", interval=0.2, batch_size=2)
    uploader.start()
    time.sleep(1.2)
    uploader.finalize(status="succeeded", success=True, answer="ok", steps=1)
    uploader.stop()
    httpd.shutdown()
    httpd.server_close()
    assert _Sink.images.get("shot.png") == b"PNGDATA"
    sent = [event for batch in _Sink.events for event in batch.get("events", [])]
    assert [event["event_id"] for event in sent] == ["e1", "e2"]
    assert all(isinstance(event.get("seq"), int) for event in sent)
