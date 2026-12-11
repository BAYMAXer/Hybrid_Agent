"""Run an S4 Task Agent on Windows with Prime and the shadow interface."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from dotenv import load_dotenv

from .config import MODEL_PROVIDERS, configure_model_args
from .evolution_store import EvolutionStore
from .prime import model_endpoint, run_prime


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
SYSTEM_PROMPT = """
Complete the user's Windows task using the persistent python_repl.
{tool_intro}
Call the interface functions normally and use `await` for `attach_image`.
For a desktop screenshot, use `print(await attach_image(gui.take_screenshot()))`.
Supply a different PNG filename if you need to keep another screenshot.
Use Windows paths and shortcuts. Report the outcome you observed.
""".strip()


def _stage_interface(run_dir, *, store=None, version=None):
    if version:
        store.stage(version["id"], run_dir)
    else:
        shutil.copytree(ROOT / "shadow_interface", run_dir / "shadow_interface",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    command = [sys.executable, "-X", "utf8", "-m", "shadow_interface", "capabilities", "--available-only"]
    capabilities = subprocess.check_output(
        command,
        cwd=run_dir, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW, timeout=45,
    )
    return capabilities.split("\nUse:\n", 1)[0].strip()


def _write_json(path, value):
    """Publish a complete snapshot for dashboard readers polling during a run."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, indent=2, ensure_ascii=False)
        # A Windows reader can briefly hold the destination open without delete sharing.
        for attempt in range(5):
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.025)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_metadata(path, value):
    try:
        _write_json(path, value)
    except (OSError, UnicodeError) as exc:
        print(f"Could not write {path.name}: {exc}", file=sys.stderr)


def _publish_state(run_dir, state, **updates):
    state.update(updated_at=datetime.now(timezone.utc).isoformat(), **updates)
    _write_metadata(run_dir / "run_state.json", state)


def _read_trajectory(path):
    summary = {"model_steps": 0, "tool_calls": 0, "tool_errors": 0, "images": 0, "tokens": 0}
    ended = False
    last_message = {}
    error = None
    if path.is_file():
        with path.open(encoding="utf-8-sig", errors="replace") as records:
            for line in records:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                event_type = event.get("type")
                message = event.get("message")
                if event_type == "message_end" and isinstance(message, dict) and message.get("role") == "assistant":
                    last_message = message
                    summary["model_steps"] += 1
                    summary["tokens"] += (message.get("usage") or {}).get("totalTokens") or 0
                elif event_type == "tool_execution_end":
                    summary["tool_calls"] += 1
                    summary["tool_errors"] += bool(event.get("isError"))
                    if not event.get("isError"):
                        summary["images"] += sum(
                            item.get("type") == "image"
                            for item in ((event.get("result") or {}).get("content") or [])
                        )
                elif event_type == "agent_end":
                    ended = True
                elif event_type in {"agent_error", "prime_agent_launch_error"}:
                    error = event.get("error") or event.get("message") or event_type
    summary["reply"] = "\n".join(
        item["text"] for item in (last_message.get("content") or []) if item.get("type") == "text"
    ).strip()
    stop_reason = last_message.get("stopReason")
    if stop_reason in {"error", "aborted", "length"}:
        error = last_message.get("errorMessage") or f"Prime stopped with reason {stop_reason!r}."
    elif not ended or stop_reason != "stop":
        error = error or "Prime did not finish a complete task turn."
    return summary, error


def _parse_args():
    parser = argparse.ArgumentParser(prog="python -m s4_task_agent", description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--task", help="Natural-language task for the local desktop.")
    source.add_argument("--task-file", type=Path, help="Read the task from a UTF-8 text file.")
    parser.add_argument("--prime", type=Path, default=RUNTIME / "prime-agent" / "prime-agent.exe")
    parser.add_argument("--run-root", type=Path, default=ROOT / "runs")
    parser.add_argument("--evolution-root", type=Path, default=RUNTIME / "evolution")
    parser.add_argument("--interface-version", help="Use a specific stored interface version for this run.")
    parser.add_argument("--provider", choices=MODEL_PROVIDERS,
                        help="Use a Chat Completions endpoint or OpenAI Responses.")
    parser.add_argument("--base-url", help="Model API base URL. Defaults to the selected provider's URL.")
    parser.add_argument("--model", help="Vision model with tool calling. Defaults to the selected provider's model.")
    parser.add_argument("--api-key-env", help="Environment variable holding the endpoint's API key.")
    parser.add_argument("--context-window", type=int)
    parser.add_argument("--max-output-tokens", type=int)
    parser.add_argument("--thinking", choices=("off", "low", "medium", "high", "xhigh", "max"),
                        help="Reasoning effort. Defaults to low for OpenAI and off for compatible endpoints.")
    parser.add_argument("--timeout", type=int, default=360, help="Prime turn time limit in seconds.")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Run this command in an interactive Windows session.")
    args.prime = args.prime.resolve()
    if not args.prime.is_file():
        parser.error(f"Prime Agent executable not found at {args.prime}. Run bootstrap.py first.")
    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    configure_model_args(parser, args, os.environ)
    if args.task_file:
        try:
            args.task = args.task_file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            parser.error(str(exc))
    if not (args.task or "").strip():
        parser.error("Supply a non-empty task.")
    return args


def main():
    args = _parse_args()
    run_root = args.run_root.resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="s4-", dir=run_root))
    print(f"Run directory: {run_dir}", flush=True)

    task = args.task
    tool_intro = (
        "Import tools from `shadow_interface.helpers`. Use `gui` for the desktop, "
        "`atree` for desktop accessibility, `pdf` for PDF files, `docs` for Office and "
        "OpenDocument files, and `cli_ops` for basic OOXML inspection.\n"
        "For Chrome, use the browser tools listed below. Identify the tab, inspect the page, "
        "then choose the dedicated helper for the required action or wait. Pass the explicit tab ID "
        "for each operation across multiple tabs. Use frame tools for iframe content and download "
        "tools to confirm saved files. Use raw CDP or JavaScript when a listed helper does not cover the task."
    )
    system_prompt = SYSTEM_PROMPT.format(tool_intro=tool_intro)

    start = time.monotonic()
    state = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "task": task,
        "model": args.model,
        "provider": args.provider,
        "timeout_seconds": args.timeout,
    }
    _publish_state(run_dir, state, status="running", phase="setup")
    failure = None
    status = "completed"
    identity = {"interface_version": "bundled", "interface_commit": None}
    try:
        store = EvolutionStore(getattr(args, "evolution_root", RUNTIME / "evolution"), ROOT / "shadow_interface")
        requested = getattr(args, "interface_version", None)
        if not store.initialized and not requested and shutil.which("git"):
            store.initialize()
        version = (store.version(requested) if requested else store.active()) if store.initialized else None
        if requested and version is None:
            raise ValueError(f"Interface version {requested!r} is unavailable.")
        if version:
            identity = {"interface_version": version["id"], "interface_commit": version["commit"]}
        _publish_state(run_dir, state, **identity)
        capabilities = _stage_interface(run_dir, store=store, version=version)
        system_prompt = f"{system_prompt}\n\n{capabilities}"
        model_input = {
            "task": task,
            "system_prompt": system_prompt,
            "model": args.model,
            "provider": args.provider,
            **identity,
            "settings": {name: getattr(args, name) for name in (
                "thinking", "context_window", "max_output_tokens", "timeout",
            )},
        }
        _write_metadata(run_dir / "input.json", model_input)
        _publish_state(run_dir, state, phase="model_start")
        with model_endpoint(run_dir, RUNTIME / "local-model", args.base_url, args.model):
            _publish_state(run_dir, state, phase="executing")
            returncode = run_prime(run_dir, args, task, system_prompt)
        if returncode:
            failure = f"Prime Agent exited with code {returncode}. See prime-stderr.log."
    except subprocess.TimeoutExpired:
        status, failure = "timed_out", f"Prime exceeded the {args.timeout}s time limit."
    except KeyboardInterrupt:
        status, failure = "interrupted", "Run interrupted."
    except (OSError, ImportError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        failure = str(exc)

    _publish_state(run_dir, state, phase="finalizing")
    summary, prime_error = _read_trajectory(run_dir / "trajectory.jsonl")
    summary["screenshots"] = sorted(path.name for path in run_dir.glob("*.png") if path.is_file())
    failure = failure or prime_error
    if failure and status == "completed":
        status = "failed"
    summary.update(status=status, error=failure, elapsed_seconds=round(time.monotonic() - start, 2),
                   model=args.model, **identity)
    _write_json(run_dir / "result.json", summary)
    _publish_state(run_dir, state, status=status, phase="finished", error=failure,
                   elapsed_seconds=summary["elapsed_seconds"])
    if summary["reply"]:
        print(summary["reply"])
    print(f"Status: {status}. Model steps: {summary['model_steps']}. "
          f"Tool calls: {summary['tool_calls']}. Images: {summary['images']}.")
    if failure:
        print(failure, file=sys.stderr)
    return 130 if status == "interrupted" else int(bool(failure))


if __name__ == "__main__":
    raise SystemExit(main())
