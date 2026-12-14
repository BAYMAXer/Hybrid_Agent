"""Own the task browser and capture evaluation evidence before closing it."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.async_api import Error, async_playwright


LOGIN_SETTLE_SECONDS = 3
DEFAULT_LOGIN_HOSTS = frozenset({"login.huawei.com"})
BROWSER_PROFILE = Path(__file__).resolve().parents[1] / ".runtime" / "browser-profile"


@contextmanager
def _profile_lock(path):
    """Serialize the manual login browser and task processes over the same on-disk profile."""
    import msvcrt

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("The profile is in use. Sign in in the current task window, or stop the service before offline setup.") from exc
        try:
            yield
        finally:
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class BrowserLoginRequired(RuntimeError):
    def __init__(self, host):
        self.host = host
        super().__init__(f"Browser sign-in required at {host}. Save or refresh an authorized browser profile and retry.")


def matched_login_host(url, hosts):
    host = (urlsplit(url).hostname or "").rstrip(".")
    return host if host in hosts else None


async def wait_for_login(context, hosts):
    """Signal when a top-level page stays on a known login host after redirects settle."""
    loop = asyncio.get_running_loop()
    detected = loop.create_future()
    timers = {}

    def confirm(page, host):
        timers.pop(page, None)
        if not detected.done() and not page.is_closed() and matched_login_host(page.url, hosts) == host:
            detected.set_result(host)

    def follow(frame):
        if frame.parent_frame is not None:
            return
        page = frame.page
        host = matched_login_host(frame.url, hosts)
        previous = timers.get(page)
        if previous:
            old_host, timer = previous
            if old_host == host:
                return
            timer.cancel()
            timers.pop(page)
        if host:
            timers[page] = host, loop.call_later(LOGIN_SETTLE_SECONDS, confirm, page, host)

    context.on("framenavigated", follow)
    try:
        for page in context.pages:
            follow(page.main_frame)
        return await detected
    finally:
        context.remove_listener("framenavigated", follow)
        for _, timer in timers.values():
            timer.cancel()


@asynccontextmanager
async def browser_context(*, headed=False, touch=False, persistent=False, channel=None):
    async with async_playwright() as driver:
        options = {"accept_downloads": True, "has_touch": touch}
        if persistent:
            with _profile_lock(BROWSER_PROFILE):
                context = await driver.chromium.launch_persistent_context(
                    BROWSER_PROFILE, headless=not headed, channel=channel or "chromium", **options)
                try:
                    yield context
                finally:
                    await context.close()
        else:
            browser = await driver.chromium.launch(headless=not headed, channel=channel)
            try:
                context = await browser.new_context(**options)
                try:
                    yield context
                finally:
                    await context.close()
            finally:
                await browser.close()


@asynccontextmanager
async def task_browser(*, headed=False, touch=False, start_url=None, persistent=False, channel=None):
    async with browser_context(headed=headed, touch=touch, persistent=persistent, channel=channel) as context:
        context.set_default_timeout(10_000)
        page = context.pages[0] if context.pages else await context.new_page()
        if start_url:
            await page.goto(start_url, wait_until="domcontentloaded")
        browser = context.browser
        if browser is None:
            raise RuntimeError("The Playwright context has no browser to bind to the task.")
        endpoint = (await browser.bind(f"s4-{uuid4().hex}"))["endpoint"]
        try:
            yield context, endpoint
        finally:
            await browser.unbind()


async def collect_evidence(context, evaluation):
    """Read final URLs, text and input values from the live task browser."""
    pages = [page for page in context.pages if page.url.startswith(evaluation["origin"])]
    evidence = {"urls": [page.url for page in pages], "text": {}, "value": {}}
    for check in evaluation["checks"]:
        kind, selector = check["kind"], check["target"]
        if kind not in ("text", "value") or selector in evidence[kind]:
            continue
        values = []
        for page in pages:
            try:
                control = page.locator(selector).first
                if await control.count():
                    read = control.inner_text if kind == "text" else control.input_value
                    values.append(await read(timeout=2_000))
            except Error:
                continue
        evidence[kind][selector] = values
    return evidence
