"""Check Chrome discovery, navigation, and page tools through the local S4 task API."""

import argparse
from contextlib import closing, contextmanager
from html import escape
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from threading import Thread
import time
from urllib.parse import urlencode, urlsplit


_CHECK_ERRORS = (OSError, ValueError, KeyError, HTTPException, RuntimeError, subprocess.TimeoutExpired)


def _request(port, path, timeout, *, task=None, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with closing(HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
        if task is None:
            connection.request("GET", path, headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            connection.request("POST", path, json.dumps({"task": task}), headers)
        with connection.getresponse() as response:
            body = response.read()
            if response.status != 200:
                error = body.decode("utf-8", errors="replace")[:500]
                raise RuntimeError(f"{path} returned HTTP {response.status}. {error}")
            return json.loads(body)


@contextmanager
def _fixture(titles, contents):
    class FixtureServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            if not isinstance(sys.exception(), (ConnectionResetError, BrokenPipeError)):
                super().handle_error(request, client_address)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            title = titles.get(path)
            if title is None:
                self.send_error(404)
                return
            body = (f'<!doctype html><meta charset="utf-8"><title>{escape(title)}</title>'
                    + contents.get(path, "")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    with FixtureServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def _chrome_path(override):
    if override is not None and override.is_file():
        return override.resolve()
    if override is not None:
        raise RuntimeError(f"Chrome executable not found: {override}")
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        folder = os.environ.get(variable)
        if folder:
            path = Path(folder) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if path.is_file():
                return path
    raise RuntimeError("Chrome was not found. Pass --chrome with the path to chrome.exe.")


def _wait_for(get_value, timeout, message):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = get_value()
        if value is not None:
            return value
        time.sleep(0.2)
    raise RuntimeError(message)


@contextmanager
def _chrome(executable, start_url):
    temp_root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="s4-browser-api-", dir=temp_root) as directory:
        profile = Path(directory).resolve()
        process = subprocess.Popen(
            [str(executable), "--headless=new", "--remote-debugging-port=0",
             f"--user-data-dir={profile}", "--disable-background-networking",
             "--no-first-run", "--no-default-browser-check", start_url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            def read_port():
                if process.poll() is not None:
                    raise RuntimeError(f"Test Chrome exited during startup ({process.returncode}).")
                try:
                    lines = (profile / "DevToolsActivePort").read_text(encoding="ascii").splitlines()
                    port = int(lines[0])
                    _request(port, "/json/version", timeout=1)
                    return port
                except (OSError, ValueError, IndexError, HTTPException):
                    return None

            yield _wait_for(read_port, 20, "Test Chrome did not start its local DevTools endpoint.")
        finally:
            if process.poll() is None:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=10, check=False,
                )
                process.wait(timeout=10)


def _pages(cdp_port):
    targets = _request(cdp_port, "/json/list", timeout=5)
    return [target for target in targets if target.get("type") == "page"]


def _read_page(cdp_port, url, title):
    return next((page for page in _pages(cdp_port)
                 if page.get("url") == url and page.get("title") == title), None)


def _run_task(args, token, prompt):
    invoke = getattr(args, "invoke", None)
    envelope = invoke(prompt) if invoke else _request(args.api_port, "/tasks", args.timeout, task=prompt, token=token)
    result = envelope["result"]
    if result.get("status") != "completed":
        raise RuntimeError(f"Task returned {result.get('status')}. {result.get('error')} "
                           f"(run_dir={envelope.get('run_dir')}).")
    return result.get("reply", ""), envelope.get("run_dir")


def _test_read_tab(args, token, cdp_port, url, title):
    original = {(page["id"], page.get("url"), page.get("title")) for page in _pages(cdp_port)}
    reply, run_dir = _run_task(args, token, (
        "Read the active tab of the isolated headless test browser using the Python tool. "
        "Run this code, then return the exact title and URL from the result.\n"
        "from shadow_interface.helpers import browser\n"
        f"print(browser.chrome_active_tab(port={cdp_port}))"
    ))
    if title not in reply or url not in reply:
        raise RuntimeError(f"Reply lacked the exact title and URL. {reply[:400]!r} (run_dir={run_dir}).")
    if {(page["id"], page.get("url"), page.get("title")) for page in _pages(cdp_port)} != original:
        raise RuntimeError(f"Discovery changed the browser tabs (run_dir={run_dir}).")
    return run_dir


def _test_open_tab(args, token, cdp_port, url, title):
    initial_ids = {page["id"] for page in _pages(cdp_port)}
    _, run_dir = _run_task(args, token, (
        "Open exactly one new tab in the isolated headless test browser using the Python tool. "
        "Run this code once, then return the exact URL and ID from its result.\n"
        "from shadow_interface.helpers import browser\n"
        f"target = browser.open_new_tab({url!r}, port={cdp_port})\n"
        "print({key: target[key] for key in ('url', 'id', 'error') if key in target})"
    ))
    second = _wait_for(lambda: _read_page(cdp_port, url, title),
                       10, f"The requested tab did not appear at the exact URL (run_dir={run_dir}).")
    final_ids = {page["id"] for page in _pages(cdp_port)}
    if second["id"] in initial_ids or final_ids != initial_ids | {second["id"]}:
        raise RuntimeError(f"Expected exactly one new tab and the original tabs (run_dir={run_dir}).")
    return run_dir


def _cdp_tool_result(run_dir):
    prefix = "S4_CDP_RESULT "
    results = []
    # Require observed Python tool output. A summary in the final model reply
    # alone cannot prove the browser operations ran.
    with (Path(run_dir) / "trajectory.jsonl").open(encoding="utf-8-sig") as trajectory:
        for line in trajectory:
            event = json.loads(line)
            if (event.get("type") != "tool_execution_end"
                    or event.get("toolName") != "python_repl" or event.get("isError")):
                continue
            for item in event["result"].get("content", []):
                for output in item.get("text", "").splitlines():
                    if output.startswith(prefix):
                        results.append(json.loads(output.removeprefix(prefix)))
    if not results:
        raise RuntimeError(f"Python tool output did not contain the CDP results (run_dir={run_dir}).")
    return results[-1]


def _test_cdp_flow(args, token, cdp_port, start_url, url, title, text, challenge):
    initial = {page["id"]: page["url"] for page in _pages(cdp_port)}
    tab_id = next((tab for tab, current_url in initial.items() if current_url == start_url), None)
    if tab_id is None:
        raise RuntimeError("Could not find the original tab for the CDP flow.")
    _, run_dir = _run_task(args, token, (
        "Navigate to the local test page in the given tab, wait for it to be ready, and read the status text. "
        "Run this Python code once, then report the exact status text and whether the page was ready.\n"
        "import json\n"
        "from shadow_interface.helpers import browser\n"
        f"p, tab = {cdp_port}, {tab_id!r}\n"
        f"nav = browser.cdp_call('Page.navigate', {{'url': {url!r}}}, port=p, tab=tab)\n"
        "ready = browser.wait_for('window.s4FixtureReady?.()', port=p, tab=tab, timeout=10, interval=0.1)\n"
        "read = browser.cdp_eval(\"document.querySelector('main').dataset.challenge\", port=p, tab=tab)\n"
        "section = browser.page_text('#status', port=p, tab=tab)\n"
        "missing = browser.page_text('#missing', port=p, tab=tab)\n"
        "bad = browser.wait_for(\"(() => { throw new Error('s4 smoke') })()\", port=p, tab=tab, timeout=1)\n"
        "print('S4_CDP_RESULT ' + json.dumps({\n"
        "    'frame': nav.get('value', {}).get('frameId'),\n"
        "    'challenge': read.get('value'), 'text': section.get('value'),\n"
        "    'missing_error': bool(missing.get('error')), 'ready': ready.get('ready'),\n"
        "    'attempts': ready.get('attempts'), 'bad_ready': bad.get('ready'),\n"
        "    'bad_error': bool(bad.get('error'))}))"
    ))
    observed = _cdp_tool_result(run_dir)
    if (not observed.get("frame") or observed.get("challenge") != challenge
            or observed.get("text") != text or observed.get("missing_error") is not True
            or observed.get("ready") is not True or (observed.get("attempts") or 0) < 2
            or observed.get("bad_ready") is not False or observed.get("bad_error") is not True):
        raise RuntimeError(f"CDP results did not match the fixture: {observed!r} (run_dir={run_dir}).")
    page = _wait_for(lambda: _read_page(cdp_port, url, title), 10,
                     f"The CDP page did not reach the ready state (run_dir={run_dir}).")
    expected = {**initial, tab_id: url}
    if page["id"] != tab_id or {tab["id"]: tab["url"] for tab in _pages(cdp_port)} != expected:
        raise RuntimeError(f"CDP navigation changed an unexpected tab (run_dir={run_dir}).")
    return run_dir


def _test(args, token):
    if getattr(args, "invoke", None) is None:
        _request(args.api_port, "/health", 5, token=token)
    nonce = secrets.token_hex(4)
    ready_title = f"S4 CDP fixture ready {nonce}"
    text = f"Fixture text {secrets.token_hex(4)}"
    challenge = secrets.token_hex(8)
    titles = {"/first": f"S4 browser fixture {nonce}", "/second": f"S4 navigation fixture {nonce}",
              "/cdp-flow": "S4 CDP fixture loading"}
    # Start the delay on the first probe, so slow models cannot arrive after
    # the state has already changed and accidentally skip the polling check.
    contents = {"/cdp-flow": (
        f'<main data-challenge="{escape(challenge)}"><p id="status">{escape(text)}</p>'
        '<aside>Unrelated fixture text</aside></main>'
        '<script>let started = false, ready = false; window.s4FixtureReady = () => {'
        'if (!started) { started = true; setTimeout(() => {'
        f'ready = true; document.title = {json.dumps(ready_title)};'
        '}, 300); } return ready; };</script>'
    )}
    with _fixture(titles, contents) as base_url:
        first_url = base_url + "/first"
        second_url = base_url + "/second?" + urlencode({"sample": "s4 + & ✓"}) + "#destination"
        with _chrome(_chrome_path(args.chrome), first_url) as cdp_port:
            _wait_for(lambda: _read_page(cdp_port, first_url, titles["/first"]),
                      10, "The initial fixture did not load.")
            checks = (
                ("read-tab", _test_read_tab, (first_url, titles["/first"])),
                ("open-tab", _test_open_tab, (second_url, titles["/second"])),
                ("cdp-flow", _test_cdp_flow, (first_url, base_url + "/cdp-flow", ready_title, text, challenge)),
            )
            success = True
            for name, check, check_args in checks:
                if args.case not in ("all", name):
                    continue
                try:
                    run_dir = check(args, token, cdp_port, *check_args)
                except _CHECK_ERRORS as exc:
                    success = False
                    print(f"FAIL {name}. {exc}", file=sys.stderr)
                else:
                    print(f"PASS {name}. Chrome state verified (run_dir={run_dir}).")
            return success


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-port", type=int, default=8765, help="Local S4 HTTP API port.")
    parser.add_argument("--token-env", help="Environment variable holding the optional local API token.")
    parser.add_argument("--chrome", type=Path, help="Path to chrome.exe if outside the default installation folders.")
    parser.add_argument("--timeout", type=int, default=420, help="Seconds to wait for each API call.")
    parser.add_argument("--case", choices=("all", "read-tab", "open-tab", "cdp-flow"), default="all")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("This smoke test requires Windows and Chrome.")
    if not 1 <= args.api_port <= 65535 or args.timeout < 1:
        parser.error("Provide a valid --api-port and a positive --timeout.")
    token = os.environ.get(args.token_env) if args.token_env else None
    if args.token_env and not token:
        parser.error(f"Set {args.token_env} before using --token-env.")
    try:
        return 0 if _test(args, token) else 1
    except _CHECK_ERRORS as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
