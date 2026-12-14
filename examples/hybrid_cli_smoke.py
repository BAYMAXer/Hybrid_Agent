"""Exercise CLI auto-start and graceful shutdown against a local fixture and a private store."""
import os
import socket
import subprocess
import sys
import time
from http.server import ThreadingHTTPServer
from uuid import uuid4

from browser_first_step import DEV, ROOT, serving
from hybrid_smoke import Fixture, START, BROWSER, END


def main():
    folder = DEV / ("cli-" + uuid4().hex[:8])
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = [sys.executable, "-m", "s4_task_agent", "--port", str(port)]
    marker = ROOT / ".runtime" / f"service-{port}.token"
    def invoke(*args):
        return subprocess.run([*base, *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", timeout=60, env={**os.environ, "PYTHONUTF8": "1"})
    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Fixture)) as model:
        origin = f"http://127.0.0.1:{model}"
        try:
            Fixture.instructions[:] = [START, BROWSER.format(origin), END]
            result = invoke("--task", "Use local fixture", "--provider", "compatible", "--model", "qwen3.5-2b",
                            "--base-url", origin+"/v1", "--run-root", str(folder/"runs"),
                            "--evolution-root", str(folder/"store"), "--profile-dir", str(folder/"chrome"),
                            "--context-window", "24576", "--max-output-tokens", "2048", "--timeout", "20")
            assert not result.returncode and not Fixture.errors and not Fixture.instructions, (result.stdout, Fixture.errors)
            assert marker.exists()
            bad = invoke("--task", "Reject mismatched configuration", "--timeout", "1")
            assert bad.returncode and "differs" in bad.stdout, bad.stdout
            Fixture.instructions[:] = [START, END]
            result = invoke("--task", "Read a text file containing https://example.invalid/")
            assert not result.returncode and not Fixture.errors and not Fixture.instructions, (result.stdout, Fixture.errors)
            assert len(list((folder/"runs").glob("*/browser-events.jsonl"))) == 1
        finally:
            if marker.exists():
                stopped = invoke("--stop-service")
                assert not stopped.returncode, stopped.stdout
                for _ in range(60):
                    if not marker.exists():
                        break
                    time.sleep(.1)
                assert not marker.exists()
    print("PASS managed CLI, API reuse, setting mismatch and graceful shutdown")


if __name__ == "__main__":
    main()
