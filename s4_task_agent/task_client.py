"""Submit a CLI task to the same serial service used by the HTTP API."""
import argparse
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .api import PROJECT, ROOT, add_settings


def health(port):
    with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as connection:
        try:
            connection.request("GET", "/health")
        except ConnectionRefusedError:
            return False
        response = connection.getresponse()
        info = json.loads(response.read(4096))
        if (response.status != 200 or not isinstance(info, dict) or info.get("service") != "s4-hybrid"
                or info.get("project") != PROJECT):
            raise RuntimeError(f"Port {port} is in use by another service.")
        if not info["accepting"]:
            raise RuntimeError("The local S4 service is displaying logs only.")
        return info


def ensure_service(port, options):
    if info := health(port):
        return info
    command = [sys.executable, "-m", "s4_task_agent.api", "--managed", f"--port={port}"]
    for key, value in options.items():
        flag = "--" + key.replace("_", "-")
        if value is True:
            command.append(flag)
        else:
            command.extend(f"{flag}={v}" for v in (value if isinstance(value, list) else [value]))
    log = ROOT / ".runtime" / f"service-{port}.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("ab") as output:
        service = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                   cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(50):
        if service.poll() is not None:
            break
        if info := health(port):
            print(f"Started S4 service on port {port} (PID {service.pid}). Log: {log}", file=sys.stderr)
            return info
        time.sleep(.1)
    raise RuntimeError(f"Could not start S4 on port {port}. See {log}")


def submit():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_settings(parser)
    # Existing services own defaults. Forward and check only explicitly requested settings.
    for action in parser._actions:
        if action.dest not in ("help", "port"):
            action.default = argparse.SUPPRESS
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--task")
    task.add_argument("--task-file", type=Path)
    task.add_argument("--stop-service", action="store_true", help="Stop an idle CLI-started service.")
    parser.add_argument("--interface-version")
    options = vars(parser.parse_args())
    port = options.pop("port")
    if not 0 < port <= 65535:
        parser.error("Choose a port in 1–65535.")
    try:
        file = options.pop("task_file", None)
        stop = options.pop("stop_service")
        text = file.read_text(encoding="utf-8-sig") if file else options.pop("task", "")
        if not stop and not text.strip():
            parser.error("Supply a non-empty task.")
        request = {"task": text, "interface_version": options.pop("interface_version")}
        for key, value in options.items():
            if isinstance(value, Path):
                options[key] = str(value.resolve())
        if "base_url" in options:
            options["base_url"] = options["base_url"].rstrip("/")
        headers = {"Content-Type": "application/json"}
        if key := options.get("token_env"):
            if not os.getenv(key):
                parser.error(f"Set {key} to the local API bearer token.")
            headers["Authorization"] = "Bearer " + os.environ[key]
        info = health(port) if stop else ensure_service(port, options)
        if not info:
            raise RuntimeError("No S4 service is running on this port.")
        if info["managed_token"] and "Authorization" not in headers:
            token = (ROOT / ".runtime" / f"service-{port}.token").read_text(encoding="ascii")
            headers["Authorization"] = "Bearer " + token
        request["require"] = {k: v for k, v in options.items()
                              if k not in ("token_env", "mode", "browser_profile", "headed")}
        # A lost response never authorizes resubmission. The server owns the deadline.
        with closing(HTTPConnection("127.0.0.1", port, timeout=None)) as client:
            client.request("POST", "/shutdown" if stop else "/tasks", json.dumps(request), headers)
            response = client.getresponse()
            body = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(body.get("error", response.reason))
        if stop:
            print("S4 service stopping.")
            return 0
        result = body["result"]
        print("Run directory:", body["run_dir"])
        print(result.get("reply") or result.get("error") or result["status"])
        return int(result["status"] != "completed")
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        print(f"S4 request failed: {exc}. Check the task log before retrying.", file=sys.stderr)
        return 1
