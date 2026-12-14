"""One monotonic login clock shared by the API, worker and progress viewer."""
import json
import time


def read_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def login_elapsed(state):
    start = state.get("waiting_since")
    return state.get("waited", 0.) + (max(0., time.monotonic() - start) if start else 0.)
