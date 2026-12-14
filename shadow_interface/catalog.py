"""Discover capabilities from the task's staged interface, without opening an application."""
import importlib
import inspect
import json
import sys

from shadow_interface.cli import _discover_modules, _public_fns


def available():
    for name in _discover_modules():
        try:
            mod = importlib.import_module(f"shadow_interface.helpers.{name}")
            unavailable = getattr(mod, "_unavailable_helpers", lambda: {})()
        except Exception as exc:
            if __name__ == "__main__":
                print(f"{name} unavailable: {type(exc).__name__}", file=sys.stderr)
            continue
        if getattr(mod, "_compatibility_only", False):
            continue
        fns = {key: fn for key, fn in _public_fns(mod) if key not in unavailable}
        if fns:
            yield name, mod, fns


def summary():
    """List all available categories. Expand signatures only when requested."""
    groups = {}
    for name, mod, fns in available():
        if name.startswith("playwright_"):
            groups.setdefault("Playwright", []).append(name)
        else:
            desc = inspect.getdoc(mod) or ""
            purpose = getattr(mod, "_capability", desc.partition("\n")[0])
            entry = f"{purpose[:95]} ({', '.join(list(fns)[:5])})"
            usage = getattr(mod, "_usage", None)
            groups[name] = {"summary": entry, "usage": usage[:600]} if usage else entry
    return groups


def methods(module):
    """Return the exact invocation syntax of available functions in one module."""
    for name, _, fns in available():
        if name == module:
            return [("await " if inspect.iscoroutinefunction(fn) else "") + name + "." + key +
                    str(inspect.signature(fn)) for key, fn in fns.items()]
    raise KeyError(module)


def describe(name):
    """Look up a full docstring by module.function."""
    module, _, key = name.partition(".")
    for current, _, fns in available():
        if current == module and key in fns:
            fn = fns[key]
            return f"{name}{inspect.signature(fn)}\n{inspect.getdoc(fn) or ''}"
    raise KeyError(name)


if __name__ == "__main__":
    print(json.dumps(summary(), ensure_ascii=False))
