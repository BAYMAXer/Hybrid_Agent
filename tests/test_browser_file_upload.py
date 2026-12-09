"""Real Chromium and two local HTTP origins. Set PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH for a custom binary."""

import hashlib
import os
import queue
import subprocess
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import which
from urllib.parse import unquote

import pytest

from hybrid_agent.actions import Action, validate_action
from hybrid_agent.adapters.windows_env import WindowsEnvironment
from hybrid_agent.pipeline import Pipeline
from hybrid_agent.pipeline_types import StepState
from hybrid_agent.verifiers import CompletionVerifier


VIDEO = b"local test video\x00\xff"
SEND_FILE = """<script>
async function sendFile(input) {
  const response = await fetch('/received/' + encodeURIComponent(input.files[0].name),
        {method: 'POST', body: input.files[0]});
  if (response.ok) {
    const row = top.document.createElement('p');
    row.textContent = await response.text();
    top.document.body.append(row);
  }
}
</script>"""
PAGES = {
    "/source": '<a href="/video" download="sample.mp4">Download video</a>',
    "/cloud": '<iframe src="/upload-form"></iframe>',
    "/upload-form": SEND_FILE + '<input hidden id="video" type="file" onchange="sendFile(this)">',
    "/dynamic": SEND_FILE + """<button id="open">Choose video</button><script>
        document.querySelector('#open').onclick = () => {
          const input = document.createElement('input');
          input.type = 'file';
          input.onchange = () => sendFile(input);
          input.click();
        };
        </script>""",
    "/ambiguous": SEND_FILE + """
        <input type="file" id="cover" onchange="fetch('/wrong-slot', {method:'POST', body:this.files[0]})">
        <input type="file" id="video" onchange="sendFile(this)">""",
}


@contextmanager
def site():
    received = queue.Queue()
    acknowledge = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/video":
                body, mime = VIDEO, "video/mp4"
            elif self.path in PAGES:
                body, mime = PAGES[self.path].encode(), "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            received.put((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            if not acknowledge.wait(timeout=15):
                self.send_error(503)
                return
            filename = unquote(self.path.rsplit("/", 1)[-1])
            body = f"Uploaded {filename} to Team Videos".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received, acknowledge
        finally:
            acknowledge.set()
            server.shutdown()
            thread.join()


@pytest.fixture(scope="module")
def browser_port(tmp_path_factory):
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if not executable and Path(pw.chromium.executable_path).is_file():
            executable = pw.chromium.executable_path
        if not executable:
            for candidate in (which("chromium"), which("google-chrome")):
                if candidate and subprocess.run([candidate, "--version"], capture_output=True, timeout=10).returncode == 0:
                    executable = candidate
                    break
        if not executable:
            pytest.skip("Install Playwright Chromium or set PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        profile = tmp_path_factory.mktemp("isolated-chromium")
        with pw.chromium.launch_persistent_context(
            profile, executable_path=executable, headless=True, args=["--remote-debugging-port=0"]
        ):
            yield int((profile / "DevToolsActivePort").read_text().splitlines()[0])


@pytest.fixture
def downloaded_video(browser_port, tmp_path, monkeypatch):
    with site() as (source, _, _), site() as (cloud, received, acknowledge):
        env = WindowsEnvironment(
            browser_port=browser_port, workspace_dir=str(tmp_path / "downloads"),
            browser_start_url=source + "/source", date_subdir=False,
        )
        # Only desktop foreground discovery depends on Windows; keep the browser adapter real.
        monkeypatch.setattr(env, "_runtime_state", lambda: {})
        try:
            env.begin_episode()
            observation = env.observe()
            link = next(n for n in observation.context[0]["nodes"] if n.get("role") == "link")
            click = Action("click", {"target_ref": link["ref"]})
            step = env.execute_routed(click, env.route_action(click, observation))
            assert step.info["dispatched"], step.info
            deadline = time.monotonic() + 5
            while not (artifacts := env.browser_event_metadata()["artifacts"]):
                assert time.monotonic() < deadline, "Browser download did not finish"
                time.sleep(0.02)
            artifact, = artifacts
            assert artifact["completed"] and artifact["sha256"] == hashlib.sha256(VIDEO).hexdigest()
            yield env, cloud, received, acknowledge, artifact
        finally:
            env.close()


@pytest.mark.parametrize("page_path", ["/cloud", "/dynamic", "/ambiguous"])
def test_upload_downloaded_video_to_second_origin(downloaded_video, page_path):
    env, cloud, received, acknowledge, artifact = downloaded_video
    session = env._get_browser_session()
    assert session.goto(cloud + page_path)["status"] == "executed"
    observation = env.observe()
    pipeline = Pipeline(model=None, grounding=None, env=env, system_prompt="")
    state = StepState(task="Upload the downloaded video to this cloud space", obs=observation)
    _, _, metadata = pipeline.compiler.compile(system="", task=state.task, memory="",
                                               blocks=observation.context, auxiliary="", images=[])
    observation.info["exposed_refs"] = metadata["exposed_refs"]
    args = {"artifact_id": artifact["artifact_id"]}
    if page_path == "/dynamic":
        trigger = next(n for n in observation.context[0]["nodes"] if n.get("role") == "button")
        args["trigger_ref"] = trigger["ref"]
    elif page_path == "/ambiguous":
        args["selector"] = "#video"
    action = Action("upload_file", args)
    assert validate_action(action) is None
    completion = CompletionVerifier(state.task, {"checks": [
        {"kind": "upload_confirmed", "url": cloud + page_path, "filename": "sample.mp4",
         "text": "Uploaded sample.mp4 to Team Videos"},
    ]})
    completion.observe(observation)
    assert completion.evaluate()["status"] != "passed"
    execution = pipeline.execute(pipeline.ground(action, state), state)
    assert execution.info["status"] == "executed" and execution.info["file_selected"] is True, execution.info
    assert received.get(timeout=5) == ("/received/sample.mp4", VIDEO)
    completion.observe(execution.obs, execution.info)
    assert completion.evaluate()["status"] != "passed"
    acknowledge.set()
    deadline = time.monotonic() + 5
    while completion.evaluate()["status"] != "passed":
        assert time.monotonic() < deadline, completion.evaluate()
        completion.observe(env.observe())


def test_rejects_ambiguous_target_and_invalid_download(downloaded_video):
    env, cloud, received, _, artifact = downloaded_video
    session = env._get_browser_session()
    assert session.goto(cloud + "/ambiguous")["status"] == "executed"
    previous_observation = env.observe().context[0]
    assert session.upload_file(artifact["artifact_id"])["dispatched"] is False
    assert session.goto(cloud + "/cloud")["status"] == "executed"
    env.observe()
    stale = session.upload_file(artifact["artifact_id"], observation_metadata=previous_observation)
    assert stale["error_code"] == "stale" and stale["dispatched"] is False, stale
    assert session.upload_file("unknown-download")["dispatched"] is False
    assert session.goto(cloud + "/dynamic")["status"] == "executed"
    snapshot = env.observe().context[0]
    trigger = next(n for n in snapshot["nodes"] if n.get("role") == "button")
    hidden_ref = session.upload_file(artifact["artifact_id"], trigger_ref=trigger["ref"],
                                     observation_metadata={**snapshot, "exposed_refs": []})
    assert hidden_ref["error_code"] == "stale" and hidden_ref["dispatched"] is False, hidden_ref
    assert session.goto(cloud + "/cloud")["status"] == "executed"
    env.observe()
    # Same size and filename, changed bytes.
    Path(artifact["path"]).write_bytes(b"X" * len(VIDEO))
    result = session.upload_file(artifact["artifact_id"], frame_url="/upload-form", selector="#video")
    assert result["status"] == "rejected" and result["dispatched"] is False, result
    assert received.empty()
