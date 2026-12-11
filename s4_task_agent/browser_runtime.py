"""Own the task browser and capture evaluation evidence before closing it."""

from contextlib import asynccontextmanager
from uuid import uuid4

from playwright.async_api import Error, async_playwright


@asynccontextmanager
async def task_browser(*, headed=False, touch=False, start_url=None):
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(headless=not headed)
        try:
            context = await browser.new_context(accept_downloads=True, has_touch=touch)
            try:
                context.set_default_timeout(10_000)
                page = await context.new_page()
                if start_url:
                    await page.goto(start_url, wait_until="domcontentloaded")
                endpoint = (await browser.bind(f"s4-{uuid4().hex}"))["endpoint"]
                try:
                    yield context, endpoint
                finally:
                    await browser.unbind()
            finally:
                await context.close()
        finally:
            await browser.close()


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
