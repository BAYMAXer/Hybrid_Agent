"""Resolve JSON-compatible selectors using Playwright's public locator API."""

from ._playwright_session import session


async def get_page(page_id):
    client = await session()
    return client.page(page_id)


async def get_scope(page_id, frame=None):
    client = await session()
    page = client.page(page_id)
    if frame is None:
        return page
    if isinstance(frame, str):
        return client.frame(page, frame)
    scope = page
    for selector in frame:
        scope = scope.frame_locator(selector)
    return scope


_KINDS = {
    "css": "locator", "text": "get_by_text", "label": "get_by_label",
    "placeholder": "get_by_placeholder", "test_id": "get_by_test_id",
    "alt_text": "get_by_alt_text", "title": "get_by_title", "ref": "get_by_ref",
    "role": "get_by_role",
}


def resolve(scope, selector):
    if isinstance(selector, str):
        return scope.locator(selector)
    if not isinstance(selector, dict):
        raise ValueError("Provide a CSS string or a selector object with by and value.")
    by = selector.get("by", "css")
    method = _KINDS.get(by)
    if method is None or not hasattr(scope, method) or "value" not in selector:
        raise ValueError(f"Invalid selector {by!r} for this scope. Refs resolve from the page.")
    options = dict(selector.get("options", {}))
    locator = getattr(scope, method)(selector["value"], **options)
    if "inside" in selector:
        locator = resolve(locator, selector["inside"])
    if "within" in selector:
        locator = locator.within(resolve(scope, selector["within"]))
    filters = dict(selector.get("filter", {}))
    for name in ("has", "has_not"):
        if name in filters:
            filters[name] = resolve(scope, filters[name])
    if filters:
        locator = locator.filter(**filters)
    if "and" in selector:
        locator = locator.and_(resolve(scope, selector["and"]))
    if "or" in selector:
        locator = locator.or_(resolve(scope, selector["or"]))
    if "nth" in selector:
        locator = locator.nth(selector["nth"])
    if selector.get("visible"):
        locator = locator.visible()
    return locator


async def get_locator(page, selector, frame=None):
    return resolve(await get_scope(page, frame), selector)
