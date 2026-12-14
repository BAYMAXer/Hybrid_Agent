"""Run one native Prime Agent session with a local S4 tool workspace."""

import asyncio
import json
import os
import shutil
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sysconfig
import time
from urllib.error import URLError
from urllib.request import urlopen
import venv

from .runtime_state import login_elapsed, read_state


LOCAL_BASE_URL = "http://127.0.0.1:18765/v1"
LOCAL_MODEL = "qwen3.5-2b"
LOCAL_CONTEXT_WINDOW = 24576
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_MODEL = "gpt-6-luna"
OPENAI_CONTEXT_WINDOW = 131072
PROVIDER = "s4-windows"


def _default_model_ids():
    try:
        with urlopen(f"{LOCAL_BASE_URL}/models", timeout=2) as response:
            return {item["id"] for item in json.load(response)["data"]}
    except (URLError, TimeoutError):
        return None


@contextmanager
def model_endpoint(run_dir, model_dir, base_url, model):
    """Start the checkout's default llama.cpp model when its port is free."""
    if base_url != LOCAL_BASE_URL or model != LOCAL_MODEL:
        yield
        return

    available = _default_model_ids()
    if available is not None:
        if model not in available:
            raise RuntimeError(f"The server at {base_url} does not offer {model!r}.")
        yield
        return

    server = model_dir / "llama-server.exe"
    weights = model_dir / "Qwen3.5-2B-Q4_K_M.gguf"
    projector = model_dir / "mmproj-F16.gguf"
    for path in (server, weights, projector):
        if not path.is_file():
            raise RuntimeError(f"Missing {path}. Supply a running model with --base-url and --model.")

    command = [
        str(server), "-m", str(weights), "--mmproj", str(projector),
        "--no-mmproj-offload", "--alias", model, "--host", "127.0.0.1",
        "--port", "18765", "--jinja", "--reasoning", "off", "--temp", "0.3",
        "-c", str(LOCAL_CONTEXT_WINDOW), "-np", "1", "-t", "8", "-tb", "12",
    ]
    log_path = run_dir / "local-model.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command, cwd=model_dir, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            deadline = time.monotonic() + 60
            while process.poll() is None and time.monotonic() < deadline:
                if model in (_default_model_ids() or ()):
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"The local model failed to start. See {log_path}.")
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()


def _write_config(config_dir, args):
    config_dir.mkdir()
    use_responses = args.provider == "openai"
    model = {
        "id": args.model,
        "name": args.model,
        "reasoning": use_responses,
        "input": ["text", "image"],
        "contextWindow": args.context_window,
        "maxTokens": args.max_output_tokens,
    }
    provider = {
        "baseUrl": args.base_url,
        "api": "openai-responses" if use_responses else "openai-completions",
        "apiKey": args.api_key_env or "local",
        "models": [model],
    }
    if use_responses:
        model["thinkingLevelMap"] = {"off": "none", "minimal": None}
    else:
        provider["compat"] = {
            "maxTokensField": "max_tokens",
            "supportsDeveloperRole": False,
            "supportsStore": False,
        }
    settings = {
        "telemetry": {"enabled": False},
        "autoRefine": {"enabled": False},
        "compaction": {
            "enabled": True,
            "reserveTokens": min(args.max_output_tokens + 4096, args.context_window // 2),
            "keepRecentTokens": min(8000, args.context_window // 3),
        },
    }
    for name, data in (("models.json", {"providers": {PROVIDER: provider}}),
                       ("settings.json", settings)):
        (config_dir / name).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _prepare_kernel(run_dir):
    """Make the staged interface importable in Prime's isolated Python startup."""
    kernel = run_dir / "kernel"
    venv.EnvBuilder(with_pip=False).create(kernel)
    packages = {sysconfig.get_path(name) for name in ("purelib", "platlib")}
    # Prime starts the kernel with -P -s and sanitizes PYTHONPATH. A private
    # site file gives it the existing dependencies and the interface for this run.
    site_setup = "import site, sys; " + "; ".join(
        [f"sys.path.insert(0, {str(run_dir)!a})"]
        + [f"site.addsitedir({path!a})" for path in sorted(packages)]
    )
    if os.getenv("AGENT_S4_RUNTIME"):
        shutil.copyfile(Path(__file__).with_name("runtime_client.py"), run_dir / "s4_runtime_client.py")
        site_setup += "; import s4_runtime_client; s4_runtime_client.install()"
    (kernel / "Lib" / "site-packages" / "s4_task.pth").write_text(site_setup + "\n", encoding="ascii")
    return kernel / "Scripts" / "python.exe"


async def run_prime(run_dir, args, task, system_prompt, *, browser_endpoint=None):
    """Record Prime's original JSONL and clean up its run-specific daemon."""
    config_dir = run_dir / "config"
    _write_config(config_dir, args)
    env = os.environ.copy()
    env.pop("AGENT_S4_NOTEPAD_FILE", None)
    env.pop("AGENT_S4_BROWSER_ENDPOINT", None)
    if browser_endpoint:
        env["AGENT_S4_BROWSER_ENDPOINT"] = browser_endpoint
    env.update(
        PRIME_AGENT_CODING_AGENT_DIR=str(config_dir),
        PRIME_AGENT_DAEMON_SOCKET=r"\\.\pipe\agent-s4-" + run_dir.name,
        PRIME_AGENT_KERNEL_PYTHON=str(_prepare_kernel(run_dir)),
        AGENT_S4_RUN_DIR=str(run_dir),
        AGENT_S4_GROUNDING_BASE_URL=args.base_url,
        AGENT_S4_GROUNDING_MODEL=args.model,
        AGENT_S4_GROUNDING_API_KEY_ENV=args.api_key_env or "",
        AGENT_S4_GROUNDING_API="responses" if args.provider == "openai" else "completions",
        PYTHONUTF8="1",
    )
    command = [
        str(args.prime), "--mode", "json", "--offline", "--no-context-files",
        "--no-skills", "--no-prompt-templates", "--cwd", str(run_dir),
        "--session-dir", str(run_dir / "sessions"),
        "--model", f"{PROVIDER}/{args.model}", "--thinking", args.thinking,
        "--system-prompt", system_prompt,
    ]
    with (
        (run_dir / "trajectory.jsonl").open("wb") as trajectory,
        (run_dir / "prime-stderr.log").open("wb") as errors,
    ):
        try:
            process = await asyncio.create_subprocess_exec(
                *command, env=env, cwd=run_dir, stdin=asyncio.subprocess.PIPE,
                stdout=trajectory, stderr=errors, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                state_path = os.getenv("AGENT_S4_RUNTIME_STATE")
                started = time.monotonic()
                async with asyncio.timeout(args.timeout) as limit:
                    if state_path:
                        loop = asyncio.get_running_loop()
                        extra = int(os.getenv("AGENT_S4_LOGIN_TIMEOUT", "300"))

                        def update_timeout():
                            nonlocal timer
                            state = read_state(Path(state_path))
                            if state.get("failure"):
                                limit.reschedule(loop.time())
                                return
                            waited = extra if state.get("waiting_since") else min(login_elapsed(state), extra)
                            remaining = args.timeout + waited - (time.monotonic() - started)
                            limit.reschedule(loop.time() + remaining)
                            timer = loop.call_later(.1, update_timeout)

                        timer = loop.call_soon(update_timeout)
                    try:
                        await process.communicate(task.encode("utf-8"))
                    finally:
                        if state_path:
                            timer.cancel()
            except (TimeoutError, asyncio.CancelledError, KeyboardInterrupt):
                if process.returncode is None:
                    try:
                        await asyncio.to_thread(
                            subprocess.run, ["taskkill.exe", "/pid", str(process.pid), "/t", "/f"],
                            stdout=errors, stderr=errors, timeout=10, check=False,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        errors.write(f"Prime process-tree shutdown failed: {exc}\n".encode("utf-8"))
                    finally:
                        if process.returncode is None:
                            try:
                                process.kill()
                            except ProcessLookupError:
                                pass
                        await process.wait()
                raise
        finally:
            try:
                await asyncio.to_thread(
                    subprocess.run, [str(args.prime), "shutdown", "--force"], env=env, cwd=run_dir,
                    stdin=subprocess.DEVNULL, stdout=errors, stderr=errors,
                    timeout=12, check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.write(f"Prime shutdown failed: {exc}\n".encode("utf-8"))
    return process.returncode
