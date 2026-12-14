"""Verify the real Prime transport with a loopback Chat Completions fixture and a disposable key."""
import argparse
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
from unittest.mock import patch
from uuid import uuid4

from browser_first_step import local_api, serving, validation_settings
from hybrid_smoke import Fixture


def main():
    key = secrets.token_hex(18)
    model = "test-deployment/fixture-27b"
    calls = []

    class Gateway(Fixture):
        def completion_request(self):
            payload = super().completion_request()
            calls.append((self.path, self.headers.get("Authorization") == "Bearer " + key,
                          payload["model"], payload.get("stream"), payload.get("max_tokens"),
                          any(t.get("function", {}).get("name") == "python_repl" for t in payload.get("tools", []))))
            return payload

    label = "transport-" + uuid4().hex[:8]
    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Gateway)) as port, patch.dict(os.environ, {
        "S4_MODEL_PROVIDER": "compatible", "S4_MODEL_BASE_URL": f"http://127.0.0.1:{port}/v1/",
        "S4_MODEL_ID": model, "S4_MODEL_API_KEY_ENV": "S4_TEST_GATEWAY_KEY", "S4_TEST_GATEWAY_KEY": key,
    }):
        settings = validation_settings(argparse.ArgumentParser(), True)
        Gateway.instructions[:] = ["from shadow_interface.helpers import files\n"
                                   "files.write_text('transport.txt', 'gateway-ok')\n"
                                   "print(files.read_text('transport.txt'))"]
        with local_api(label, **settings) as submit:
            reply = submit("Run the synthetic file check and report the result.")
        run = Path(reply["run_dir"])
        assert reply["result"]["status"] == "completed" and "gateway-ok" in reply["result"]["reply"]
        assert (run / "transport.txt").read_text() == "gateway-ok"
        assert not (run.parent / "browser-events.jsonl").exists()
        expected = ("/v1/chat/completions", True, model, True, 2048, True)
        assert calls == [expected, expected], calls
        config = (run / "config/models.json").read_text()
        assert key not in config
        settings = json.loads((run / "input.json").read_text(encoding="utf-8"))["settings"]
        assert settings["context_window"] == 24576 and settings["max_output_tokens"] == 2048
    print("PASS offline gateway: model ID, Bearer, SSE, tool call, follow-up, token limits and file result")


if __name__ == "__main__":
    main()
