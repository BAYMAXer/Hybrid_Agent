"""Serve one Windows desktop task at a time through a loopback HTTP API."""

import argparse
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from dotenv import dotenv_values

from .config import MODEL_PROVIDERS, configure_model_args


ROOT = Path(__file__).resolve().parents[1]
MAX_REQUEST_BYTES = 64 * 1024
EXTRA_RUN_SECONDS = 120  # Model startup, kernel preparation, and shutdown.
RUN_OPTIONS = (
    "provider", "base_url", "model", "api_key_env", "context_window",
    "max_output_tokens", "thinking", "timeout", "prime",
)


def _stop_process_tree(process):
    if process.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill.exe", "/pid", str(process.pid), "/t", "/f"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def _run_task(args, task):
    request_dir = Path(tempfile.mkdtemp(prefix="api-", dir=args.run_root))
    task_file = request_dir / "task.txt"
    log_file = request_dir / "runner.log"
    task_file.write_text(task, encoding="utf-8")
    command = [
        sys.executable, "-m", "s4_task_agent", "--task-file", str(task_file),
        "--run-root", str(request_dir),
    ]
    for option in RUN_OPTIONS:
        value = getattr(args, option)
        if value is not None:
            command.append(f"--{option.replace('_', '-')}={value}")

    artifacts = {"runner_log": str(log_file)}
    response = {"run_dir": str(request_dir), "artifacts": artifacts}
    with log_file.open("wb") as log:
        with subprocess.Popen(
            command, cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        ) as process:
            try:
                process.wait(timeout=args.timeout + EXTRA_RUN_SECONDS)
            except subprocess.TimeoutExpired:
                _stop_process_tree(process)
                response["error"] = "Task runner exceeded its wall-clock deadline."
                return HTTPStatus.GATEWAY_TIMEOUT, response

    run_dir = next(request_dir.glob("s4-*"), request_dir).resolve()
    if not run_dir.is_relative_to(request_dir):
        response["error"] = "Task runner produced an invalid run directory."
        return HTTPStatus.BAD_GATEWAY, response
    response["run_dir"] = str(run_dir)
    for key, name in (("result", "result.json"), ("trajectory", "trajectory.jsonl"),
                      ("prime_stderr", "prime-stderr.log")):
        path = run_dir / name
        if path.is_file() and path.resolve().is_relative_to(run_dir):
            artifacts[key] = str(path)
    artifacts["screenshots"] = [
        str(path) for path in sorted(run_dir.glob("*.png"))
        if path.is_file() and path.resolve().is_relative_to(run_dir)
    ]
    try:
        summary = json.loads(Path(artifacts["result"]).read_text(encoding="utf-8"))
        if not isinstance(summary, dict):
            raise ValueError("Expected a JSON object")
    except (KeyError, OSError, ValueError):
        response["error"] = f"Task runner exited with code {process.returncode} without a valid result."
        return HTTPStatus.BAD_GATEWAY, response
    response["result"] = summary
    return HTTPStatus.OK, response


def _handler(args, token):
    task_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(15)
            super().setup()

        def _json(self, status, value):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass  # A disconnected caller can still read completed task artifacts on disk.

        def _local_request(self):
            port = self.server.server_port
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host", "").lower() not in hosts:
                self._json(HTTPStatus.FORBIDDEN, {"error": "Use the local API host."})
                return False
            origin = self.headers.get("Origin")
            if origin is not None and origin not in {f"http://{host}" for host in hosts}:
                self._json(HTTPStatus.FORBIDDEN, {"error": "Only the local API origin is allowed."})
                return False
            return True

        def do_GET(self):
            if not self._local_request():
                return
            if self.path == "/health":
                self._json(HTTPStatus.OK, {"status": "ok", "busy": task_lock.locked()})
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint."})

        def do_POST(self):
            if not self._local_request():
                return
            if self.path != "/tasks":
                self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint."})
                return
            if token and not hmac.compare_digest(
                self.headers.get("Authorization", "").encode("utf-8"), f"Bearer {token}".encode("utf-8"),
            ):
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "A valid API bearer token is required."})
                return
            if self.headers.get_content_type() != "application/json":
                self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Use application/json."})
                return
            lengths = self.headers.get_all("Content-Length", [])
            try:
                if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                    raise ValueError
                length = int(lengths[0])
                if length <= 0:
                    raise ValueError
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Specify one positive Content-Length."})
                return
            if length > MAX_REQUEST_BYTES:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "JSON body exceeds 64 KiB."})
                return
            try:
                body = self.rfile.read(length)
                if len(body) != length:
                    raise ValueError
                request = json.loads(body.decode("utf-8"))
                if not isinstance(request, dict) or set(request) != {"task"}:
                    raise ValueError
                task = request["task"]
                if not isinstance(task, str) or not task.strip():
                    raise ValueError
                task.encode("utf-8")  # Reject JSON escapes for invalid Unicode surrogates.
            except (ValueError, OSError, RecursionError):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Expected UTF-8 JSON with one non-empty task string."})
                return
            if not task_lock.acquire(blocking=False):
                self._json(HTTPStatus.CONFLICT, {"error": "The desktop is running another task."})
                return
            try:
                status, response = _run_task(args, task)
            except OSError:
                status, response = HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not start the local task runner."}
            finally:
                task_lock.release()
            self._json(status, response)

    return Handler


class _Server(ThreadingHTTPServer):
    # Wait for accepted tasks to finish writing artifacts on a normal shutdown.
    daemon_threads = False


def main():
    parser = argparse.ArgumentParser(prog="python -m s4_task_agent.api", description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--run-root", type=Path, default=ROOT / "runs")
    parser.add_argument("--token-env", help="Environment variable holding the local API bearer token.")
    parser.add_argument("--provider", choices=MODEL_PROVIDERS)
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    parser.add_argument("--api-key-env", help="Environment variable holding the model API key.")
    parser.add_argument("--prime", type=Path)
    parser.add_argument("--context-window", type=int)
    parser.add_argument("--max-output-tokens", type=int)
    parser.add_argument("--thinking", choices=("off", "low", "medium", "high", "xhigh", "max"))
    parser.add_argument("--timeout", type=int, default=360, help="Prime turn timeout in seconds.")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Run this server in an interactive Windows session.")
    if not 0 <= args.port <= 65535 or args.timeout <= 0:
        parser.error("Use a port in 0–65535 and a positive timeout.")
    model_env = {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}
    configure_model_args(parser, args, model_env)
    token = os.getenv(args.token_env) if args.token_env else None
    if args.token_env and not token:
        parser.error(f"Set {args.token_env} to the local API bearer token.")
    args.run_root = args.run_root.resolve()
    args.run_root.mkdir(parents=True, exist_ok=True)
    if args.prime:
        args.prime = args.prime.resolve()

    with _Server(("127.0.0.1", args.port), _handler(args, token)) as server:
        print(f"S4 Task Agent API listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
