import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class HttpRecorder:
    """本地 HTTP 服务：记录请求，由 responder 决定响应。"""

    def __init__(self, responder):
        self.requests = []
        self.responder = responder
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                body = self.rfile.read(length)
                record = {"path": self.path,
                          "headers": {key.lower(): value for key, value in self.headers.items()},
                          "body": json.loads(body or b"{}")}
                outer.requests.append(record)
                status, headers, payload = outer.responder(record)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"


def cloud_env(**overrides):
    env = {
        "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
        "BAGENT_DECISION_MODEL": "common",
        "BAGENT_DECISION_APIKEY": "test-key",
        "BAGENT_GROUNDING_URL": "https://apigw.example.com/api/GUIagent/groundingcloud",
        "BAGENT_VERIFICATION_URL": "https://apigw.example.com/api/GUIagent/Jevcloud",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer cloud-token",
        "BAGENT_CLOUD_HW_APPKEY": "appkey",
        "BAGENT_CLOUD_HW_ID": "hw-id",
    }
    env.update(overrides)
    return env
