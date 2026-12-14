"""Task-local named-pipe adapter. Staged outside the immutable interface snapshot."""
import asyncio
from functools import wraps
from importlib import import_module
import inspect
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

_binding = None
_ready = False
_lock = None
_installed = False


async def request(op, *, url=None, business=False):
    cfg = json.loads(os.environ["AGENT_S4_RUNTIME"])
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    transport, _ = await loop.create_pipe_connection(lambda: protocol, cfg["pipe"])
    try:
        payload = dict(key=cfg["key"], op=op, url=url, business=business)
        transport.write(json.dumps(payload).encode() + b"\n")
        raw = await reader.readline()
        if not raw:
            raise RuntimeError("Browser task has ended")
        result = json.loads(raw)
        if "error" in result:
            raise RuntimeError(result["error"])
        return result
    finally:
        transport.close()


class TaskPages:
    """Compatibility view used by both current and previously exported sessions."""

    def __init__(self, context, keeper):
        self._context = context
        self._keeper = keeper

    @property
    def pages(self):
        return [page for page in self._context.pages if page.url != self._keeper]

    def __getattr__(self, name):
        return getattr(self._context, name)


async def connect(module, original):
    global _ready, _lock, _binding
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        if _binding is None or (_ready and (not module._session or not module._session.browser.is_connected())):
            _binding = await request("connect")
            _ready = False
        os.environ["AGENT_S4_BROWSER_ENDPOINT"] = _binding["endpoint"]
        client = await original()
        if not isinstance(client.context, TaskPages):
            client.context = TaskPages(client.context, _binding["keeper"])
            client.pages = {p: f"p{i}" for i, p in enumerate(client.context.pages, 1)}
        _ready = True
        return client


def _guard(module, fn):
    """Gate direct Playwright helpers, including calls made by composite tools."""
    name = fn.__name__
    writes = module in ("playwright_actions", "playwright_input", "playwright_files") or (
        module == "playwright_events" and name in ("popup", "dialog")) or name in ("write_storage", "evaluate")

    @wraps(fn)
    async def call(*args, **kwargs):
        global _binding, _ready
        url = None
        navigation = module == "playwright_pages" and name in ("goto", "open_page")
        if navigation:
            url = args[0] if args else kwargs.get("url")
            if url:
                parsed = urlsplit(url)
                url = f"{parsed.scheme}://{parsed.netloc}"
        prior = _binding
        before = await request("before", url=url, business=writes or kwargs.get("click") is not None)
        _binding = before
        if prior and before["generation"] != prior["generation"]:
            _ready = False
            if not navigation:
                raise RuntimeError("Chrome recovered. Observe the new window before continuing.")
        if before["resumed"] and writes:
            raise RuntimeError("Login completed. Observe the current page before acting.")
        try:
            value = await fn(*args, **kwargs)
        except Exception:
            after = await request("after")
            if navigation and after["generation"] != before["generation"] and after["retry"]:
                _binding, _ready = after, False
                value = await fn(*args, **kwargs)
                before = after
            else:
                raise
        after = await request("after")
        if after["generation"] != before["generation"]:
            raise RuntimeError("Browser changed. Re-observe before continuing.")
        if after["resumed"]:
            if navigation and isinstance(value, dict):
                from shadow_interface.helpers import _playwright_session as sessions
                client = await sessions.session()
                page = client.page(value.get("id") or kwargs.get("page"))
                value["url"] = page.url
                if "title" in value:
                    value["title"] = await page.title()
            else:
                raise RuntimeError("Login completed. Check the result before repeating any action.")
        return value
    return call


def install():
    """Adapt compatible old seeds without replacing files in their exported Git trees."""
    global _installed
    if _installed or not os.getenv("AGENT_S4_RUNTIME"):
        return
    from shadow_interface import helpers
    try:
        from shadow_interface.helpers import _playwright_session as sessions
    except ImportError:
        return
    _installed = True
    if not hasattr(sessions, "_endpoint_session"):
        original = sessions.session

        async def attached():
            return await connect(sessions, original)

        sessions.session = attached
    for path in Path(helpers.__file__).parent.glob("playwright_*.py"):
        try:
            mod = import_module("shadow_interface.helpers." + path.stem)
        except ImportError:
            continue
        for name, fn in vars(mod).items():
            if not name.startswith("_") and inspect.iscoroutinefunction(fn) and fn.__module__ == mod.__name__:
                setattr(mod, name, _guard(path.stem, fn))
