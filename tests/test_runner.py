import threading
from pathlib import Path

from hybrid_agent.adapters.windows_env import WindowsEnvironment
from hybrid_agent.mcp_service.runner import GuiAgentRunner, strip_close_browser
from hybrid_agent.runtime_settings import load_runtime_settings
from tests.support import cloud_env


def test_strip_close_browser_clause():
    assert strip_close_browser("打开百度，读出标题，完成后关闭浏览器") == "打开百度，读出标题"
    assert strip_close_browser("下载文件并保存到 D:\\out 目录，完成后关闭浏览器。") == "下载文件并保存到 D:\\out 目录"
    # 整句就是关闭浏览器时不改写，避免变成空任务
    assert strip_close_browser("完成后关闭浏览器") == "完成后关闭浏览器"
    assert strip_close_browser("关闭浏览器") == "关闭浏览器"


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
