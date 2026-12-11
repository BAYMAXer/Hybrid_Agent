"""Read browser accessibility snapshots, document content and screenshots."""

from ._playwright_session import session, task_path
from ._playwright_targets import get_locator, get_page, get_scope


async def snapshot(page=None, *, depth=None, max_chars=24_000, boxes=False):
    """Read an AI accessibility snapshot with element refs. Refresh it after navigation or changes."""
    target = await get_page(page)
    tree = await target.aria_snapshot(mode="ai", depth=depth, boxes=boxes)
    return {"url": target.url, "snapshot": tree[:max_chars], "truncated": len(tree) > max_chars}


async def snapshot_json(page=None, *, depth=None):
    """Read the page accessibility snapshot as structured JSON data."""
    return await (await get_page(page)).aria_snapshot_json(depth=depth)


async def text(selector="body", *, page=None, frame=None, max_chars=20_000, timeout=10_000):
    """Read inner text for a selector on the page or inside a frame, with a character limit."""
    locator = await get_locator(page, selector, frame)
    result = await locator.inner_text(timeout=timeout)
    return result[:max_chars]


async def html(selector=None, *, page=None, frame=None, max_chars=20_000, timeout=10_000):
    """Read document HTML or the inner HTML of a specified element."""
    if selector is None and not isinstance(frame, (list, tuple)):
        content = await (await get_scope(page, frame)).content()
    else:
        locator = await get_locator(page, selector or "html", frame)
        content = await locator.inner_html(timeout=timeout)
    return content[:max_chars]


async def frames(page=None):
    """List frames with their IDs, parent IDs, names and URLs."""
    client = await session()
    target = client.page(page)
    return [{"id": client.frame_id(frame), "name": frame.name, "url": frame.url,
             "parent": client.frame_id(frame.parent_frame) if frame.parent_frame else None}
            for frame in target.frames]


async def screenshot(path, *, page=None, selector=None, frame=None, full_page=False, **options):
    """Save a page or element screenshot and return its absolute file path."""
    destination = task_path(path)
    if selector is None:
        await (await get_page(page)).screenshot(path=destination, full_page=full_page, **options)
    else:
        await (await get_locator(page, selector, frame)).screenshot(path=destination, **options)
    return str(destination)


async def evaluate(expression, arg=None, *, page=None, frame=None):
    """Run a JavaScript expression in the selected document and return its serializable value."""
    scope = await get_scope(page, frame)
    if not hasattr(scope, "evaluate"):
        raise ValueError("Use a frame ID from frames() for document evaluation.")
    return await scope.evaluate(expression, arg)


async def viewport(page=None):
    """Return the current viewport's width and height in CSS pixels."""
    return (await get_page(page)).viewport_size
