"""List, open and navigate pages in the task's browser."""

from ._playwright_session import session
from ._playwright_targets import get_page


async def _describe(client, page):
    return {"id": client.page_id(page), "url": page.url, "title": await page.title()}


async def list_pages():
    """Return the open pages with their task-local ID, URL and title."""
    client = await session()
    return [await _describe(client, page) for page in client.context.pages]


async def info(page=None):
    """Read a page ID, URL and title. Omit the ID when there is only one page."""
    client = await session()
    return await _describe(client, client.page(page))


async def open_page(url=None, *, timeout=30_000):
    """Open a new page in the task context and optionally navigate to a URL."""
    client = await session()
    page = await client.context.new_page()
    try:
        if url:
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    except BaseException:
        await page.close()
        raise
    return await _describe(client, page)


async def close(page=None):
    """Close the specified page."""
    await (await get_page(page)).close()


async def bring_to_front(page=None):
    """Bring the specified page to the front of the task browser."""
    await (await get_page(page)).bring_to_front()


async def goto(url, *, page=None, wait_until="domcontentloaded", timeout=30_000):
    """Navigate to a URL and return the final URL and HTTP status, if available."""
    target = await get_page(page)
    response = await target.goto(url, wait_until=wait_until, timeout=timeout)
    return {"url": target.url, "status": response.status if response else None}


async def reload(page=None, *, wait_until="domcontentloaded", timeout=30_000):
    """Reload the page and return its current URL."""
    target = await get_page(page)
    await target.reload(wait_until=wait_until, timeout=timeout)
    return target.url


async def go_back(page=None, *, wait_until="domcontentloaded", timeout=30_000):
    """Go back in browser history and return the current URL."""
    target = await get_page(page)
    await target.go_back(wait_until=wait_until, timeout=timeout)
    return target.url


async def go_forward(page=None, *, wait_until="domcontentloaded", timeout=30_000):
    """Go forward in browser history and return the current URL."""
    target = await get_page(page)
    await target.go_forward(wait_until=wait_until, timeout=timeout)
    return target.url


async def opener(page=None):
    """Return the task-local ID of the page that opened this popup, if available."""
    client = await session()
    parent = await client.page(page).opener()
    return client.page_id(parent) if parent else None


async def set_viewport(width, height, *, page=None):
    """Set a page's viewport width and height in CSS pixels."""
    await (await get_page(page)).set_viewport_size({"width": width, "height": height})


async def emulate_media(*, page=None, media=None, color_scheme=None, reduced_motion=None):
    """Emulate screen or print media, color scheme and motion preferences."""
    await (await get_page(page)).emulate_media(media=media, color_scheme=color_scheme,
                                               reduced_motion=reduced_motion)
