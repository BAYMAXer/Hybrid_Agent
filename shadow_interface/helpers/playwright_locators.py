"""Inspect Playwright locators addressed by CSS or JSON selector objects."""

from ._playwright_targets import get_locator


async def count(selector, *, page=None, frame=None):
    """Count matches. A selector is CSS or {by, value, options}, such as role/name."""
    return await (await get_locator(page, selector, frame)).count()


async def texts(selector, *, page=None, frame=None, content=False, limit=100):
    """Read innerText or textContent from up to limit matching elements."""
    locator = await get_locator(page, selector, frame)
    values = await (locator.all_text_contents() if content else locator.all_inner_texts())
    return values[:limit]


async def attribute(selector, name, *, page=None, frame=None, timeout=10_000):
    """Read one HTML attribute of a matching element."""
    return await (await get_locator(page, selector, frame)).get_attribute(name, timeout=timeout)


async def value(selector, *, page=None, frame=None, timeout=10_000):
    """Read the current value of an input, textarea or select."""
    return await (await get_locator(page, selector, frame)).input_value(timeout=timeout)


async def bounds(selector, *, page=None, frame=None, timeout=10_000):
    """Read the element's viewport bounds in CSS pixels, if visible."""
    return await (await get_locator(page, selector, frame)).bounding_box(timeout=timeout)


async def state(selector, check, *, page=None, frame=None, timeout=10_000):
    """Check visible, hidden, enabled, disabled, editable or checked element state."""
    locator = await get_locator(page, selector, frame)
    if check in {"visible", "hidden"}:
        return await (locator.is_visible() if check == "visible" else locator.is_hidden())
    match check:
        case "enabled":
            method = locator.is_enabled
        case "disabled":
            method = locator.is_disabled
        case "editable":
            method = locator.is_editable
        case "checked":
            method = locator.is_checked
        case _:
            raise ValueError(f"Unknown locator state {check!r}.")
    return await method(timeout=timeout)


async def snapshot(selector, *, page=None, frame=None, structured=False, depth=None):
    """Read the accessibility tree for a locator as text or structured JSON."""
    locator = await get_locator(page, selector, frame)
    observe = locator.aria_snapshot_json if structured else locator.aria_snapshot
    return await observe(depth=depth)


async def normalize(selector, *, page=None, frame=None):
    """Return a human-readable Playwright locator expression for a match."""
    locator = await get_locator(page, selector, frame)
    return str(await locator.normalize())


async def evaluate(selector, expression, arg=None, *, page=None, frame=None, all_matches=False):
    """Evaluate JavaScript with an element or a list of matching elements as its first argument."""
    locator = await get_locator(page, selector, frame)
    read = locator.evaluate_all if all_matches else locator.evaluate
    return await read(expression, arg)


async def wait_for_function(selector, expression, arg=None, *, page=None, frame=None, timeout=10_000):
    """Wait for a JavaScript predicate on a locator, re-resolving it when the page changes."""
    locator = await get_locator(page, selector, frame)
    await locator.wait_for_function(expression, arg=arg, timeout=timeout)
