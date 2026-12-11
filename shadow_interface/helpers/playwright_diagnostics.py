"""Inspect recent browser activity and record task traces."""

from ._playwright_session import session, task_path
from ._playwright_targets import get_page


async def console(page=None, *, limit=20):
    """List recent console messages with level, text and source location."""
    if limit < 1:
        raise ValueError("limit must be positive.")
    messages = await (await get_page(page)).console_messages()
    return [{"type": item.type, "text": item.text, "location": item.location}
            for item in messages[-limit:]]


async def page_errors(page=None, *, limit=20):
    """List recent unhandled page errors."""
    if limit < 1:
        raise ValueError("limit must be positive.")
    errors = await (await get_page(page)).page_errors()
    return [str(error) for error in errors[-limit:]]


async def requests(page=None, *, limit=20):
    """List recent network requests and statuses already received by the browser."""
    if limit < 1:
        raise ValueError("limit must be positive.")
    items = await (await get_page(page)).requests()
    result = []
    for item in items[-limit:]:
        reply = item.existing_response
        result.append({"url": item.url, "method": item.method, "type": item.resource_type,
                       "status": reply.status if reply else None, "failure": item.failure})
    return result


async def clear_messages(page=None):
    """Clear the page's recorded console messages and page errors."""
    target = await get_page(page)
    await target.clear_console_messages()
    await target.clear_page_errors()


async def response_details(url, *, page=None, include_body=False, max_chars=10_000):
    """Inspect the latest response for an exact URL and optionally read a bounded text body."""
    items = await (await get_page(page)).requests()
    for item in reversed(items):
        reply = item.existing_response
        if item.url == url and reply:
            result = {"url": reply.url, "status": reply.status,
                      "content_type": await reply.header_value("content-type"),
                      "http_version": await reply.http_version()}
            if include_body:
                result["text"] = (await reply.text())[:max_chars]
            return result
    return None


async def storage(key=None, *, page=None, area="local"):
    """Read a key or list items in the current document's local or session storage."""
    target = await get_page(page)
    if area not in {"local", "session"}:
        raise ValueError("area must be local or session.")
    store = target.local_storage if area == "local" else target.session_storage
    return await (store.items() if key is None else store.get_item(key))


async def write_storage(key, value=None, *, page=None, area="local"):
    """Set a local or session storage key, or remove it by passing None."""
    target = await get_page(page)
    if area not in {"local", "session"}:
        raise ValueError("area must be local or session.")
    store = target.local_storage if area == "local" else target.session_storage
    await (store.remove_item(key) if value is None else store.set_item(key, value))


async def start_trace(*, screenshots=True, snapshots=True):
    """Record Playwright interactions for this task context."""
    client = await session()
    await client.context.tracing.start(screenshots=screenshots, snapshots=snapshots)


async def stop_trace(path):
    """Save the task trace archive and return its absolute path."""
    destination = task_path(path)
    client = await session()
    await client.context.tracing.stop(path=destination)
    return str(destination)
