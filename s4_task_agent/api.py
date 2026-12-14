"""Serve one Windows browser or desktop task at a time through a loopback HTTP API."""

import argparse
import hmac
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, unquote

from dotenv import dotenv_values

from .config import MODEL_PROVIDERS, configure_model_args
from .browser_service import BrowserService
from .runtime_state import read_state, login_elapsed
from .evolution import Evolution
from .evolution_eval import MAX_WORKBOOK_BYTES
from .evolution_store import EvolutionStore
from .log_events import read_event_image, read_events
from .run_logs import RunLogs


ROOT = Path(__file__).resolve().parents[1]
PROJECT = hashlib.sha256(os.fsencode(str(ROOT).casefold())).hexdigest()
DASHBOARD = Path(__file__).resolve().parent / "dashboard"
DASHBOARD_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/logs": ("index.html", "text/html; charset=utf-8"),
    "/logs/": ("index.html", "text/html; charset=utf-8"),
    "/logs/app.css": ("app.css", "text/css; charset=utf-8"),
    "/logs/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/evolution": ("evolution.html", "text/html; charset=utf-8"),
    "/evolution/app.css": ("evolution.css", "text/css; charset=utf-8"),
    "/evolution/app.js": ("evolution.js", "text/javascript; charset=utf-8"),
}
LOG_ROUTES = {"/api/runs", "/api/run", "/api/events", "/api/screenshot", "/api/event-image"}
EVOLUTION_ROOT = ROOT / ".runtime" / "evolution-playwright"
EVOLUTION_API = "/api/evolution"
MAX_REQUEST_BYTES = 64 * 1024
EXTRA_RUN_SECONDS = 120  # Model startup, kernel preparation, and shutdown.
RUN_OPTIONS = (
    "provider", "base_url", "model", "api_key_env", "context_window",
    "max_output_tokens", "thinking", "timeout", "prime", "mode", "browser_channel",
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


def _run_task(args, task, request_dir, *, version_id=None, evaluation=None, runtime=None):
    task_file = request_dir / "task.txt"
    log_file = request_dir / "runner.log"
    task_file.write_text(task, encoding="utf-8")
    command = [
        sys.executable, "-m", "s4_task_agent.worker", "--task-file", str(task_file),
        "--run-root", str(request_dir),
    ]
    for option in RUN_OPTIONS:
        value = getattr(args, option, None)
        if value is not None:
            command.append(f"--{option.replace('_', '-')}={value}")
    command.append(f"--evolution-root={getattr(args, 'evolution_root', EVOLUTION_ROOT)}")
    if version_id:
        command.append(f"--interface-version={version_id}")
    if getattr(args, "headed", False):
        command.append("--headed")
    if getattr(args, "touch", False):
        command.append("--touch")
    if getattr(args, "browser_profile", False) and evaluation is None:
        command.append("--browser-profile")
    for host in getattr(args, "login_host", ()):
        command.append(f"--login-host={host}")
    if evaluation is not None:
        evaluation_file = request_dir / "browser-evaluation.json"
        evaluation_file.write_text(json.dumps(evaluation, ensure_ascii=False), encoding="utf-8")
        command.extend(("--browser-evaluation", str(evaluation_file)))

    artifacts = {"runner_log": str(log_file)}
    response = {"run_dir": str(request_dir), "artifacts": artifacts}
    env = os.environ.copy()
    env.pop("AGENT_S4_RUNTIME", None)
    env.pop("AGENT_S4_RUNTIME_STATE", None)
    env["AGENT_S4_TASK_ID"] = request_dir.name
    if runtime and evaluation is None:
        env["AGENT_S4_RUNTIME"] = runtime
        env["AGENT_S4_RUNTIME_STATE"] = str(request_dir / "browser-state.json")
        env["AGENT_S4_LOGIN_TIMEOUT"] = str(getattr(args, "login_timeout", 300))
    started = time.monotonic()
    with log_file.open("wb") as log:
        with subprocess.Popen(
            command, cwd=ROOT, stdin=subprocess.DEVNULL, env=env,
            stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        ) as process:
            while process.poll() is None:
                wait = login_elapsed(read_state(request_dir / "browser-state.json")) if runtime else 0
                if time.monotonic() - started > args.timeout + EXTRA_RUN_SECONDS + min(wait, getattr(args, "login_timeout", 300)):
                    _stop_process_tree(process)
                    response["error"] = "Task runner exceeded its wall-clock deadline."
                    return HTTPStatus.GATEWAY_TIMEOUT, response
                try:
                    process.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    continue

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
        try:
            with log_file.open("rb") as log:
                log.seek(max(0, log_file.stat().st_size - 1024))
                response["error_detail"] = log.read().decode("utf-8", errors="replace")
        except OSError:
            pass
        return HTTPStatus.BAD_GATEWAY, response
    response["result"] = summary
    return HTTPStatus.OK, response


def _handler(args, token):
    task_lock = threading.Lock()
    stopping = threading.Event()
    browsers = BrowserService(args)
    active_request = None
    logs = RunLogs(args.run_root, lambda: active_request)
    store = EvolutionStore(getattr(args, "evolution_root", EVOLUTION_ROOT), ROOT / "shadow_interface")

    def invoke_evaluation(prompt, version_id, batch_dir, evaluation):
        nonlocal active_request
        batch_dir.mkdir(parents=True, exist_ok=True)
        request_dir = Path(tempfile.mkdtemp(prefix="api-", dir=batch_dir))
        active_request = request_dir
        try:
            _, response = _run_task(args, prompt, request_dir, version_id=version_id, evaluation=evaluation)
            response["run_id"] = request_dir.relative_to(args.run_root).as_posix()
            return response
        finally:
            active_request = None

    evolution = Evolution(store, args, logs, task_lock, invoke_evaluation, ROOT / ".runtime")

    class Handler(BaseHTTPRequestHandler):
        runtime = browsers
        def setup(self):
            self.request.settimeout(15)
            super().setup()

        def _send(self, status, body, content_type, *, dashboard=False):
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("X-Content-Type-Options", "nosniff")
                if dashboard:
                    self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                                     "style-src 'self'; img-src 'self' blob:; connect-src 'self'; base-uri 'none'; "
                                     "form-action 'none'; frame-ancestors 'none'")
                    self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass  # A disconnected caller can still read completed task artifacts on disk.

        def _json(self, status, value):
            self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8", errors="replace"),
                       "application/json; charset=utf-8")

        def _authorized(self):
            if token and not hmac.compare_digest(
                self.headers.get("Authorization", "").encode("utf-8"), f"Bearer {token}".encode("utf-8"),
            ):
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "A valid API bearer token is required."})
                return False
            return True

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
                current = active_request
                state = read_state(current / "browser-state.json") if current else {}
                self._json(HTTPStatus.OK, {"status": "ok", "busy": task_lock.locked(),
                                           "service": "s4-hybrid", "project": PROJECT,
                                           "managed_token": getattr(args, "managed_token", False),
                                           "accepting": not args.logs_only and not stopping.is_set(),
                                           "waiting_login": bool(state.get("waiting_since"))})
                return
            path, _, query_string = self.path.partition("?")
            page = DASHBOARD_FILES.get(path)
            if page:
                name, content_type = page
                try:
                    body = (DASHBOARD / name).read_bytes()
                except OSError:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "Dashboard asset not found."})
                else:
                    self._send(HTTPStatus.OK, body, content_type, dashboard=True)
                return
            if path not in LOG_ROUTES and path != EVOLUTION_API and not path.startswith(EVOLUTION_API + "/"):
                self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint."})
                return
            if not self._authorized():
                return
            try:
                query = {name: values[0] for name, values in parse_qs(query_string, max_num_fields=8).items()}
                if path in LOG_ROUTES:
                    self._serve_log(path, query)
                else:
                    self._serve_evolution(path.removeprefix(EVOLUTION_API), query)
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Invalid log query."})
            except OSError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Run artifacts are no longer available."})

        def _serve_evolution(self, route, query):
            try:
                if not route:
                    value = evolution.overview()
                elif route == "/template":
                    body = (DASHBOARD / "evolution-template.xlsx").read_bytes()
                    self._send(HTTPStatus.OK, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                    return
                elif not store.initialized:
                    raise KeyError("请先导入任务表，初始化接口版本库。")
                elif route == "/version":
                    ident = query.get("id")
                    value = {**store.version(ident), "diff": store.diff(ident)}
                elif route == "/job":
                    value = store.job(query.get("id"))
                elif route == "/dataset":
                    value = store.dataset(query.get("id"))
                else:
                    raise KeyError("找不到演进入口。")
                self._json(HTTPStatus.OK, value)
            except KeyError as exc:
                self._json(HTTPStatus.NOT_FOUND, {"error": exc.args[0]})

        def _read_body(self, limit):
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                raise ValueError("需要提供一个 Content-Length。")
            length = int(lengths[0])
            if not 0 < length <= limit:
                raise ValueError(f"请求体须在 1 到 {limit} 字节之间。")
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("请求体不完整。")
            return body

        def _edit_evolution(self, route):
            try:
                if route == "/import":
                    mime = self.headers.get_content_type()
                    if mime not in {"application/octet-stream", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}:
                        raise ValueError("请直接上传 .xlsx 文件。")
                    data = self._read_body(MAX_WORKBOOK_BYTES)
                    name = unquote(self.headers.get("X-Filename", "tasks.xlsx")).replace("\\", "/").rsplit("/", 1)[-1]
                    self._json(HTTPStatus.OK, {"dataset": evolution.preview(name, data)})
                    return
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("请提交 JSON 请求。")
                request = json.loads(self._read_body(MAX_REQUEST_BYTES).decode("utf-8"))
                if not isinstance(request, dict):
                    raise ValueError("请提交 JSON 对象。")
                ident = request.get("version_id")
                if route == "/datasets" and isinstance(request.get("preview_id"), str):
                    self._json(HTTPStatus.CREATED, evolution.save(request["preview_id"]))
                elif route == "/jobs" and isinstance(ident, str):
                    self._json(HTTPStatus.ACCEPTED, evolution.start(request))
                elif route == "/activate" and isinstance(ident, str):
                    self._json(HTTPStatus.OK, store.activate(ident))
                else:
                    raise ValueError("演进操作缺少有效参数。")
            except KeyError as exc:
                self._json(HTTPStatus.NOT_FOUND, {"error": exc.args[0]})
            except (OSError, RuntimeError, ValueError, TypeError, RecursionError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:1800]})

        def _serve_log(self, path, query):
            if path == "/api/runs":
                self._json(HTTPStatus.OK, {"runs": logs.list_runs()})
                return
            run_dir = logs.resolve(query.get("id", ""))
            if run_dir is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Run not found."})
                return
            if path == "/api/run":
                self._json(HTTPStatus.OK, logs.detail(run_dir))
                return
            if path == "/api/screenshot":
                data = logs.screenshot(run_dir, query.get("name", ""))
                if data:
                    self._send(HTTPStatus.OK, data, "image/png")
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "Screenshot not found."})
                return
            trajectory = logs.trajectory(run_dir)
            if path == "/api/events":
                cursor = int(query.get("cursor", "0"))
                if cursor < 0 or cursor > 2**63 - 1:
                    raise ValueError
                batch = (read_events(trajectory, cursor) if trajectory else
                         {"events": [], "cursor": 0, "has_more": False, "reset": bool(cursor)})
                self._json(HTTPStatus.OK, batch)
                return
            offset, index = int(query.get("offset", "-1")), int(query.get("index", "-1"))
            if not 0 <= offset <= 2**63 - 1 or index < 0:
                raise ValueError
            image = read_event_image(trajectory, offset, index) if trajectory else None
            if image is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Image not found in the event."})
            else:
                mime_type, data = image
                self._send(HTTPStatus.OK, data, mime_type)

        def do_POST(self):
            nonlocal active_request
            if not self._local_request():
                return
            is_evolution = self.path.startswith(EVOLUTION_API + "/")
            if self.path == "/shutdown" and token and getattr(args, "managed", False):
                if not self._authorized():
                    return
                if not task_lock.acquire(blocking=False):
                    self._json(HTTPStatus.CONFLICT, {"error": "Wait for the current task to finish."})
                    return
                stopping.set()
                self._json(HTTPStatus.OK, {"status": "stopping"})
                self.server.shutdown()
                return
            if self.path != "/tasks" and not is_evolution:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint."})
                return
            if not self._authorized():
                return
            if args.logs_only or stopping.is_set():
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "This server is displaying logs only."})
                return
            if is_evolution:
                self._edit_evolution(self.path.removeprefix(EVOLUTION_API))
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
                if not isinstance(request, dict) or "task" not in request or set(request) - {"task", "interface_version", "require"}:
                    raise ValueError
                task = request["task"]
                version_id = request.get("interface_version")
                if version_id is not None and (not isinstance(version_id, str) or not version_id.strip()):
                    raise ValueError
                required = request.get("require", {})
                if not isinstance(required, dict):
                    raise ValueError
                for name, value in required.items():
                    if name not in (*RUN_OPTIONS, "profile_dir", "login_host", "login_timeout", "run_root",
                                    "evolution_root", "touch") or str(getattr(args, name, None)) != str(value):
                        self._json(HTTPStatus.CONFLICT, {"error": f"Service setting differs: {name}. Restart with matching options."})
                        return
                if not isinstance(task, str) or not task.strip():
                    raise ValueError
                task.encode("utf-8")  # Reject JSON escapes for invalid Unicode surrogates.
            except (ValueError, OSError, RecursionError):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Expected UTF-8 JSON with one non-empty task string."})
                return
            if not task_lock.acquire(blocking=False):
                self._json(HTTPStatus.CONFLICT, {"error": "The desktop is running another task."})
                return
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            response = {"error": "Could not start the local task runner."}
            try:
                active_request = Path(tempfile.mkdtemp(prefix="api-", dir=args.run_root))
                if version_id is None:
                    version_id = store.active()["id"] if store.initialized else None
                with browsers.task(active_request) as runtime:
                    status, response = _run_task(args, task, active_request, version_id=version_id, runtime=runtime)
                response["task_id"] = active_request.name
            except (OSError, RuntimeError, TimeoutError) as exc:
                status = HTTPStatus.INTERNAL_SERVER_ERROR
                response = {"error": str(exc)}
            finally:
                if active_request is not None and status >= HTTPStatus.BAD_REQUEST:
                    outcome = {"status": "timed_out" if status == HTTPStatus.GATEWAY_TIMEOUT else "failed",
                               "error": response.get("error"), "http_status": status.value}
                    try:
                        (active_request / "api_status.json").write_text(json.dumps(outcome), encoding="utf-8")
                    except OSError:
                        pass
                active_request = None
                task_lock.release()
            self._json(status, response)

    return Handler


class _Server(ThreadingHTTPServer):
    # Wait for accepted tasks to finish writing artifacts on a normal shutdown.
    daemon_threads = False

    def server_close(self):
        super().server_close()
        self.RequestHandlerClass.runtime.close()


def add_settings(parser):
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--run-root", type=Path, default=ROOT / "runs")
    parser.add_argument("--evolution-root", type=Path, default=EVOLUTION_ROOT)
    parser.add_argument("--mode", choices=("browser", "desktop"), help="Deprecated. Ordinary tasks use all available tools.")
    parser.add_argument("--profile-dir", type=Path, help="Dedicated task Chrome profile.")
    parser.add_argument("--login-timeout", type=int, default=300, help="Manual sign-in budget in seconds.")
    parser.add_argument("--headed", action="store_true", help="Show browser windows for tasks.")
    parser.add_argument("--touch", action="store_true", help="Enable browser touch input.")
    parser.add_argument("--browser-profile", action="store_true", help="Reuse the dedicated local browser profile.")
    parser.add_argument("--browser-channel", choices=("chromium", "chrome", "msedge"),
                        help="Use the Chromium channel used during manual sign-in.")
    parser.add_argument("--login-host", action="append", default=[], metavar="HOST",
                        help="Pause at this exact sign-in hostname. Repeat for multiple hosts.")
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


def main():
    parser = argparse.ArgumentParser(prog="python -m s4_task_agent.api", description=__doc__)
    add_settings(parser)
    parser.add_argument("--logs-only", action="store_true", help="View logs without configuring a model or accepting tasks.")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Run this server in an interactive Windows session.")
    if not 0 <= args.port <= 65535 or min(args.timeout, args.login_timeout) <= 0:
        parser.error("Use a port in 0–65535 and a positive timeout.")
    if not args.logs_only:
        model_env = {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}
        configure_model_args(parser, args, model_env)
        args.model_env = model_env
    token = os.getenv(args.token_env) if args.token_env else None
    if args.token_env and not token:
        parser.error(f"Set {args.token_env} to the local API bearer token.")
    args.managed_token = args.managed and not token
    if args.managed_token:
        token = secrets.token_hex(32)
    args.run_root = args.run_root.resolve()
    args.evolution_root = args.evolution_root.resolve()
    if args.profile_dir:
        args.profile_dir = args.profile_dir.resolve()
    args.run_root.mkdir(parents=True, exist_ok=True)
    if args.prime:
        args.prime = args.prime.resolve()

    with _Server(("127.0.0.1", args.port), _handler(args, token)) as server:
        key_path = ROOT / ".runtime" / f"service-{server.server_port}.token"
        if args.managed_token:
            key_path.parent.mkdir(exist_ok=True)
            key_path.write_text(token, encoding="ascii")
        print(f"S4 Task Agent API listening on http://127.0.0.1:{server.server_port}", flush=True)
        print(f"Log viewer: http://127.0.0.1:{server.server_port}/logs", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if args.managed_token:
                key_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
