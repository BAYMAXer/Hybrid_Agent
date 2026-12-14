"""Connect a persistent Python client to the task's Playwright browser."""

import asyncio
import os
from pathlib import Path


class Session:
    def __init__(self, driver, browser, context):
        self.driver = driver
        self.browser = browser
        self.context = context
        self.pages = {page: f"p{index}" for index, page in enumerate(context.pages, 1)}
        self.frames = {}

    def page_id(self, page):
        return self.pages.setdefault(page, f"p{len(self.pages) + 1}")

    def frame_id(self, frame):
        return self.frames.setdefault(frame, f"f{len(self.frames) + 1}")

    def page(self, page_id=None):
        for page in self.context.pages:
            self.page_id(page)
        if page_id is None:
            if len(self.context.pages) != 1:
                raise ValueError("Specify a page ID from playwright_pages.list_pages().")
            return self.context.pages[0]
        for page in self.context.pages:
            if self.pages[page] == page_id:
                return page
        raise ValueError(f"Page {page_id!r} is closed or does not belong to this task.")

    def frame(self, page, frame_id):
        for frame in page.frames:
            if self.frame_id(frame) == frame_id:
                return frame
        raise ValueError(f"Frame {frame_id!r} is detached or does not belong to this page.")


_session = None
_lock = None
_loop = None


async def session():
    """Acquire on demand in ordinary tasks. Evaluations already own their endpoint."""
    if os.getenv("AGENT_S4_RUNTIME"):
        import sys
        from s4_runtime_client import connect
        return await connect(sys.modules[__name__], _endpoint_session)
    return await _endpoint_session()


async def _endpoint_session():
    global _session, _lock, _loop
    loop = asyncio.get_running_loop()
    if loop is not _loop:
        if _session is not None:
            raise RuntimeError("Close the Playwright client on its original event loop first.")
        _loop, _lock = loop, asyncio.Lock()
    async with _lock:
        if _session and _session.browser.is_connected():
            return _session
        if _session:
            await _session.driver.stop()
            _session = None
        endpoint = os.getenv("AGENT_S4_BROWSER_ENDPOINT")
        if not endpoint:
            raise RuntimeError("No task browser session. Start a browser task with s4_task_agent.")
        from playwright.async_api import async_playwright

        driver = await async_playwright().start()
        try:
            browser = await driver.chromium.connect(endpoint, timeout=15_000)
            contexts = browser.contexts
            if len(contexts) != 1:
                raise RuntimeError("The task browser must have exactly one assigned context.")
        except BaseException:
            await driver.stop()
            raise
        _session = Session(driver, browser, contexts[0])
        return _session


async def disconnect():
    global _session
    if _session is not None:
        client, _session = _session, None
        await client.driver.stop()


def task_path(path):
    """Resolve a path relative to this run unless it is already absolute."""
    return (Path(os.getenv("AGENT_S4_RUN_DIR", ".")) / Path(path)).resolve()
