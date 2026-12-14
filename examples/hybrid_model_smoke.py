"""Synthetic file and Hybrid checks. Only --configured opts into the configured model endpoint."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import time
from uuid import uuid4

from browser_first_step import DEV, add_model_option, local_api, serving, validation_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_model_option(parser)
    parser.add_argument("--guided", action="store_true", help="Give explicit method and type hints. Report separately.")
    opts = parser.parse_args()
    settings = validation_settings(parser, opts.configured)
    label = ("guided-" if opts.guided else "model-") + uuid4().hex[:8]
    marker = secrets.token_hex(3)
    order = secrets.token_hex(3)
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != "/" + order:
                self.send_error(404)
                return
            seen.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<h1>Tracking code {marker}</h1>".encode())

    with local_api(label, **settings) as submit, serving(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as port:
        folder = DEV / label
        source = folder / "order.txt"
        source.write_text(order, encoding="utf-8")
        url = f"http://127.0.0.1:{port}"
        tasks = {
            "file": f"Read the order number from the local text file {source}. Reply with only the number.",
            "hybrid": f"""Read the order number from {source}. Visit {url}/ followed by the order number.
Save the displayed tracking code alone as tracking.txt in the task folder. Read the saved file and
compare it with the original open page. Then get the active desktop window title without changing anything.
Reply with the tracking code only. Use the existing files, browser and gui helpers.""",
        }
        if opts.guided:
            tasks = {"hybrid": tasks["hybrid"] + f"""
Run these steps in order in the same python_repl. Import files, browser and gui from shadow_interface.helpers.
1. Read the string order using files.read_text with the full path {source.as_posix()} and strip whitespace.
2. Concatenate "{url}/" and order. Use await browser.open_and_observe on that address.
3. The final word of the returned dictionary's "text" string is the tracking code. Use split()[-1].
4. Use files.write_text("tracking.txt", code) and read it back with files.read_text("tracking.txt").
5. Verify this string is in the snapshot of await browser.observe(). Keep the original page open.
6. Print gui.get_active_window() directly. It returns a string.
Print the code, then return the code to the user."""}
        with (folder / "results.jsonl").open("x") as output:
            for name, task in tasks.items():
                start = time.perf_counter()
                response = submit(task)
                result = response["result"]
                run = Path(response["run_dir"])
                trace = run.parent / "browser-events.jsonl"
                windows = 0
                if trace.exists():
                    windows = sum(json.loads(r)["event"] == "window" for r in trace.read_text().splitlines())
                calls = []
                for line in (run / "trajectory.jsonl").read_text(encoding="utf-8-sig", errors="replace").splitlines():
                    if '"type":"tool_execution_start"' in line:
                        calls.append(json.loads(line)["args"].get("code", ""))
                code = "\n".join(calls)
                saved = run / "tracking.txt"
                if name == "file":
                    correct = windows == 0 and not seen and order in result["reply"]
                else:
                    correct = (windows == 1 and len(seen) == 1 and marker in result["reply"] and
                               saved.exists() and saved.read_text().strip() == marker and
                               code.count("read_text(") >= 2 and "browser.observe(" in code and
                               "gui.get_active_window(" in code)
                row = dict(case=name, model=result["model"], provider=result["provider"], guided=opts.guided,
                           status=result["status"], windows=windows, tool_errors=result["tool_errors"],
                           outcome_verified=correct and result["status"] == "completed",
                           success=correct and result["status"] == "completed" and not result["tool_errors"],
                           elapsed=round(time.perf_counter()-start, 3), run=run.name)
                print(row, flush=True)
                print(json.dumps(row), file=output, flush=True)


if __name__ == "__main__":
    main()
