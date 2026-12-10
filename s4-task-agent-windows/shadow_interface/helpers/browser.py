"""Browser control primitives adapted from the Agent S4 seed browser module."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
from urllib.parse import quote


def _cdp_request(port, path, method="GET"):
    try:
        port = int(str(port))
        if not 1 <= port <= 65535:
            raise ValueError("CDP port must be between 1 and 65535")
        with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as connection:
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
        and not target.get("url", "").startswith(
            ("chrome://", "chrome-extension://", "devtools://", "about:")
        )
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
