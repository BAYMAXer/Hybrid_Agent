"""Wait for page conditions or subscribe to an event before its triggering click."""

import asyncio

from ._playwright_session import session
from ._playwright_targets import get_locator, get_page, get_scope


async def wait_for(selector, *, page=None, frame=None, state="visible", timeout=10_000):
    """Wait for a locator to be visible, hidden, attached or detached."""
    await (await get_locator(page, selector, frame)).wait_for(state=state, timeout=timeout)


async def wait_for_url(url, *, page=None, wait_until="commit", timeout=15_000):
    """Wait for the page URL to match a literal or Playwright glob."""
    target = await get_page(page)
    await target.wait_for_url(url, wait_until=wait_until, timeout=timeout)
    return target.url


async def wait_for_load(state="domcontentloaded", *, page=None, frame=None, timeout=15_000):
    """Wait for a page or frame to reach a loading milestone. Pass a frame ID, if needed."""
    scope = await get_scope(page, frame)
    if not hasattr(scope, "wait_for_load_state"):
        raise ValueError("Use a frame ID from playwright_observe.frames().")
    await scope.wait_for_load_state(state, timeout=timeout)


async def wait_for_function(expression, arg=None, *, page=None, frame=None, timeout=10_000):
    """Wait for a document JavaScript condition and return its serializable result."""
    scope = await get_scope(page, frame)
    if not hasattr(scope, "wait_for_function"):
        raise ValueError("Use a frame ID from playwright_observe.frames().")
    handle = await scope.wait_for_function(expression, arg=arg, timeout=timeout)
    try:
        return await handle.json_value()
    finally:
        await handle.dispose()


async def popup(selector, *, page=None, frame=None, timeout=10_000):
    """Click a locator and return the popup's task-local ID and URL."""
    client = await session()
    target = client.page(page)
    locator = await get_locator(page, selector, frame)
    async with target.expect_popup(timeout=timeout) as waiting:
        await locator.click(timeout=timeout)
    window = await waiting.value
    return {"id": client.page_id(window), "url": window.url}


async def response(url, *, page=None, click=None, frame=None, timeout=15_000):
    """Wait for a URL-matched response, optionally clicking after registering the waiter."""
    target = await get_page(page)
    async with target.expect_response(url, timeout=timeout) as waiting:
        if click is not None:
            await (await get_locator(page, click, frame)).click(timeout=timeout)
    reply = await waiting.value
    return {"url": reply.url, "status": reply.status, "ok": reply.ok, "method": reply.request.method}


async def request(url, *, page=None, click=None, frame=None, timeout=15_000):
    """Wait for a URL-matched request, optionally clicking after registering the waiter."""
    target = await get_page(page)
    async with target.expect_request(url, timeout=timeout) as waiting:
        if click is not None:
            await (await get_locator(page, click, frame)).click(timeout=timeout)
    item = await waiting.value
    return {"url": item.url, "method": item.method, "resource_type": item.resource_type}


async def dialog(selector, *, page=None, frame=None, accept=True, text=None, timeout=10_000):
    """Click a locator and accept or dismiss its JavaScript dialog, optionally filling a prompt."""
    target = await get_page(page)
    locator = await get_locator(page, selector, frame)
    result = asyncio.get_running_loop().create_future()

    async def handle(prompt):
        try:
            data = {"type": prompt.type, "message": prompt.message, "default_value": prompt.default_value}
            await (prompt.accept(text) if accept else prompt.dismiss())
        except Exception as exc:
            if not result.done():
                result.set_exception(exc)
        else:
            if not result.done():
                result.set_result(data)

    target.once("dialog", handle)
    try:
        await locator.click(timeout=timeout)
        return await asyncio.wait_for(result, timeout / 1000)
    finally:
        target.remove_listener("dialog", handle)
        if not result.done():
            result.cancel()
