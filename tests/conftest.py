import os

import pytest

BAGENT_KEYS = [
    "BAGENT_DECISION_URL", "BAGENT_DECISION_MODEL", "BAGENT_DECISION_APIKEY",
    "BAGENT_DECISION_HW_APPKEY", "BAGENT_DECISION_HW_ID",
    "BAGENT_GROUNDING_URL", "BAGENT_GROUNDING_MODEL",
    "BAGENT_VERIFICATION_URL", "BAGENT_VERIFICATION_MODEL",
    "BAGENT_CLOUD_AUTHORIZATION", "BAGENT_CLOUD_HW_APPKEY", "BAGENT_CLOUD_HW_ID",
    "BAGENT_CA_BUNDLE",
]
GUI_AGENT_KEYS = [
    "GUI_AGENT_HOME", "GUI_AGENT_SETTINGS", "GUI_AGENT_MCP_HOST", "GUI_AGENT_MCP_PORT",
    "GUI_AGENT_MAX_STEPS", "GUI_AGENT_TASK_TIMEOUT_S", "GUI_AGENT_BROWSER_PORT",
    "GUI_AGENT_BROWSER_MODE", "GUI_AGENT_CHROME_PATH", "GUI_AGENT_CA_BUNDLE",
    "GUI_AGENT_JUDGE_SELECTION", "GUI_AGENT_ALLOW_REMOTE", "GUI_AGENT_LOG_LEVEL",
]


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    """不要让本机真实配置/环境变量影响测试。"""
    for key in BAGENT_KEYS + GUI_AGENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("GUI_AGENT_HOME", str(home))
    monkeypatch.setenv("GUI_AGENT_SETTINGS", str(home / "settings.json"))
    yield


def cloud_env(**overrides):
    env = {
        "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
        "BAGENT_DECISION_MODEL": "common",
        "BAGENT_DECISION_APIKEY": "test-key",
        "BAGENT_GROUNDING_URL": "https://apigw.example.com/api/GUIagent/groundingcloud",
        "BAGENT_VERIFICATION_URL": "https://apigw.example.com/api/GUIagent/Jevcloud",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer cloud-token",
        "BAGENT_CLOUD_HW_APPKEY": "appkey",
        "BAGENT_CLOUD_HW_ID": "hw-id",
    }
    env.update(overrides)
    return env
