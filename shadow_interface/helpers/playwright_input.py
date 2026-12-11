"""Send page-level keyboard, mouse and touchscreen input."""

from ._playwright_targets import get_page


async def key_press(key, *, page=None, delay=None):
    """Press a key or shortcut on the currently focused page element."""
    await (await get_page(page)).keyboard.press(key, delay=delay)


async def key_state(key, pressed, *, page=None):
    """Press down or release a key, useful for holding modifiers across actions."""
    keyboard = (await get_page(page)).keyboard
    await (keyboard.down(key) if pressed else keyboard.up(key))


async def insert_text(text, *, page=None):
    """Insert text at the page focus without sending a key event for each character."""
    await (await get_page(page)).keyboard.insert_text(text)


async def mouse_move(x, y, *, page=None, steps=None):
    """Move the pointer to viewport coordinates in CSS pixels."""
    await (await get_page(page)).mouse.move(x, y, steps=steps)


async def mouse_click(x, y, *, page=None, button="left", click_count=1, delay=None):
    """Click viewport coordinates in CSS pixels."""
    await (await get_page(page)).mouse.click(x, y, button=button, click_count=click_count, delay=delay)


async def mouse_button(pressed, *, page=None, button="left", click_count=1):
    """Press or release a mouse button at the pointer's current position."""
    mouse = (await get_page(page)).mouse
    method = mouse.down if pressed else mouse.up
    await method(button=button, click_count=click_count)


async def mouse_wheel(delta_x, delta_y, *, page=None):
    """Scroll at the current pointer position using wheel deltas in CSS pixels."""
    await (await get_page(page)).mouse.wheel(delta_x, delta_y)


async def touch(x, y, *, page=None):
    """Tap viewport coordinates. Start the task with touch support enabled."""
    await (await get_page(page)).touchscreen.tap(x, y)
