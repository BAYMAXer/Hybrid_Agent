"""Run Playwright, file and interface CLI smoke checks on local fixtures."""

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import time
from unittest.mock import patch

from s4_task_agent import browser_runtime
from s4_task_agent.browser_runtime import task_browser
from s4_task_agent.evolution_eval import _doc_fixture, _pdf_fixture
from shadow_interface.helpers import (
    docs, files, pdf, playwright_actions as actions, playwright_diagnostics as diagnostics,
    playwright_events as events, playwright_files as browser_files, playwright_locators as locators,
    playwright_observe as observe, playwright_pages as pages,
)
from shadow_interface.helpers._playwright_session import disconnect


HOME = """<!doctype html><title>Playwright fixture</title>
<label>Order <input id="order"></label>
<button id="load" onclick="setTimeout(() => statusText.textContent='ready', 100)">Load</button>
<p id="statusText">waiting</p><iframe src="/child"></iframe>
<a id="popup" target="_blank" href="/leaf">Open details</a>
<a id="pdf" href="/report.pdf" download>PDF</a>
<a id="doc" href="/report.docx" download>Word</a>
<input id="upload" type="file"><button id="send" onclick="fetch('/upload', {
    method:'POST', body:document.querySelector('#upload').files[0]
})">Send</button><button id="dialog" onclick="prompt('Name?', 'default')">Prompt</button>
<script>console.log('S4 fixture ready');</script>"""


@contextmanager
def fixture():
    state = {}
    resources = {
        "/": ("text/html", HOME.encode()),
        "/child": ("text/html", b'<iframe src="/leaf"></iframe>'),
        "/leaf": ("text/html", b'<title>Nested page</title><p id="inside">Nested frame</p>'),
        "/report.pdf": ("application/pdf", _pdf_fixture()),
        "/report.docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", _doc_fixture()),
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/bounce":
                target = f"http://127.0.0.1:{self.server.server_port}/"
                mime = "text/html"
                data = f"<script>setTimeout(() => location.href = {json.dumps(target)}, 150)</script>".encode()
            elif self.path in resources:
                mime, data = resources[self.path]
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/upload":
                self.send_error(404)
                return
            state["upload"] = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/", state
        finally:
            server.shutdown()
            thread.join()


async def exercise(root, state, origin):
    try:
        page = (await pages.info())["id"]
        snapshot = (await observe.snapshot(page))["snapshot"]
        ref = re.search(r'textbox "Order".*?\[ref=(\w+)\]', snapshot).group(1)
        await actions.fill({"by": "ref", "value": ref}, "A123", page=page)
        assert await locators.value({"by": "label", "value": "Order"}, page=page) == "A123"
        await actions.click("#load", page=page)
        await locators.wait_for_function("#statusText", "el => el.innerText === 'ready'", page=page)
        assert await observe.text("#statusText", page=page) == "ready"
        frame = next(frame["id"] for frame in await observe.frames(page) if frame["url"].endswith("/leaf"))
        assert await observe.text("#inside", page=page, frame=frame) == "Nested frame"
        assert await observe.text("#inside", page=page, frame=["iframe", "iframe"]) == "Nested frame"
        popup = await events.popup("#popup", page=page)
        await events.wait_for_url(origin + "leaf", page=popup["id"])
        assert await observe.text("#inside", page=popup["id"]) == "Nested frame"
        assert await pages.opener(popup["id"]) == page
        await pages.close(popup["id"])
        assert (await pages.info())["id"] == page
        print("PASS page actions, nested frames and popup", flush=True)
        assert (await events.dialog("#dialog", page=page, text="S4"))["default_value"] == "default"
        print("PASS JavaScript dialog", flush=True)
        assert "Quarterly browser report" in pdf.text((await browser_files.download("#pdf", page=page))["path"])
        assert "Quarterly office report" in docs.text_of((await browser_files.download("#doc", page=page))["path"])
        print("PASS Playwright downloads and document reading", flush=True)
        upload = root / "upload input.txt"
        files.write_text(upload, "replacement payload")
        moved = files.move(upload, root / "renamed payload.txt")
        assert moved["status"] == "moved" and not upload.exists()
        try:
            files.copy(moved["path"], moved["path"])
        except ValueError:
            pass
        else:
            raise AssertionError("An identical source and target must fail.")
        files.write_text(upload, "keep this file")
        try:
            files.move(upload, moved["path"])
        except FileExistsError:
            pass
        else:
            raise AssertionError("An existing target must report a conflict.")
        assert files.read_text(upload) == "keep this file"
        await browser_files.upload("#upload", moved["path"], page=page)
        assert (await events.response("**/upload", page=page, click="#send"))["status"] == 204
        assert state["upload"] == b"replacement payload"
        await diagnostics.write_storage("s4-test", "ok", page=page)
        assert await diagnostics.storage("s4-test", page=page) == "ok"
        assert any(row["text"] == "S4 fixture ready" for row in await diagnostics.console(page))
        assert any(row["status"] == 204 for row in await diagnostics.requests(page))
        assert (await diagnostics.response_details(origin + "upload", page=page))["status"] == 204
        assert Path(await observe.screenshot("page.png", page=page)).stat().st_size > 0
    finally:
        await disconnect()


async def exercise_profile(root, origin):
    with patch.object(browser_runtime, "BROWSER_PROFILE", root / "browser-profile"):
        async with task_browser(start_url=origin, persistent=True) as (context, _):
            await context.add_cookies([
                {"name": "smoke_profile", "value": "fixture", "url": origin, "expires": time() + 120}
            ])
            await context.pages[0].evaluate("localStorage.setItem('smoke_profile', 'fixture')")

        async with task_browser(start_url=origin, persistent=True) as (context, endpoint):
            env = {**os.environ, "AGENT_S4_BROWSER_ENDPOINT": endpoint}
            result = await asyncio.to_thread(
                subprocess.check_output,
                [sys.executable, "-X", "utf8", "-m", "shadow_interface", "call", "playwright_pages.list_pages"],
                encoding="utf-8", timeout=25, env=env,
            )
            assert json.loads(result)[0]["url"] == origin
            assert (await context.cookies(origin))[0]["name"] == "smoke_profile"
            assert await context.pages[0].evaluate("localStorage.getItem('smoke_profile')") == "fixture"
            try:
                with browser_runtime._profile_lock(browser_runtime.BROWSER_PROFILE):
                    raise AssertionError("The same browser profile must not be opened by a second task.")
            except RuntimeError:
                pass

            page = context.pages[0]
            login_url = origin.replace("127.0.0.1", "localhost")
            guard = asyncio.create_task(browser_runtime.wait_for_login(context, {"localhost"}))
            try:
                await page.goto(login_url + "bounce")
                await page.wait_for_url(origin, wait_until="domcontentloaded")
                await asyncio.wait((guard,), timeout=browser_runtime.LOGIN_SETTLE_SECONDS)
                assert not guard.done()
                await page.goto(login_url)
                assert await asyncio.wait_for(guard, timeout=8) == "localhost"
            finally:
                guard.cancel()
                await asyncio.gather(guard, return_exceptions=True)


async def main():
    with TemporaryDirectory(prefix="s4 browser ") as directory, fixture() as (origin, state):
        root = Path(directory)
        async with task_browser(start_url=origin) as (context, endpoint):
            env = {"AGENT_S4_BROWSER_ENDPOINT": endpoint, "AGENT_S4_RUN_DIR": directory}
            originals = {key: os.environ.get(key) for key in env}
            os.environ.update(env)
            try:
                await exercise(root, state, origin)
                result = await asyncio.to_thread(
                    subprocess.check_output,
                    [sys.executable, "-X", "utf8", "-m", "shadow_interface", "call",
                     "playwright_locators.value", "--json", '{"selector":"#order","page":"p1"}'],
                    encoding="utf-8", timeout=25,
                )
                assert json.loads(result) == "A123"
                assert await context.pages[0].locator("#order").input_value() == "A123"
            finally:
                for key, value in originals.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
        await exercise_profile(root, origin)
    print("PASS Playwright tools, CLI, tabs, frames, dialog, downloads, upload, local files and diagnostics")
    print("PASS persistent profile, profile lock and login detection")


if __name__ == "__main__":
    asyncio.run(main())
