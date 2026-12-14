"""Check the active seed, a local candidate, the CLI and the original evaluation runner in isolation."""
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

from browser_first_step import DEV, ROOT, local_api, serving
from hybrid_smoke import Fixture, check, START, END

sys.path.insert(0, str(ROOT))
from s4_task_agent import api
from s4_task_agent.evolution_eval import compatibility_cases, execute_case
from s4_task_agent.evolution_store import EvolutionStore


def main():
    label = "compat-" + uuid4().hex[:8]
    work = DEV / label
    work.mkdir(parents=True)
    seed = ROOT / ".runtime" / "evolution-playwright"
    expected = work / "expected"
    old = seed / "evolution.sqlite3"
    if old.exists():
        before = hashlib.sha256(old.read_bytes()).hexdigest()
        # Read only the Git snapshot. Never open production SQLite via EvolutionStore.
        shutil.copytree(seed / "interfaces.git", work / "store" / "interfaces.git")
        shutil.copyfile(old, work / "store" / old.name)
    store = EvolutionStore(work / "store", ROOT / "shadow_interface")
    store.initialize()
    active = store.active()
    store.stage(active["id"], expected)
    version = store.save_candidate(active["id"], {
        "shadow_interface/helpers/playwright_events.py": (ROOT / "shadow_interface/helpers/playwright_events.py").read_text(encoding="utf-8"),
        "shadow_interface/helpers/test_app.py": 'def lookup():\n    """A local app."""\n    return "fixture-77"\n',
        "shadow_interface/helpers/missing_dependency.py": 'import unavailable_s4_fixture_dependency\n',
    }, "Fixture candidate", [], [])
    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Fixture)) as port:
        url = f"http://127.0.0.1:{port}"
        with local_api(label, base_url=url+"/v1", timeout=25, evolution_root=store.root,
                       expected_interface=expected/"shadow_interface") as submit:
            a = check(submit, START, f"""from shadow_interface.helpers import playwright_pages, playwright_observe
await playwright_pages.goto('{url}/')
assert order in str(await playwright_observe.snapshot())
print(order)""", END)
            assert len(a) == 2, a
            Fixture.instructions[:] = ["""import s4_catalog
assert 'test_app' in s4_catalog.summary() and 'missing_dependency' not in s4_catalog.summary()
assert 'A local app.' in s4_catalog.describe('test_app.lookup')
from shadow_interface.helpers import test_app
assert test_app.lookup() == 'fixture-77'
print('fixture-77')"""]
            cmd = [sys.executable, "-m", "s4_task_agent", "--port", str(submit.port),
                   "--token-env", "S4_TEST_TOKEN", "--interface-version", version["id"],
                   "--task", "Call the local test app."]
            result = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=45,
                                    env={**os.environ, "S4_TEST_TOKEN": submit.token})
            assert result.returncode == 0 and not Fixture.errors, (result.stderr, Fixture.errors)
            folder = Path(result.stdout.splitlines()[0].removeprefix("Run directory: "))
            assert not (folder.parent / "browser-events.jsonl").exists()
            assert json.loads((folder / "result.json").read_text(encoding="utf-8"))["interface_commit"] == version["commit"]
            assert "test_app" in (folder / "input.json").read_text(encoding="utf-8")
            assert "fixture-77" in (folder / "trajectory.jsonl").read_text(encoding="utf-8")
            print("PASS CLI candidate", version["id"], flush=True)

            def invoke(prompt, evaluation):
                runner = work / "eval" / uuid4().hex
                runner.mkdir(parents=True)
                status, reply = api._run_task(submit.settings, prompt, runner,
                                              version_id=version["id"], evaluation=evaluation)
                assert status == 200 and not (runner / "browser-events.jsonl").exists(), str(reply)[:400]
                return reply

            for task, code in zip(compatibility_cases(), [
                "print(await playwright_observe.text('#order'))",
                """link = await playwright_observe.evaluate("document.querySelector('a').href")
print(await playwright_pages.open_page(link))""",
                """await playwright_actions.click('#load')
await playwright_events.wait_for_function("document.querySelector('#status').textContent === 'ready'")"""
            ], strict=True):
                Fixture.instructions[:] = ["from shadow_interface.helpers import playwright_actions, playwright_events, playwright_pages, playwright_observe\n" + code]
                outcome = execute_case(task, work/"eval", invoke)
                assert outcome["passed"] and not Fixture.errors, (outcome, Fixture.errors)
                print("PASS", task["id"], outcome["score"], flush=True)
    assert store.active()["commit"] == active["commit"]
    if old.exists():
        assert before == hashlib.sha256(old.read_bytes()).hexdigest()
    print("PASS original database unchanged")


if __name__ == "__main__":
    main()
