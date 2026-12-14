"""Browser shortcuts. Use top-level await in the existing Python REPL."""
from . import playwright_actions, playwright_observe, playwright_pages
from ._playwright_session import session
from ._playwright_targets import get_locator
from urllib.parse import urlsplit
import json
import os
from hashlib import sha256


_usage = """For websites use this exact python_repl pattern once, replacing URL with the target:
from shadow_interface.helpers import browser
print(await browser.open_and_observe("URL"))
This prints the page content immediately. If it answers the user, give the answer now and stop.
The result is a dictionary. Only use methods on the browser module. Never launch a browser yourself.
For changed pages print(await browser.observe()). Never repeat an already submitted action."""


def _url(value):
    target = urlsplit(value)
    if target.scheme not in ("https", "http") or not target.hostname or target.username is not None:
        raise ValueError("Provide an HTTP(S) URL without credentials.")
    return value


def _selector(selector):
    if isinstance(selector, str):
        if selector in ("textbox", "combobox", "checkbox", "link", "button", "searchbox"):
            return {"by": "role", "value": selector}
        if selector.startswith("e") and selector[1:].isdigit():
            return {"by": "ref", "value": selector}
    return selector


def _revision(info):
    return sha256((info["url"] + "\n" + info["snapshot"]).encode()).hexdigest()[:12]


async def _current(selector, page):
    selector = _selector(selector)
    if isinstance(selector, dict) and selector.get("by") == "ref":
        client = await session()
        current = client.page(page)
        previous = getattr(client, "observations", {}).get(current)
        if previous:
            revision, size = previous
            if _revision(await playwright_observe.snapshot(page, max_chars=size)) != revision:
                raise ValueError("Page changed. Call browser.observe() before using references.")
    return selector


async def observe(page=None, *, max_chars=3500):
    """Return a compact, current page observation. Refresh after changing page or using GUI."""
    info = await playwright_observe.snapshot(page, max_chars=max_chars)
    client = await session()
    target = client.page(page)
    links = await target.locator("a[href]:visible").evaluate_all(
        """els => els.slice(0, 8).filter(a => /^https?:$/.test(a.protocol) && !a.username)
          .map(a => ({text:a.innerText.trim().slice(0,70), href:a.href.length<=240 ? a.href : null}))""")
    if links:
        info["links"] = links
    hints = []
    if links:
        hints.append('For a new tab use print(await browser.open_link("a")) for one link or pass its href.')
    if "textbox" in info["snapshot"]:
        hints.append('To fill a single text field use await browser.fill("input", value).')
    if "button" in info["snapshot"]:
        hints.append('To click a single button once use print(await browser.click("button")).')
    if hints:
        info["tools"] = hints
    else:
        info["text"] = (await target.locator("body").inner_text(timeout=2000))[:min(max_chars, 750)]
    revision = _revision(info)
    if not hasattr(client, "observations"):
        client.observations = {}
    client.observations[target] = revision, max_chars
    if target.url != info["url"]:
        raise RuntimeError("Page changed during observation. Observe the current page again.")
    return {"page": client.page_id(target), "title": await target.title(), "revision": revision, **info}


async def open_and_observe(url, *, page=None, reload=False):
    """Navigate to a URL or site name. Re-observe an already open target unless reload=True."""
    if not urlsplit(url).scheme:
        sites = json.loads(os.getenv("AGENT_S4_SITES", "{}"))
        choices = [v for k, v in sites.items() if k.casefold() == url.casefold()]
        if len(choices) != 1:
            raise ValueError("Unknown or ambiguous site. Specify the application URL.")
        url = choices[0]
    url = _url(url)
    if reload or (await session()).page(page).url != url:
        await playwright_pages.goto(url, page=page)
    return await observe(page)


async def click(selector, *, page=None):
    """Click a CSS selector or locator dictionary, then return the new observation."""
    await playwright_actions.click(await _current(selector, page), page=page)
    return await observe(page)


async def fill(selector, value, *, page=None):
    """Fill one CSS selector or locator dictionary and report the changed field."""
    await playwright_actions.fill(await _current(selector, page), value, page=page)
    return {"filled": selector}


async def open_link(selector="a", *, page=None):
    """Open a visible anchor by CSS, locator or observed href. With one link omit selector."""
    await playwright_pages.info(page)
    if isinstance(selector, str) and selector.startswith(("http://", "https://")):
        links = await get_locator(page, "a[href]:visible")
        if not await links.evaluate_all("(els,u) => els.some(a => a.href === u)", selector):
            raise ValueError("URL does not match a visible link. Use the observed href or CSS selector.")
        url = selector
    else:
        link = await get_locator(page, await _current(selector, page))
        url = await link.evaluate("e => e.href")
    opened = await playwright_pages.open_page(_url(url))
    return await observe(opened["id"])
