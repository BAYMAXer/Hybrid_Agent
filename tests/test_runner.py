import threading
from pathlib import Path
from types import SimpleNamespace

from hybrid_agent.adapters.windows_env import WindowsEnvironment
from hybrid_agent.mcp_service.runner import (GuiAgentRunner, apply_expected_files,
                                             expected_baseline, strip_close_browser)
from hybrid_agent.pipeline import missing_expected_files
from hybrid_agent.runtime_settings import load_runtime_settings
from tests.support import cloud_env


def test_strip_close_browser_clause():
    assert strip_close_browser("打开百度，读出标题，完成后关闭浏览器") == "打开百度，读出标题"
    assert strip_close_browser("下载文件并保存到 D:\\out 目录，完成后关闭浏览器。") == "下载文件并保存到 D:\\out 目录"
    # 整句就是关闭浏览器时不改写，避免变成空任务
    assert strip_close_browser("完成后关闭浏览器") == "完成后关闭浏览器"
    assert strip_close_browser("关闭浏览器") == "关闭浏览器"


def test_expected_files_override_model_verdict(tmp_path):
    good = tmp_path / "result.xlsx"
    good.write_bytes(b"x")
    payload = {"success": False, "termination_reason": "completion_inconclusive",
               "verification": {"status": "unknown"}}
    applied = apply_expected_files(dict(payload), [str(good)])
    assert applied["success"] is True
    assert applied["termination_reason"] == "files_verified"
    assert applied["missing_files"] == []
    assert "error" not in applied

    missing = apply_expected_files(dict(payload), [str(tmp_path / "nope.xlsx")])
    assert missing["success"] is False
    assert missing["termination_reason"] == "artifact_missing"
    assert missing["missing_files"]

    nested = tmp_path / "out" / "2026-12-01" / "result.pdf"
    nested.parent.mkdir(parents=True)
    nested.write_bytes(b"pdf")
    found = apply_expected_files(dict(payload), [str(tmp_path / "out" / "result.pdf")])
    assert found["success"] is True
    assert found["resolved_files"] == [str(nested)]

    cancelled = apply_expected_files({"success": False, "termination_reason": "cancelled"},
                                     [str(good)])
    assert cancelled["termination_reason"] == "cancelled"
    assert cancelled.get("success") is False


def test_expected_file_must_be_new_or_modified(tmp_path):
    target = tmp_path / "report.xlsx"
    target.write_bytes(b"old")
    baseline = expected_baseline([target])
    payload = {"termination_reason": "completion_inconclusive", "success": False}
    stale = apply_expected_files(dict(payload), [target], baseline)
    assert stale["success"] is False
    assert stale["termination_reason"] == "artifact_stale"

    import time
    time.sleep(0.02)
    target.write_bytes(b"new content")
    refreshed = apply_expected_files(dict(payload), [target], baseline)
    assert refreshed["success"] is True, refreshed
    assert refreshed["termination_reason"] == "files_verified"


def test_build_env_routes_downloads_to_output_dir(tmp_path):
    settings = load_runtime_settings(cloud_env())
    runner = GuiAgentRunner(settings)
    output = tmp_path / "out"
    env = runner._build_env(SimpleNamespace(output_dir=str(output)))
    try:
        assert env.downloads_dir == str(output)
        assert env.date_subdir is False
        assert output.is_dir()
    finally:
        env.close()


def test_missing_expected_files_reports_names(tmp_path):
    present = tmp_path / "out" / "2026-12-01" / "a.pdf"
    present.parent.mkdir(parents=True)
    present.write_bytes(b"x")
    assert missing_expected_files([str(tmp_path / "out" / "a.pdf")]) == []
    assert missing_expected_files([str(tmp_path / "out" / "b.pdf")]) == ["b.pdf"]


def test_runner_builds_full_endpoint_agent(tmp_path):
    settings = load_runtime_settings(cloud_env())
    runner = GuiAgentRunner(settings)
    env = WindowsEnvironment(browser_port=9999, width=1280, height=800)
    cancel = threading.Event()
    try:
        model, grounding, agent = runner._build_agent(
            env, cancel, lambda payload: None, 12,
            Path(tmp_path) / "events.jsonl", "run-test")
    finally:
        env.close()

    assert model.endpoint_mode == "full"
    assert model.cfg.url.endswith("/v1/messages")
    assert model.cfg.headers["Authorization"] == "Bearer test-key"
    assert grounding.endpoint_mode == "full"
    assert grounding.headers["Authorization"] == "bearer cloud-token"
    assert agent.cancel_event is cancel
    assert agent.max_steps == 12
    assert "browser" in agent.system_prompt.lower() or "浏览器" in agent.system_prompt
