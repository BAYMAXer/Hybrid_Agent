"""Act on page elements by CSS selector. Click, fill, select an option, or wait for an element."""

import time

from .browser_cdp import (
    _CDP_ERRORS, _command, _duration, _page_socket, _port_number, _runtime_value, _tab_id, cdp_eval, wait_for,
)
from .browser_page import _dom_script


def click_element(selector, port=9222, tab=None, text=None, timeout=10, expected_url=None):
    """Click one visible element using Chrome mouse events, without the desktop mouse.

    Optional text narrows CSS matches by exact name. Fails for a hidden, disabled,
    ambiguous or covered element. Pass the observed expected_url to guard navigation.
    """
    try:
        expression = _element_action(selector, expected_url, """
el.scrollIntoView({block:'center', inline:'center', behavior:'instant'});
const rect = el.getBoundingClientRect();
const left = Math.max(0, rect.left), right = Math.min(innerWidth, rect.right);
const top = Math.max(0, rect.top), bottom = Math.min(innerHeight, rect.bottom);
const x = (left + right) / 2, y = (top + bottom) / 2;
if (right <= left || bottom <= top || !el.contains(document.elementFromPoint(x, y))) {
    throw Error('Element is covered or outside the viewport');
}
return {x, y};
""", text=text)
        port = _port_number(port)
        deadline = time.monotonic() + _duration(timeout, "timeout")
        target = _tab_id(port, tab, deadline)
        with _page_socket(port, target, deadline) as socket:
            target_info = _command(socket, "Runtime.evaluate",
                                   {"expression": expression, "returnByValue": True}, deadline, 1)
            point = _runtime_value(target_info)["value"]
            for ident, (event, buttons) in enumerate((("mousePressed", 1), ("mouseReleased", 0)), 2):
                _command(socket, "Input.dispatchMouseEvent",
                         {**point, "type": event, "button": "left", "buttons": buttons, "clickCount": 1},
                         deadline, ident)
        return {"value": {"clicked": True, "id": target}}
    except _CDP_ERRORS as exc:
        return {"error": str(exc)}


def fill_element(selector, text, port=9222, tab=None, timeout=10, expected_url=None):
    """Replace one editable element's text and dispatch input/change events."""
    try:
        if not isinstance(text, str):
            raise ValueError("text must be a string")
        expression = _element_action(selector, expected_url, """
const tag = el.localName;
const textInput = tag === 'input' && ['text','search','email','tel','url','password','number']
    .includes(el.type);
if ((!textInput && tag !== 'textarea' && !el.isContentEditable) || el.readOnly ||
    el.getAttribute('aria-readonly') === 'true') throw Error('Element is not editable text');
el.focus();
if (!el.isConnected || !el.contains(document.activeElement)) throw Error('Element did not receive focus');
const read = () => el.isContentEditable ? el.textContent : el.value;
const changed = read() !== content;
if (el.isContentEditable) {
    el.textContent = content;
} else {
    const proto = textInput ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, content);
}
el.dispatchEvent(new InputEvent('input', {bubbles:true, composed:true}));
el.dispatchEvent(new Event('change', {bubbles:true}));
const valueSet = read() === content;
return {filled: valueSet, changed};
""", content=text)
    except ValueError as exc:
        return {"error": str(exc)}
    return cdp_eval(expression, port=port, tab=tab, timeout=timeout)


def select_option(selector, option, port=9222, tab=None, by="value", timeout=10, expected_url=None):
    """Select a single native select option by its exact value or label."""
    try:
        if by not in ("value", "label") or not isinstance(option, str):
            raise ValueError("Pass an option string and by='value' or by='label'")
        expression = _element_action(selector, expected_url, """
if (el.localName !== 'select' || el.multiple) throw Error('Expected a single-choice native select');
const matchesByOption = Array.from(el.options).filter(item => item[attribute] === option);
if (matchesByOption.length !== 1) {
    throw Error(matchesByOption.length ? 'Multiple options match' : 'No option matches');
}
const item = matchesByOption[0];
if (item.matches(':disabled')) throw Error('Option is disabled');
el.selectedIndex = item.index;
el.dispatchEvent(new Event('input', {bubbles:true, composed:true}));
el.dispatchEvent(new Event('change', {bubbles:true}));
return {selected: el.options[el.selectedIndex] === item, value: el.value};
""", attribute=by, option=option)
    except ValueError as exc:
        return {"error": str(exc)}
    return cdp_eval(expression, port=port, tab=tab, timeout=timeout)


def wait_for_element(selector, state="visible", port=9222, tab=None, timeout=55, interval=0.25):
    """Wait for one CSS target to be attached, visible, or hidden (including absent)."""
    if not isinstance(selector, str) or not selector.strip() or state not in ("attached", "visible", "hidden"):
        return {"ready": False, "error": "Pass a CSS selector and an attached, visible or hidden state"}
    expression = _dom_script({"selector": selector, "state": state}, """
const matches = document.querySelectorAll(selector);
if (state === 'hidden') return !Array.from(matches).some(visible);
if (matches.length > 1) throw Error('Multiple elements match');
return matches.length === 1 && (state === 'attached' || visible(matches[0]));
""")
    return wait_for(expression, port=port, tab=tab, timeout=timeout, interval=interval)


_FIND_ELEMENT = """
if (expectedUrl !== null && location.href !== expectedUrl) throw Error('Page URL changed; observe again');
const matches = Array.from(document.querySelectorAll(selector))
    .filter(el => text === null || nameOf(el) === normalize(text));
if (matches.length !== 1) throw Error(matches.length ? 'Multiple elements match' : 'No element matches');
const el = matches[0];
if (!visible(el)) throw Error('Element is hidden');
if (disabled(el)) throw Error('Element is disabled');
"""


def _element_action(selector, expected_url, body, *, text=None, **params):
    if not isinstance(selector, str) or not selector.strip():
        raise ValueError("selector must be a nonempty CSS selector")
    if text is not None and (not isinstance(text, str) or not text.strip()):
        raise ValueError("text must be a nonempty string")
    if expected_url is not None and not isinstance(expected_url, str):
        raise ValueError("expected_url must be a URL string")
    return _dom_script({"selector": selector, "text": text, "expectedUrl": expected_url, **params},
                       _FIND_ELEMENT + body)
