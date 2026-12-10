"""Control local Chrome tabs and read page state through DevTools."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import math
import time
from urllib.parse import quote

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


_INTERNAL_URLS = ("chrome://", "chrome-extension://", "devtools://", "about:")
_CDP_ERRORS = (OSError, ValueError, TypeError, RuntimeError, WebSocketException)


def _port_number(port):
    port = int(str(port))
    if not 1 <= port <= 65535:
        raise ValueError("CDP port must be between 1 and 65535")
    return port


def _cdp_request(port, path, method="GET", timeout=5):
    try:
        port = _port_number(port)
        with closing(HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
            connection.request(method, path)
            with connection.getresponse() as response:
                if response.status != 200:
                    return {"error": f"Chrome CDP returned HTTP {response.status} {response.reason}"}
                return json.load(response)
    except (OSError, ValueError, HTTPException) as exc:
        return {"error": f"Chrome CDP on 127.0.0.1:{port}: {exc}"}


def get_chrome_targets(port=9222):
    """List targets from a local Chrome DevTools endpoint.

    Each target includes url, title, type, and id. Start Chrome with
    --remote-debugging-port=<port> and a separate --user-data-dir first.
    """
    return _cdp_request(port, "/json")


def chrome_active_tab(port=9222):
    """Return the first ordinary page target and the tab count from local CDP.

    This uses the target order reported by Chrome. The result includes url,
    title, id, and tab_count, or an error if there are no ordinary pages.
    """
    targets = get_chrome_targets(port)
    if isinstance(targets, dict):
        return targets
    if not isinstance(targets, list):
        return {"error": "Chrome CDP did not return a target list"}
    pages = [
        target for target in targets
        if target.get("type") == "page"
        and not target.get("url", "").startswith(_INTERNAL_URLS)
    ]
    if not pages:
        return {"error": "no normal pages found"}
    top = pages[0]
    return {
        "url": top.get("url"),
        "title": top.get("title", ""),
        "id": top.get("id"),
        "tab_count": len(pages),
    }


def open_new_tab(url, port=9222):
    """Open a URL on the local Chrome DevTools endpoint and return its target."""
    encoded_url = quote(url, safe="")
    return _cdp_request(port, f"/json/new?{encoded_url}", method="PUT")


def _duration(value, name):
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return seconds


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Chrome CDP request timed out")
    return remaining


def _tab_id(port, tab, deadline):
    targets = _cdp_request(port, "/json/list", timeout=min(5, _remaining(deadline)))
    if isinstance(targets, dict) and "error" in targets:
        raise RuntimeError(targets["error"])
    if not isinstance(targets, list):
        raise RuntimeError("Chrome CDP did not return a target list")
    pages = [target for target in targets if target.get("type") == "page" and target.get("id")]
    if tab is not None:
        if not isinstance(tab, str) or not tab.strip():
            raise ValueError("tab must be a target ID or a nonempty URL/title substring")
        for page in pages:
            if page["id"] == tab:
                return page["id"]

    pages = [page for page in pages if not (page.get("url") or "").startswith(_INTERNAL_URLS)]
    if tab is not None:
        pages = [page for page in pages if tab in (page.get("url") or "")
                 or tab in (page.get("title") or "")]
        if len(pages) > 1:
            raise ValueError(f"Multiple tabs match {tab!r}. Pass an exact Chrome target ID.")
    if not pages:
        raise ValueError("No matching Chrome page tab. Use get_chrome_targets() to list tabs.")
    return pages[0]["id"]


def _call(port, target_id, method, params, deadline):
    # Resolve the WebSocket on the same loopback endpoint used for discovery.
    url = f"ws://127.0.0.1:{port}/devtools/page/{quote(target_id, safe='')}"
    request = json.dumps({"id": 1, "method": method, "params": params})
    with connect(url, proxy=None, open_timeout=_remaining(deadline), close_timeout=0.2,
                 max_size=16 * 1024 * 1024) as socket:
        socket.send(request)
        while True:
            response = json.loads(socket.recv(timeout=_remaining(deadline)))
            if response.get("id") == 1:
                break
    if "error" in response:
        error = response["error"]
        raise RuntimeError(f"{method}: {error.get('message', error)}")
    return response["result"]


def _evaluate(port, target_id, expression, await_promise, deadline):
    result = _call(port, target_id, "Runtime.evaluate", {
        "expression": expression,
        "returnByValue": True,
        "awaitPromise": await_promise,
    }, deadline)
    if "exceptionDetails" in result:
        details = result["exceptionDetails"]
        message = details.get("exception", {}).get("description") or details.get("text", "Unknown error")
        raise RuntimeError(f"JavaScript exception: {message}")
    value = result["result"]
    return {"value": value.get("value", value.get("unserializableValue", value.get("description"))),
            "type": value.get("type")}


def cdp_call(method, params=None, port=9222, tab=None, timeout=30):
    """Send a CDP command such as Page.navigate to a local Chrome page.

    Pass a target ID or unique URL/title substring as tab. With no tab, use
    the first ordinary page returned by Chrome. Return {"value": result}
    or {"error": message}. params is a Python dictionary.
    """
    try:
        if not isinstance(method, str) or not method.strip():
            raise ValueError("method must be a nonempty CDP command name")
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be a dictionary")
        port = _port_number(port)
        deadline = time.monotonic() + _duration(timeout, "timeout")
        target_id = _tab_id(port, tab, deadline)
        return {"value": _call(port, target_id, method, params or {}, deadline)}
    except _CDP_ERRORS as exc:
        return {"error": str(exc)}


def cdp_eval(expression, port=9222, tab=None, timeout=30, await_promise=True):
    """Evaluate JavaScript in a local Chrome page and return {"value", "type"}.

    Pass a target ID or unique URL/title substring as tab. By default, the
    function waits for a returned Promise. Errors return {"error": message}.
    """
    try:
        port = _port_number(port)
        deadline = time.monotonic() + _duration(timeout, "timeout")
        target_id = _tab_id(port, tab, deadline)
        return _evaluate(port, target_id, expression, await_promise, deadline)
    except _CDP_ERRORS as exc:
        return {"error": str(exc)}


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


def wait_for(expression, port=9222, tab=None, timeout=55, interval=2.0):
    """Poll a JavaScript expression in one tab until its result is truthy.

    timeout is capped at 55 seconds. Returns ready, value, and attempts.
    JavaScript or CDP errors return ready=False and an error message.
    """
    attempts = 0
    value = None
    try:
        port = _port_number(port)
        interval = _duration(interval, "interval")
        deadline = time.monotonic() + min(_duration(timeout, "timeout"), 55)
        target_id = _tab_id(port, tab, deadline)
        check = ("(async () => { const value = await (\n" + expression
                 + "\n); return {ready: Boolean(value), value}; })()")
        while time.monotonic() < deadline:
            attempts += 1
            state = _evaluate(port, target_id, check, True, deadline)["value"]
            value = state.get("value")
            if state["ready"]:
                return {"ready": True, "value": value, "attempts": attempts}
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(interval, remaining))
    except _CDP_ERRORS as exc:
        return {"ready": False, "value": value, "attempts": attempts, "error": str(exc)}
    return {"ready": False, "value": value, "attempts": attempts}
