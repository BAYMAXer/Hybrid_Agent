"""Find, open, activate and close Chrome tabs. Use the tab ID for subsequent tools."""

import time
from urllib.parse import quote

from .browser_cdp import _CDP_ERRORS, _INTERNAL_URLS, _call, _cdp_request, _port_number, _tab_id


def list_tabs(port=9222):
    """List ordinary page tabs as {tabs: [{id, url, title}, ...]}."""
    targets = get_chrome_targets(port)
    if not isinstance(targets, list):
        return targets if isinstance(targets, dict) else {"error": "Invalid CDP target list"}
    return {"tabs": [
        {"id": page["id"], "url": page.get("url", ""), "title": page.get("title", "")}
        for page in targets if page.get("type") == "page" and page.get("id")
        and not (page.get("url") or "").startswith(_INTERNAL_URLS)
    ]}


def open_new_tab(url, port=9222):
    """Open a URL on the local Chrome DevTools endpoint and return its target."""
    encoded_url = quote(url, safe="")
    return _cdp_request(port, f"/json/new?{encoded_url}", method="PUT")


def activate_tab(tab, port=9222):
    """Bring an explicitly identified Chrome tab to the front."""
    return _change_tab(tab, port, "activate")


def close_tab(tab, port=9222):
    """Close an explicitly identified Chrome tab and return its ID."""
    return _change_tab(tab, port, "close")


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


def get_chrome_targets(port=9222):
    """List targets from a local Chrome DevTools endpoint.

    Each target includes url, title, type, and id. Start Chrome with
    --remote-debugging-port=<port> and a separate --user-data-dir first.
    """
    return _cdp_request(port, "/json")


def _change_tab(tab, port, operation):
    try:
        port = _port_number(port)
        if not isinstance(tab, str) or not tab.strip():
            raise ValueError("Pass a tab ID or unique URL/title substring")
        target = _tab_id(port, tab, time.monotonic() + 5)
        if operation == "activate":
            _call(port, target, "Page.bringToFront", {}, time.monotonic() + 5)
        else:
            result = _cdp_request(port, f"/json/close/{quote(target, safe='')}", as_json=False)
            if isinstance(result, dict) and "error" in result:
                return result
        return {"id": target}
    except _CDP_ERRORS as exc:
        return {"error": str(exc)}
