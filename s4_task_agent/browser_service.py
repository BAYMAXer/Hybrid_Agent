"""Service-owned, single-task Playwright host. No Chrome launch on tool discovery."""
import asyncio
from contextlib import contextmanager, suppress
import ctypes
import json
import os
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import urlsplit

from playwright.async_api import Error, async_playwright

from .browser_auth import verified_return
from .browser_runtime import (BROWSER_PROFILE, DEFAULT_LOGIN_HOSTS, LOGIN_SETTLE_SECONDS,
                              _profile_lock, matched_login_host)


def _hide_keeper(title, pid):
    """Hide only our explicitly titled, otherwise empty keepalive window."""
    user = ctypes.WinDLL("user32", use_last_error=True)
    from ctypes import wintypes as wt
    user.FindWindowW.restype = wt.HWND
    user.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
    user.ShowWindow.argtypes = (wt.HWND, ctypes.c_int)
    current = wt.DWORD()
    for suffix in (" - Google Chrome", " - Chromium", " - Microsoft Edge", ""):
        hwnd = user.FindWindowW("Chrome_WidgetWin_1", title + suffix)
        if hwnd and user.GetWindowThreadProcessId(hwnd, ctypes.byref(current)) and current.value == pid:
            user.ShowWindow(hwnd, 0)
            return True
    return False


class ChromeHost:
    """Only a blank management page outlives a task. No user Chrome attachment."""

    def __init__(self, args):
        self.profile = Path(getattr(args, "profile_dir", None) or BROWSER_PROFILE).resolve()
        self.channel = getattr(args, "browser_channel", None) or "chrome"
        self.touch = getattr(args, "touch", False)
        self.driver = self.context = self.keeper = self.lock = None
        self.generation = 0

    def connected(self):
        return bool(self.context and self.keeper and self.context.browser and
                    self.context.browser.is_connected() and not self.keeper.is_closed())

    async def launch(self):
        if self.connected():
            return
        await self.close()
        lock = _profile_lock(self.profile)
        lock.__enter__()
        self.lock = lock
        try:
            self.driver = await async_playwright().start()
            self.context = await self.driver.chromium.launch_persistent_context(
                self.profile, channel=self.channel, headless=False, accept_downloads=True,
                has_touch=self.touch, no_viewport=not self.touch,
                args=["--start-minimized"] if not self.touch else [])
            self.context.set_default_timeout(10_000)
            self.cdp = await self.context.browser.new_browser_cdp_session()
            processes = (await self.cdp.send("SystemInfo.getProcessInfo"))["processInfo"]
            self.pid = next(p["id"] for p in processes if p["type"] == "browser")
            self.generation += 1
            self.keeper = self.context.pages[0] if self.context.pages else await self.context.new_page()
            self.marker = "S4-runtime-" + secrets.token_hex(12)
            await self.keeper.goto("about:blank#" + self.marker)
            await self.keeper.evaluate("s => document.title = s", self.marker)
            for page in self.pages():
                await page.close()
            for _ in range(8):
                if _hide_keeper(self.marker, self.pid):
                    break
                await asyncio.sleep(.04)
        except BaseException:
            await self.close()
            raise

    def pages(self):
        return [p for p in self.context.pages if p != self.keeper and not p.is_closed()]

    async def task_window(self):
        await self.launch()
        for page in self.pages():
            await page.close()
        async with self.context.expect_page(timeout=8000) as created:
            target = await self.cdp.send("Target.createTarget", {"url": "about:blank", "newWindow": True})
        page = await created.value
        window = await self.cdp.send("Browser.getWindowForTarget", target)
        if window["bounds"].get("windowState") == "minimized":
            await self.cdp.send("Browser.setWindowBounds", {"windowId": window["windowId"],
                                                           "bounds": {"windowState": "normal"}})
        await page.bring_to_front()
        endpoint = (await self.context.browser.bind("s4-" + secrets.token_hex(12)))["endpoint"]
        return dict(endpoint=endpoint, keeper=self.keeper.url, generation=self.generation,
                    window=window["windowId"], pid=self.pid)

    async def release(self):
        if not self.connected():
            return
        try:
            await self.context.browser.unbind()
            for page in self.pages():
                await page.close()
            if self.pages():
                await self.close()
        except Error:
            await self.close()

    async def close(self):
        try:
            if self.context is not None:
                with suppress(Error):
                    await self.context.close()
            if self.driver is not None:
                await self.driver.stop()
        finally:
            self.context = self.driver = self.keeper = None
            if self.lock is not None:
                self.lock.__exit__(None, None, None)
                self.lock = None


class TaskSession:
    """An authenticated pipe is provisioned for each task, not each tool call."""

    def __init__(self, host, args, folder):
        self.host = host
        self.folder = folder
        self.hosts = DEFAULT_LOGIN_HOSTS.union(h.lower().rstrip(".") for h in getattr(args, "login_host", ()))
        self.login_timeout = getattr(args, "login_timeout", 300)
        self.pipe = r"\\.\pipe\s4-runtime-" + secrets.token_hex(22)
        self.key = secrets.token_hex(24)
        self.binding = None
        self.retry = self.business = False
        self.waited = 0.
        self.wait_start = None
        self.failure = None
        self.active = True
        self.requests = set()
        self.guard = asyncio.Lock()
        self.origins = {}
        self.destination = None
        self.submissions = set()

    def event(self, name, **fields):
        with (self.folder / "browser-events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(dict(event=name, at=time.time(), **fields)) + "\n")

    def publish(self):
        path = self.folder / "browser-state.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(waiting_since=self.wait_start, waited=self.waited,
                                       failure=self.failure)), encoding="utf-8")
        for i in range(8):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if i == 7:
                    raise
                time.sleep(.01)

    async def start(self):
        loop = asyncio.get_running_loop()
        self.servers = await loop.start_serving_pipe(
            lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader(), self.handle), self.pipe)
        return json.dumps(dict(pipe=self.pipe, key=self.key, task_id=self.folder.name))

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.requests.add(task)
        try:
            data = json.loads(await asyncio.wait_for(reader.readline(), 10))
            if not secrets.compare_digest(data.pop("key", ""), self.key) or not self.active:
                return
            async with self.guard:
                try:
                    result = await self.command(**data)
                except (Error, RuntimeError, OSError, TimeoutError, ValueError) as exc:
                    result = {"error": str(exc)[:600]}
                writer.write(json.dumps(result).encode() + b"\n")
                await writer.drain()
        except (ConnectionError, TimeoutError, ValueError, TypeError):
            pass
        finally:
            self.requests.discard(task)
            writer.close()

    async def check_login(self):
        login = [p for p in self.host.pages() if matched_login_host(p.url, self.hosts)]
        if not login:
            return False
        # Do not mistake an unrelated, already open tab for the browser returning from SSO.
        expected = {self.destination} if self.destination else {self.origins.get(p) for p in login}
        prior = set(self.host.pages()) - set(login)
        start = time.monotonic()
        try:
            while self.active and self.host.connected():
                pages = self.host.pages()
                auth = [p for p in pages if matched_login_host(p.url, self.hosts)]
                if not auth:
                    if not pages or (all(p.is_closed() for p in login) and set(pages) <= prior):
                        self.failure = "interrupted"
                        self.publish()
                        raise RuntimeError("Sign-in window closed.")
                    for p in pages:
                        if p not in prior:
                            try:
                                if await verified_return(p, expected):
                                    return True
                            except Error:
                                continue  # Document replaced while following a redirect.
                now = time.monotonic()
                if now - start >= LOGIN_SETTLE_SECONDS and self.wait_start is None:
                    self.wait_start = now
                    self.publish()
                    self.event("waiting_login", host=matched_login_host(auth[0].url, self.hosts) if auth else None)
                if self.wait_start and self.waited + now - self.wait_start >= self.login_timeout:
                    self.failure = "login_timeout"
                    raise RuntimeError("Manual login timed out.")
                await asyncio.sleep(.2)
            raise RuntimeError("Browser disconnected during sign-in.")
        finally:
            if self.wait_start is not None:
                self.waited += time.monotonic() - self.wait_start
                self.wait_start = None
                self.publish()
                self.event("login_wait_finished", seconds=round(self.waited, 3))

    async def command(self, op, url=None, business=False):
        if self.failure or not self.active:
            raise RuntimeError(self.failure or "Task ended")
        if op == "reserve":
            if not self.binding or not self.business or not isinstance(url, str) or len(url) != 64:
                raise ValueError("Invalid submission reservation.")
            if url in self.submissions:
                self.failure = "needs_review"
                self.event("duplicate_submit_blocked")
                self.publish()
                raise RuntimeError("A matching form may already have been submitted. Verify its result.")
            self.submissions.add(url)
            self.event("submit_reserved")
            return {"reserved": True}
        if op not in ("connect", "before", "after"):
            raise ValueError("Unknown task browser operation.")
        if self.binding and not self.host.connected():
            self.event("disconnected", business=self.business)
            self.binding = None
            await self.host.close()
            if self.business or self.retry:
                self.failure = "needs_review" if self.business else "browser_failed"
                self.publish()
                await self.host.launch()
                raise RuntimeError(self.failure + ": no automatic replay")
            self.retry = True
        if self.binding is None:
            try:
                self.binding = await self.host.task_window()
            except (Error, TimeoutError):
                await self.host.close()
                if self.retry or self.business:
                    self.failure = "browser_failed"
                    self.publish()
                    raise
                self.retry = True
                self.binding = await self.host.task_window()
            self.event("window", pid=self.host.pid, window=self.binding["window"], retry=self.retry)
        resumed = await self.check_login()
        if op == "before":
            self.destination = None
            if url:
                target = urlsplit(url)
                if target.scheme in ("http", "https") and not matched_login_host(url, self.hosts):
                    self.destination = (target.scheme, target.netloc.lower())
        if op == "after":
            self.destination = None
        for p in self.host.pages():
            u = urlsplit(p.url)
            if u.scheme in ("http", "https") and not matched_login_host(p.url, self.hosts):
                self.origins[p] = (u.scheme, u.netloc.lower())
        if business and not self.business:
            self.event("business_started")
            self.business = True
        return dict(self.binding, resumed=resumed, retry=self.retry)

    async def end(self):
        if not self.active:
            return
        self.active = False
        for server in self.servers:
            server.close()
        tasks = list(self.requests)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.binding:
            tabs = len(self.host.pages()) if self.host.connected() else 0
            await self.host.release()
            self.event("released", tabs=tabs)


class BrowserService:
    """The API task lock serializes leases. Playwright always runs on its owning loop."""

    def __init__(self, args):
        self.args = args
        self.host = ChromeHost(args)
        self.loop = None

    def execute(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout=40)

    @contextmanager
    def task(self, folder):
        if self.loop is None:
            self.loop = asyncio.new_event_loop()
            self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
            self.thread.start()
        session = TaskSession(self.host, self.args, folder)
        try:
            yield self.execute(session.start())
        finally:
            self.execute(session.end())

    def close(self):
        if self.loop:
            try:
                self.execute(self.host.close())
            finally:
                self.loop.call_soon_threadsafe(self.loop.stop)
                self.thread.join()
                self.loop.close()
                self.loop = None
