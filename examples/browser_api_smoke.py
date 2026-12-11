"""Verify Browser Use through the task HTTP API using local webpage fixtures."""

import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
import os
import secrets

from dotenv import load_dotenv

from s4_task_agent.evolution_eval import _scenario


CASES = ("read-page", "new-page", "dynamic-page")


def _request(port, route, timeout, token, task=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    method = "POST" if task is not None else "GET"
    data = json.dumps({"task": task}).encode("utf-8") if task is not None else None
    with closing(HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
        connection.request(method, route, body=data, headers=headers)
        response = connection.getresponse()
        content = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(f"{route} returned HTTP {response.status}: {content.get('error')}")
        return content


def _check(args, token, name):
    if name == "read-page":
        scene = "read"
        instruction = "Visit the URL and return the exact order number displayed on the page."
        expected = "A123"
    elif name == "new-page":
        scene = "navigate"
        instruction = "Visit the URL, inspect its link, open the linked URL in a new tab, and return its heading."
        expected = "Order details"
    else:
        scene = "form"
        expected = secrets.token_hex(8)
        instruction = f"Visit the URL, fill the order with {expected}, submit and report the receipt value."
    with _scenario(scene) as (origin, state):
        result = _request(args.api_port, "/tasks", args.timeout, token, f"{instruction}\nURL: {origin}")
        task = result["result"]
        if task["status"] != "completed":
            raise RuntimeError(task.get("error") or task["status"])
        if not task["tool_calls"] or expected not in task["reply"]:
            raise RuntimeError(f"Expected a browser tool result containing {expected!r}")
        if scene == "form" and state.get("order") != expected:
            raise RuntimeError("The fixture did not receive the expected form submission.")
        print(f"PASS {name} {result['run_dir']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-port", type=int, default=8765)
    parser.add_argument("--timeout", type=float, default=480)
    parser.add_argument("--case", choices=("all", *CASES), default="all")
    parser.add_argument("--token-env", default="S4_TASK_API_TOKEN")
    args = parser.parse_args()
    if not 1 <= args.api_port <= 65535 or args.timeout < 1:
        parser.error("Provide a valid --api-port and a positive --timeout.")
    load_dotenv(interpolate=False)
    token = os.getenv(args.token_env)
    _request(args.api_port, "/health", 5, token)
    for name in CASES if args.case == "all" else (args.case,):
        _check(args, token, name)


if __name__ == "__main__":
    main()
