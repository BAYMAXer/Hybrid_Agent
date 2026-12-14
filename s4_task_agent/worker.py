"""Private worker entry point. Only the service starts ordinary workers."""
from .__main__ import run_worker

if __name__ == "__main__":
    raise SystemExit(run_worker())
