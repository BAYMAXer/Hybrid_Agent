"""Content-pinned browser trials. Local 2B by default, configured gateway only on explicit request."""
import argparse
from contextlib import contextmanager, closing
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import statistics
import subprocess
import sys
import threading
import time
from dotenv import dotenv_values
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / ".runtime" / "hybrid-validation"
BASELINE = "5c3720f714ac3a7fd943de1a39ba17f38b9d07a1"
PARAMS = dict(provider="compatible", base_url="http://127.0.0.1:18765/v1",
              model="qwen3.5-2b", context_window=24576, max_output_tokens=2048,
              thinking="off", timeout=120, browser_channel="chrome", headed=True,
              touch=False, browser_profile=True, api_key_env="", logs_only=False)
CASES = {
    "read": "Visit the URL and return the exact order number displayed on the page.",
    "details": "Visit the URL, inspect its link, open the linked URL in a new tab, and return its heading.",
    "form": "Visit the URL, fill the order with {value}, submit and report the receipt value.",
}


def add_model_option(parser):
    parser.add_argument("--configured", action="store_true",
                        help="Use the explicit S4_MODEL_* gateway configuration instead of local Qwen 2B.")


def validation_settings(parser, configured, source=ROOT):
    """Hold reasoning and token budgets constant. Refuse implicit endpoint/model defaults."""
    settings = PARAMS.copy()
    if configured:
        sys.path.insert(0, str(source))
        from s4_task_agent.config import configure_model_args

        env = {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}
        for name in ("S4_MODEL_PROVIDER", "S4_MODEL_BASE_URL", "S4_MODEL_ID"):
            if not (env.get(name) or "").strip():
                parser.error(f"--configured requires {name} in the environment or project .env")
        base = env["S4_MODEL_BASE_URL"].strip().rstrip("/")
        if base.lower().endswith(("/chat/completions", "/responses")):
            parser.error("Set S4_MODEL_BASE_URL to the API root without the operation path.")
        key_name = env.get("S4_MODEL_API_KEY_ENV") or ""
        if key_name and not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", key_name):
            parser.error("S4_MODEL_API_KEY_ENV must name an environment variable, not contain a key.")
        settings.update(provider=env["S4_MODEL_PROVIDER"].strip(), base_url=base,
                        model=env["S4_MODEL_ID"].strip(), api_key_env=key_name)
        args = argparse.Namespace(**settings)
        configure_model_args(parser, args, env)
        settings["api_key_env"] = args.api_key_env or ""
        # The archived runner has its own project root and cannot load the checkout's .env.
        if args.api_key_env:
            os.environ.setdefault(args.api_key_env, env[args.api_key_env])
    print(f"Provider {settings['provider']} | model {settings['model']} | "
          f"context {settings['context_window']} | max output {settings['max_output_tokens']} | "
          f"thinking {settings['thinking']} | timeout {settings['timeout']}s", flush=True)
    return settings


def fingerprint(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for p in folder.rglob("*.py")}


def baseline():
    """Prepare an immutable comparison tree, without switching the checkout or active seed."""
    from io import BytesIO
    from zipfile import ZipFile
    source = DEV / "base"
    archive = subprocess.check_output(["git", "archive", "--format=zip", BASELINE], cwd=ROOT)
    with ZipFile(BytesIO(archive)) as bundle:
        if not source.exists():
            bundle.extractall(source)
        for path in ("shadow_interface", "s4_task_agent"):
            expected = {k for k in bundle.namelist() if k.startswith(path+"/") and k.endswith(".py")}
            actual = {p.relative_to(source).as_posix() for p in (source / path).rglob("*.py")}
            if actual != expected or any((source / name).read_bytes() != bundle.read(name) for name in expected):
                raise RuntimeError("Comparison source differs from the pinned Git archive.")
    return source


@contextmanager
def serving(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def local_api(label, source=ROOT, *, expected_interface=None, **overrides):
    """Import exactly one revision per test process. Seed a new store per interface digest."""
    sys.path.insert(0, str(source))
    from s4_task_agent import api
    from s4_task_agent.evolution_store import EvolutionStore
    assert api.ROOT == source
    pinned = fingerprint(expected_interface or source / "shadow_interface")
    digest = hashlib.sha256(json.dumps(pinned, sort_keys=True).encode()).hexdigest()
    run_root = DEV / label / "runs"
    run_root.mkdir(exist_ok=True, parents=True)
    args = argparse.Namespace(**PARAMS, run_root=run_root, evolution_root=DEV / "stores" / digest,
                              mode="browser" if source != ROOT else None, login_host=[],
                              profile_dir=DEV / label / "chrome", login_timeout=180,
                              prime=ROOT / ".runtime" / "prime-agent" / "prime-agent.exe",
                              model_env={})
    vars(args).update(overrides)
    store = EvolutionStore(args.evolution_root, source / "shadow_interface")
    store.initialize()
    version = store.active()
    token = secrets.token_hex(24)
    with serving(api._Server(("127.0.0.1", 0), api._handler(args, token))) as port:
        print(label, port, version["commit"], digest, flush=True)

        def submit(task):
            with closing(HTTPConnection("127.0.0.1", port, timeout=PARAMS["timeout"] + 160)) as client:
                client.request("POST", "/tasks", json.dumps({"task": task}),
                               {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                reply = json.loads(client.getresponse().read())
            if "result" not in reply:
                raise RuntimeError(str(reply)[:1200])
            run = Path(reply["run_dir"])
            recorded = json.loads((run / "input.json").read_text(encoding="utf-8"))
            if (recorded["model"], recorded["provider"]) != (args.model, args.provider):
                raise RuntimeError("The worker did not use the requested model configuration.")
            assert fingerprint(run / "shadow_interface") == pinned
            assert reply["result"]["interface_commit"] == version["commit"]
            return reply
        submit.port, submit.token = port, token
        submit.settings = args
        yield submit


def trial(submit, case, i):
    value = f"A{1307 + i * 13}" if case != "details" else f"Details {421 + i}"
    events = []
    pages = {
        "read": f"<h1>Orders</h1><p id='order'>{value}</p>",
        "details": "<a href='/details'>Open order details</a>",
        "form": """<form action="/submitted"><label>Order <input name="order" required
                 oninput="navigator.sendBeacon('/input',this.value)"></label>
                 <button>Submit</button></form>""",
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_page(self, body):
            data = ("<!doctype html><title>Order system</title>" + body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path == "/input" and self.rfile.read(int(self.headers["Content-Length"])) == value.encode():
                events.append(("input", time.perf_counter()))
            self.send_page("")

        def do_GET(self):
            request = urlsplit(self.path)
            if request.path == "/":
                events.append(("home", time.perf_counter()))
                self.send_page(pages[case])
            elif request.path == "/details" and case == "details":
                events.append(("details", time.perf_counter()))
                self.send_page(f"<h1>{value}</h1>")
            elif request.path == "/submitted" and case == "form":
                events.append(("submit", time.perf_counter()))
                if parse_qs(request.query).get("order") == [value]:
                    events.append(("receipt", time.perf_counter()))
                    self.send_page(f"<p>Receipt {value}</p>")
                else:
                    self.send_page("Invalid order")
            else:
                self.send_error(404)

    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as port:
        task = CASES[case].format(value=value) + f"\nURL: http://127.0.0.1:{port}/"
        start = time.perf_counter()
        response = submit(task)
        end = time.perf_counter()
    result = response["result"]
    trace = Path(response["run_dir"]).parent / "browser-events.jsonl"
    tabs = None
    if trace.exists():
        events_logged = [json.loads(line) for line in trace.read_text().splitlines()]
        tabs = next((e.get("tabs") for e in events_logged if e["event"] == "released"), None)
    success = result["status"] == "completed" and value in result["reply"] and any(k == "home" for k, _ in events)
    if case == "details" and tabs is not None:
        success &= tabs >= 2
    if case == "form":
        success &= sum(k == "submit" for k, _ in events) == 1 and any(k == "receipt" for k, _ in events)
    if case == "read" and success:
        events.append(("read", end))
    target = "input" if case == "form" else case
    first = next((t for k, t in events if k == target), None)
    success &= first is not None
    return dict(case=case, index=i, success=success, status=result["status"],
                first=round(first-start, 3) if first else PARAMS["timeout"],
                total=round(end-start, 3) if success else PARAMS["timeout"],
                elapsed=round(end-start, 3), steps=result["model_steps"], calls=result["tool_calls"],
                tool_errors=result["tool_errors"], tabs=tabs,
                events=[(k, round(t-start, 3)) for k, t in events],
                run_dir=response["run_dir"], commit=result["interface_commit"])


def main():
    parser = argparse.ArgumentParser()
    add_model_option(parser)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--label")
    opts = parser.parse_args()
    label = opts.label or ("baseline" if opts.baseline else "hybrid") + "-" + uuid4().hex[:8]
    if not label.replace("-", "").isalnum():
        parser.error("Use a unique alphanumeric label")
    if opts.rounds < 1:
        parser.error("Use at least one round after warm-up.")
    source = baseline() if opts.baseline else ROOT
    settings = validation_settings(parser, opts.configured, source)
    rows = []
    with local_api(label, source, **settings) as submit, (DEV / label / "results.jsonl").open("x") as out:
        for i in range(opts.rounds + 1):
            for case in CASES:
                row = trial(submit, case, i)
                print(json.dumps(row), file=out, flush=True)
                print(case, i, row["success"], row["first"], row["elapsed"], flush=True)
                if i:
                    rows.append(row)
    valid = [r["first"] for r in rows if any(k == ("input" if r["case"] == "form" else r["case"])
                                             for k, _ in r["events"])]
    print("first_valid", statistics.median(valid) if valid else "N/A", "samples", len(valid))
    print("first_with_timeout", statistics.median(r["first"] for r in rows))
    print("total_with_timeout", statistics.median(r["total"] for r in rows))
    print("success", statistics.mean(r["success"] for r in rows))


if __name__ == "__main__":
    main()
