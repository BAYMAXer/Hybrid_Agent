"""Observe a Chrome tab by reading visible controls or text and taking screenshots."""

from base64 import b64decode
import json
from pathlib import Path
import time

from .browser_cdp import _CDP_ERRORS, _command, _duration, _page_socket, _port_number, _tab_id, cdp_eval


def page_snapshot(selector=None, limit=50, port=9222, tab=None):
    """List visible controls and headings with names, states and usable CSS selectors.

    Limit 1–120, optional CSS subtree, main document only. The result includes the
    page URL and a truncation flag. Use browser_frames for iframe contents.
    """
    try:
        limit = int(str(limit))
        if not 1 <= limit <= 120:
            raise ValueError("limit must be between 1 and 120")
        if selector is not None and (not isinstance(selector, str) or not selector.strip()):
            raise ValueError("selector must be a nonempty CSS selector")
    except (ValueError, TypeError) as exc:
        return {"error": str(exc)}
    return cdp_eval(_snapshot_expression(selector, limit), port=port, tab=tab)


def page_text(selector=None, max_chars=20000, port=9222, tab=None):
    """Return bounded visible text from the page or a CSS-selected element.

    Returns {"value": text}, or {"error": message} for a missing element or
    a Chrome error. Pass tab as a target ID or unique URL/title substring.
    """
    try:
        limit = int(max_chars)
        if limit < 0:
            raise ValueError("max_chars must be nonnegative")
        if selector is not None and not isinstance(selector, str):
            raise ValueError("selector must be a CSS selector string")
    except (TypeError, ValueError, OverflowError) as exc:
        return {"error": str(exc)}
    element = f"document.querySelector({json.dumps(selector)})" if selector is not None else "document.body"
    expression = (
        f"(() => {{ const element = {element}; "
        f"return element ? (element.innerText ?? '').slice(0, {limit}) : null; }})()"
    )
    result = cdp_eval(expression, port=port, tab=tab)
    if "error" in result:
        return result
    if result["value"] is None:
        return {"error": "No element matches the CSS selector" if selector is not None else "Page has no body"}
    return {"value": result["value"]}


def page_screenshot(path="browser.png", port=9222, tab=None, timeout=10):
    """Activate the chosen tab, save its viewport to PNG, and return the absolute path."""
    try:
        output = Path(path).resolve()
        if output.suffix.lower() != ".png":
            raise ValueError("Screenshot path must have a .png extension")
        port = _port_number(port)
        deadline = time.monotonic() + _duration(timeout, "timeout")
        target = _tab_id(port, tab, deadline)
        with _page_socket(port, target, deadline) as socket:
            _command(socket, "Page.bringToFront", {}, deadline, 1)
            result = _command(socket, "Page.captureScreenshot", {"format": "png"}, deadline, 2)
        output.write_bytes(b64decode(result["data"], validate=True))
        return {"value": str(output)}
    except _CDP_ERRORS as exc:
        return {"error": str(exc)}


_DOM = r"""
const normalize = text => String(text || '').trim().replace(/\s+/g, ' ');
const nameOf = el => normalize(
    el.getAttribute('aria-label') ||
    (el.getAttribute('aria-labelledby') || '').split(/\s+/)
        .map(id => document.getElementById(id)?.innerText).filter(Boolean).join(' ') ||
    Array.from(el.labels || []).map(label => label.innerText).join(' ') ||
    el.getAttribute('alt') || el.getAttribute('placeholder') || el.innerText || el.title
);
const visible = el => {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.visibility === 'visible' &&
        (!el.checkVisibility || el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}));
};
const disabled = el => el.matches(':disabled') || !!el.closest('[aria-disabled="true"],[inert]');
"""


def _dom_script(args, body):
    return f"(({','.join(args)}) => {{ {_DOM}\n{body}\n }})({','.join(map(json.dumps, args.values()))})"


def _snapshot_expression(selector, limit):
    return _dom_script({"selector": selector, "limit": limit}, r"""
const root = selector === null ? document.documentElement : document.querySelector(selector);
if (!root) throw Error('No element matches the subtree selector');
const query = 'a[href],button,input:not([type=hidden]),textarea,select,summary,' +
    '[role],[contenteditable=true],[tabindex],[title],[aria-label],h1,h2,h3,h4,h5,h6,iframe';
const selectorOf = element => {
    const path = [];
    for (let el = element; el; el = el.parentElement) {
        if (el.id) {
            const id = '#' + CSS.escape(el.id);
            if (document.querySelectorAll(id).length === 1) {
                path.unshift(id);
                break;
            }
        }
        const tag = CSS.escape(el.localName);
        let index = 1;
        for (let sibling = el.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
            if (sibling.localName === el.localName) index++;
        }
        path.unshift(tag + ':nth-of-type(' + index + ')');
    }
    return path.join(' > ');
};
const elements = [];
const candidates = root.querySelectorAll(query);
const matches = root.matches(query) ? [root, ...candidates] : candidates;
let truncated = false;
for (const el of matches) {
    if (!visible(el)) continue;
    if (elements.length === limit) { truncated = true; break; }
    const rect = el.getBoundingClientRect();
    const item = {
        selector: selectorOf(el), tag: el.localName, name: nameOf(el).slice(0, 160),
        disabled: disabled(el), rect: [rect.x, rect.y, rect.width, rect.height].map(Math.round),
        in_viewport: rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight,
    };
    for (const attribute of ['role', 'type', 'title', 'placeholder', 'aria-checked', 'aria-expanded', 'aria-selected']) {
        const value = el.getAttribute(attribute);
        if (value !== null) item[attribute] = value.slice(0, 100);
    }
    const label = normalize(Array.from(el.labels || [], label => label.innerText).join(' '));
    const description = normalize((el.getAttribute('aria-describedby') || '').split(/\s+/)
        .map(id => document.getElementById(id)?.innerText).filter(Boolean).join(' '));
    if (label) item.label = label.slice(0, 100);
    if (description) item.description = description.slice(0, 100);
    if (el.matches('input[type=checkbox],input[type=radio]')) item.checked = el.checked;
    if (el.matches('a[href]')) item.href = el.getAttribute('href').slice(0, 500);
    elements.push(item);
}
return {url: location.href, title: document.title, elements, truncated};
""")
