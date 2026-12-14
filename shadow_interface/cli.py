"""Shadow interface CLI.

Three subcommands:
  capabilities  — list every public helper with signature + first-line docstring
  doc <name>    — show the full docstring of one helper (e.g. `doc gui.click_at`)
  call <name>   — invoke a helper function from the shell

Helper modules are auto-discovered from `helpers/`. Add docstrings to your
helpers and they surface in `capabilities` automatically — you should not
need to edit this file as you add new helpers.

Adapted from Agent S4's combined seed to show the Windows Python invocation.
"""
import argparse
import asyncio
import importlib
import inspect
import json
import os
import sys


def _discover_modules():
    """Return helper module names discovered under helpers/, alphabetical."""
    helpers_dir = os.path.join(os.path.dirname(__file__), "helpers")
    if not os.path.isdir(helpers_dir):
        return []
    out = []
    for entry in sorted(os.listdir(helpers_dir)):
        if entry.endswith(".py") and not entry.startswith("_"):
            out.append(entry[:-3])
    return out


def _public_fns(mod):
    """Yield public helpers, including re-exports from explicit compatibility modules."""
    compatibility = getattr(mod, "_compatibility_only", False)
    for name, obj in inspect.getmembers(mod, inspect.isfunction):
        if name.startswith("_"):
            continue
        if obj.__module__ != mod.__name__ and not compatibility:
            continue
        yield name, obj


def _signature(fn):
    try:
        return str(inspect.signature(fn))
    except (TypeError, ValueError):
        return "(?)"


def cmd_capabilities(args):
    """List every public helper with signature + first-line docstring."""
    if getattr(args, "summary", False):
        from .catalog import summary
        print(json.dumps(summary(), ensure_ascii=False))
        return
    modules = _discover_modules()
    available_only = getattr(args, "available_only", False)
    if args.module:
        if args.module not in modules:
            sys.exit(f"Unknown helper module: {args.module}.")
        modules = [args.module]
    print("shadow_interface helpers")
    print("=" * 60)
    for mod_name in modules:
        if args.profile == "browser" and mod_name in {"gui", "atree"}:
            continue
        if args.profile == "desktop" and (mod_name == "browser" or mod_name.startswith("playwright_")):
            continue
        try:
            mod = importlib.import_module(
                f".helpers.{mod_name}", package=__package__
            )
        except Exception as e:
            if not available_only:
                print(f"\n{mod_name}  (failed to import: {e})")
            continue
        if not args.module and getattr(mod, "_compatibility_only", False):
            continue
        check_availability = getattr(mod, "_unavailable_helpers", None)
        unavailable = check_availability() if check_availability is not None else {}
        functions = [(name, fn) for name, fn in _public_fns(mod)
                     if not available_only or name not in unavailable]
        if available_only and not functions:
            continue
        print(f"\n{mod_name}")
        print("-" * 60)
        module_doc = inspect.getdoc(mod)
        if module_doc:
            print(module_doc.splitlines()[0])
        for name, fn in functions:
            doc = inspect.getdoc(fn)
            first = (doc.split("\n", 1)[0] if doc else "").strip()
            prefix = "await " if inspect.iscoroutinefunction(fn) else ""
            line = f"  {prefix}{name}{_signature(fn)}"
            if first:
                line += f"  — {first}"
            if name in unavailable:
                line += f"  [unavailable: {unavailable[name]}]"
            print(line)
        if not functions:
            print("  (no public functions)")
    print()
    print("Use:")
    print("  python -m shadow_interface doc <module>.<function>")
    print("  python -m shadow_interface call <module>.<function> [args ...]")


def cmd_doc(args):
    """Print the full docstring of one helper function."""
    mod_name, _, fn_name = args.func_path.rpartition(".")
    if not mod_name or not fn_name:
        sys.exit("Usage: doc <module>.<function>")
    try:
        mod = importlib.import_module(
            f".helpers.{mod_name}", package=__package__
        )
    except ImportError as e:
        sys.exit(f"Module 'helpers.{mod_name}' not found: {e}")
    fn = getattr(mod, fn_name, None)
    if fn is None or not callable(fn):
        sys.exit(f"Function '{fn_name}' not found in helpers.{mod_name}")
    prefix = "await " if inspect.iscoroutinefunction(fn) else ""
    print(f"{prefix}{mod_name}.{fn_name}{_signature(fn)}")
    print()
    doc = inspect.getdoc(fn)
    print(doc if doc else "(no docstring)")


def cmd_call(args):
    """Invoke a helper. Positional args become the function args (as strings)."""
    mod_name, _, fn_name = args.func_path.rpartition(".")
    if not mod_name or not fn_name:
        sys.exit("Usage: call <module>.<function> [args ...]")
    mod = importlib.import_module(f".helpers.{mod_name}", package=__package__)
    fn = dict(_public_fns(mod)).get(fn_name)
    if fn is None:
        sys.exit(f"Unknown public helper: {args.func_path}")
    positional, keywords = args.extra, {}
    if args.json is not None:
        if positional:
            sys.exit("Supply positional strings or --json arguments.")
        try:
            payload = json.loads(args.json)
        except ValueError as exc:
            sys.exit(f"Invalid JSON arguments: {exc}")
        if isinstance(payload, dict):
            keywords = payload
        elif isinstance(payload, list):
            positional = payload
        else:
            sys.exit("--json must be an object of named arguments or an array.")
    is_async = inspect.iscoroutinefunction(fn)
    try:
        if is_async:
            from .helpers._playwright_session import disconnect

            async def invoke():
                try:
                    return await fn(*positional, **keywords)
                finally:
                    await disconnect()

            result = asyncio.run(invoke())
        else:
            result = fn(*positional, **keywords)
    except Exception as exc:
        sys.exit(str(exc))
    if result is not None:
        print(json.dumps(result, ensure_ascii=False) if is_async or args.json is not None else result)


def main():
    parser = argparse.ArgumentParser(prog="shadow_interface")
    sub = parser.add_subparsers(dest="command")
    cap_p = sub.add_parser(
        "capabilities",
        help="List all helpers with signatures + 1-line docs",
    )
    cap_p.add_argument("--module", help="List only one helper module")
    cap_p.add_argument("--summary", action="store_true", help="Summarize all available categories")
    cap_p.add_argument("--available-only", action="store_true", help="List helpers with available backends")
    cap_p.add_argument("--profile", choices=("browser", "desktop"), help="List tools for the task mode")
    doc_p = sub.add_parser("doc", help="Show full docstring of one helper")
    doc_p.add_argument("func_path", help="module.function")
    call_p = sub.add_parser("call", help="Call a helper function")
    call_p.add_argument("func_path", help="module.function")
    call_p.add_argument("extra", nargs="*")
    call_p.add_argument("--json", help="JSON object of named arguments or array of positional arguments")
    args = parser.parse_args()
    if args.command == "capabilities":
        cmd_capabilities(args)
    elif args.command == "doc":
        cmd_doc(args)
    elif args.command == "call":
        cmd_call(args)
    else:
        parser.print_help()
