"""End-to-end deterministic transport tests with real Prime, Python, local Chrome and test pages.
The local completion fixture scripts tool calls, so this test measures continuity, not model quality.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from browser_first_step import DEV, local_api, serving

LOGIN_DELAY = int(os.getenv("S4_TEST_LOGIN_DELAY", 11))


class Fixture(BaseHTTPRequestHandler):
    instructions = []
    messages = []
    errors = []

    def log_message(self, *args):
        pass

    def completion_request(self):
        return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

    def do_POST(self):
        data = self.completion_request()
        messages = data["messages"]
        self.messages.append(messages)
        if messages[-1]["role"] == "tool" and ("Error:" in str(messages[-1]) or "Traceback" in str(messages[-1])):
            self.errors.append(str(messages[-1])[:900])
            self.instructions.clear()
        delta = {"role": "assistant"}
        if self.instructions:
            code = self.instructions.pop(0)
            args = {"code": code}
            if "open_and_observe" in code and os.getenv("S4_TEST_CELL_TIMEOUT"):
                args["timeout"] = int(os.environ["S4_TEST_CELL_TIMEOUT"])
            delta["tool_calls"] = [dict(index=0, id="call_" + uuid4().hex[:10], type="function",
                                        function=dict(name="python_repl", arguments=json.dumps(args)))]
            finish = "tool_calls"
        else:
            # Echo the last tool observation so reply-based checks require an actual page read.
            last = messages[-1]
            delta["content"] = str(last["content"])[:300] if last["role"] == "tool" else "Finished test"
            finish = "stop"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for update, reason in [(delta, None), ({}, finish)]:
            chunk = dict(id="chatcmpl-test", object="chat.completion.chunk", model=data["model"],
                         created=int(time.time()), choices=[dict(index=0, delta=update, finish_reason=reason)])
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def do_GET(self):
        cookie = "test_id=logged-in" in self.headers.get("Cookie", "")
        if self.path == "/signin" and not cookie:
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/login")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/complete":
            self.send_header("Set-Cookie", "test_id=logged-in; Path=/; HttpOnly")
        self.end_headers()
        if self.path == "/login":
            self.wfile.write(f"<script>setTimeout(()=>location.href='http://127.0.0.1:{self.server.server_port}/complete',{LOGIN_DELAY * 1000})</script>".encode())
        else:
            self.wfile.write(b"<h1>Order 987</h1><input id='draft'>" + (b"Signed in" if cookie else b""))


def check(submit, *steps, expected="completed"):
    Fixture.instructions[:] = steps
    Fixture.messages.clear()
    Fixture.errors.clear()
    response = submit("Local fixture, keep one kernel throughout.")
    run = Path(response["run_dir"])
    result = response["result"]
    assert result["task_id"] == response["task_id"] == run.parent.name
    print(run.name, result["status"], result["tool_calls"], "calls", result["tool_errors"], "errors", flush=True)
    assert not Fixture.errors, Fixture.errors
    assert result["status"] == expected, str(result)[:620]
    if expected == "completed":
        assert not Fixture.instructions and len(Fixture.messages) == len(steps) + 1
        assert result["tool_calls"] == len(steps) and not result["tool_errors"], str(Fixture.messages[-1][-1])[:800]
        assert sum(m["role"] == "tool" for m in Fixture.messages[-1]) == len(steps)
        assert "first-cell-marker" in str(Fixture.messages[-1])
    events = run.parent / "browser-events.jsonl"
    return [json.loads(row) for row in events.read_text().splitlines()] if events.exists() else []


START = """import os, secrets
from shadow_interface.helpers import files, gui
sentinel = (os.getpid(), secrets.token_hex(), os.environ["AGENT_S4_TASK_ID"])
files.write_text('source.txt', 'Order 987')
order = files.read_text('source.txt')
print('first-cell-marker', sentinel)"""
BROWSER = """from shadow_interface.helpers import browser, playwright_pages
view = await browser.open_and_observe('{}')
assert order in str(view), view
print(view)"""
END = """assert sentinel[0] == os.getpid()
assert sentinel[2] == os.environ["AGENT_S4_TASK_ID"]
assert isinstance(gui.get_active_window(), str)
print(sentinel)"""


def main():
    label = "chain-" + uuid4().hex[:8]
    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Fixture)) as port:
        url = f"http://127.0.0.1:{port}"
        with local_api(label, base_url=url+"/v1", login_host=["localhost"], timeout=9,
                       login_timeout=LOGIN_DELAY + 15) as submit:
            a = check(submit, START, BROWSER.format(url) + "\nawait browser.fill('#draft', order)",
                      "files.write_text('result.txt', view['snapshot'])",
                      """from shadow_interface.helpers import playwright_locators
assert order in files.read_text('result.txt')
assert await playwright_locators.value('#draft',page=view['page']) == order
assert order in str(await browser.observe(view['page']))
assert len(await playwright_pages.list_pages()) == 1
print(view['page'])""", END)
            assert [x["event"] for x in a] == ["window", "business_started", "released"], a
            assert not check(submit, START, """import s4_catalog
assert s4_catalog.methods('browser')
files.write_text('link.txt','https://example.invalid/')
assert files.read_text('link.txt').startswith('https://')""", END)
            with ThreadPoolExecutor(max_workers=1) as pool:
                sign_in = pool.submit(check, submit, START, BROWSER.format(url+"/signin"), END)
                deadline = time.monotonic() + 25
                while time.monotonic() < deadline and not sign_in.done():
                    with closing(HTTPConnection("127.0.0.1", submit.port, timeout=3)) as client:
                        client.request("GET", "/health")
                        health = json.loads(client.getresponse().read())
                    if health["waiting_login"]:
                        assert health["busy"]
                        with closing(HTTPConnection("127.0.0.1", submit.port, timeout=3)) as client:
                            client.request("POST", "/tasks", json.dumps({"task": "Do not accept concurrent work"}),
                                           {"Authorization": "Bearer " + submit.token, "Content-Type": "application/json"})
                            assert client.getresponse().status == 409
                        break
                    time.sleep(1)
                else:
                    raise AssertionError("Login wait did not appear in health")
                b = sign_in.result()
            print(b)
            assert [x["event"] for x in b] == ["window", "waiting_login", "login_wait_finished", "released"]
            assert b[2]["seconds"] >= LOGIN_DELAY - 4
            c = check(submit, START, BROWSER.format(url+"/signin"), "assert 'Signed in' in str(view)", END)
            assert [x["event"] for x in c] == ["window", "released"]
            assert len({x[0]["pid"] for x in [a,b,c]}) == 1
            assert len({x[0]["window"] for x in [a,b,c]}) == 3
        with local_api(label + "-timeout", base_url=url+"/v1", login_host=["localhost"],
                       timeout=15, login_timeout=1) as submit:
            Fixture.instructions[:] = [START, BROWSER.format(url+"/signin")]
            response = submit("Wait for controlled sign-in expiry.")
            assert response["result"]["status"] == "login_timeout", response["result"]
            trace = (Path(response["run_dir"]).parent / "browser-events.jsonl").read_text()
            assert "released" in trace and "waiting_login" in trace
        from s4_task_agent.browser_runtime import _profile_lock
        with local_api(label + "-locked", base_url=url+"/v1", timeout=15) as submit:
            with _profile_lock(submit.settings.profile_dir):
                assert not check(submit, """from shadow_interface.helpers import gui
assert isinstance(gui.get_active_window(), str)
print('first-cell-marker')""")
                assert not check(submit, START, END)
                assert not check(submit, START, f"""from shadow_interface.helpers import browser
try:
    await browser.open_and_observe('{url}/')
except RuntimeError as ex:
    assert 'profile is in use' in str(ex), str(ex)
else:
    raise AssertionError('The profile lock was ignored')
assert order == files.read_text('source.txt')
print(sentinel)""", END)
    print("PASS continuity, login wait, timeout, serial execution, profile failure and window reuse", DEV / label)


if __name__ == "__main__":
    main()
