"""Perform actions against Playwright locators with automatic waiting."""

from ._playwright_targets import get_locator, get_scope, resolve


async def click(selector, *, page=None, frame=None, **options):
    """Click a matching element. Playwright options include button, click_count and timeout."""
    await (await get_locator(page, selector, frame)).click(**options)


async def double_click(selector, *, page=None, frame=None, **options):
    """Double-click a matching element."""
    await (await get_locator(page, selector, frame)).dblclick(**options)


async def fill(selector, value, *, page=None, frame=None, **options):
    """Set the value of an editable element and dispatch its input event."""
    await (await get_locator(page, selector, frame)).fill(value, **options)


async def clear(selector, *, page=None, frame=None, **options):
    """Clear a matching editable element."""
    await (await get_locator(page, selector, frame)).clear(**options)


async def select_option(selector, value=None, *, page=None, frame=None, **options):
    """Select from a native select using value, label or index and return selected values."""
    return await (await get_locator(page, selector, frame)).select_option(value, **options)


async def set_checked(selector, checked=True, *, page=None, frame=None, **options):
    """Set a checkbox or radio control to the specified checked state."""
    await (await get_locator(page, selector, frame)).set_checked(checked, **options)


async def hover(selector, *, page=None, frame=None, **options):
    """Hover the mouse over a matching element."""
    await (await get_locator(page, selector, frame)).hover(**options)


async def focus(selector, *, page=None, frame=None, blur=False, **options):
    """Focus a matching element or remove its focus with blur=True."""
    locator = await get_locator(page, selector, frame)
    await (locator.blur(**options) if blur else locator.focus(**options))


async def press(selector, key, *, page=None, frame=None, **options):
    """Press a key or combination such as Control+Enter on a matching element."""
    await (await get_locator(page, selector, frame)).press(key, **options)


async def type_text(selector, text, *, page=None, frame=None, **options):
    """Type text one character at a time into an element with keyboard handlers."""
    await (await get_locator(page, selector, frame)).press_sequentially(text, **options)


async def scroll_into_view(selector, *, page=None, frame=None, **options):
    """Scroll a matching element into view if necessary."""
    await (await get_locator(page, selector, frame)).scroll_into_view_if_needed(**options)


async def drag(source, target, *, page=None, frame=None, **options):
    """Drag a source locator onto a target locator within the same page or frame."""
    scope = await get_scope(page, frame)
    await resolve(scope, source).drag_to(resolve(scope, target), **options)


async def select_text(selector, *, page=None, frame=None, **options):
    """Select text in the matching element."""
    await (await get_locator(page, selector, frame)).select_text(**options)


async def tap(selector, *, page=None, frame=None, **options):
    """Tap a locator using a touch-enabled task context."""
    await (await get_locator(page, selector, frame)).tap(**options)


async def dispatch(selector, event, data=None, *, page=None, frame=None, **options):
    """Dispatch a DOM event with optional JSON event properties."""
    await (await get_locator(page, selector, frame)).dispatch_event(event, data, **options)


async def drop(selector, payload, *, page=None, frame=None, **options):
    """Drop external data or files on a matching element using Playwright's drop options."""
    await (await get_locator(page, selector, frame)).drop(payload, **options)
