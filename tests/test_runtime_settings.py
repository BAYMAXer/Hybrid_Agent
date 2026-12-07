import json
import os

import pytest

from hybrid_agent.runtime_settings import load_runtime_settings


def test_full_cloud_contract():
    settings = load_runtime_settings({
        "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
        "BAGENT_DECISION_MODEL": "common",
        "BAGENT_DECISION_APIKEY": "key-1",
        "BAGENT_GROUNDING_URL": "https://gw/groundingcloud",
        "BAGENT_VERIFICATION_URL": "https://gw/Jevcloud",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer cloud",
        "BAGENT_CLOUD_HW_APPKEY": "ak",
        "BAGENT_CLOUD_HW_ID": "id",
    })
    assert settings.ready
    assert settings.decision.url.endswith("/v1/messages")
    assert settings.decision.endpoint_mode == "full"
    assert settings.decision.headers["Authorization"] == "Bearer key-1"
    assert settings.grounding.endpoint_mode == "full"
    assert settings.grounding.headers == {
        "Authorization": "bearer cloud", "X-HW-APPKEY": "ak", "X-HW-ID": "id"}
    assert settings.judge.endpoint_mode == "full"
    assert settings.judge.headers["Authorization"] == "bearer cloud"
    assert settings.judge_selection_policy == "maximum_probability"
    assert "Authorization" not in settings.describe()["decision"]


def test_gateway_auth_mode_when_hw_fields_present():
    settings = load_runtime_settings({
        "BAGENT_DECISION_URL": "https://gw/Qwen27Bnew",
        "BAGENT_DECISION_APIKEY": "ignored",
        "BAGENT_DECISION_HW_APPKEY": "ak",
        "BAGENT_DECISION_HW_ID": "id",
        "BAGENT_GROUNDING_URL": "https://gw/groundingcloud",
        "BAGENT_VERIFICATION_URL": "https://gw/Jevcloud",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer cloud",
    })
    assert settings.ready
    assert settings.decision.headers == {"X-HW-APPKEY": "ak", "X-HW-ID": "id"}


def test_minimal_env_needs_only_decision_token():
    """端点/云网关凭证已内置：外部使用方只提供决策 token 即可就绪。"""
    settings = load_runtime_settings({"BAGENT_DECISION_APIKEY": "key-only"})
    assert settings.ready
    assert settings.decision.url == "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages"
    assert settings.decision.headers["Authorization"] == "Bearer key-only"
    assert settings.grounding.url == "https://apigw-dgg-b0.huawei.com/api/GUIagent/groundingcloud"
    assert settings.judge.url == "https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevcloud"
    assert settings.grounding.headers["Authorization"].startswith("bearer ")
    assert settings.grounding.headers["X-HW-APPKEY"]


def test_missing_token_is_reported_not_raised():
    settings = load_runtime_settings({})
    assert not settings.ready
    assert settings.decision is None
    joined = "；".join(settings.errors)
    assert "BAGENT_DECISION_APIKEY" in joined
    # URL 已有内置默认，不再报缺失
    assert "缺少" not in joined


def test_incomplete_auth_is_explicit():
    settings = load_runtime_settings({
        "BAGENT_DECISION_URL": "https://gw/a",
        "BAGENT_DECISION_HW_APPKEY": "only-appkey",
    })
    assert not settings.ready
    assert any("鉴权不完整" in error for error in settings.errors)
    # 云网关凭证已内置：grounding/Jev 不再因缺少显式凭证而失败
    assert settings.grounding is not None
    assert settings.judge is not None


def test_rejects_plain_http_remote_endpoint():
    settings = load_runtime_settings({
        "BAGENT_DECISION_URL": "http://insecure.example.com/v1/messages",
        "BAGENT_DECISION_APIKEY": "k",
        "BAGENT_GROUNDING_URL": "https://gw/g",
        "BAGENT_VERIFICATION_URL": "https://gw/v",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer c",
    })
    assert not settings.ready
    assert any("https" in error for error in settings.errors)


def test_allows_loopback_http():
    settings = load_runtime_settings({
        "BAGENT_DECISION_URL": "http://127.0.0.1:8080/v1/messages",
        "BAGENT_DECISION_APIKEY": "k",
        "BAGENT_GROUNDING_URL": "http://localhost:8080/g",
        "BAGENT_VERIFICATION_URL": "http://127.0.0.1:8080/v",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer c",
    })
    assert settings.ready


def test_settings_file_and_env_precedence(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "BAGENT_DECISION_URL": "https://gw/file",
        "BAGENT_DECISION_APIKEY": "file-key",
        "BAGENT_GROUNDING_URL": "https://gw/g",
        "BAGENT_VERIFICATION_URL": "https://gw/v",
        "BAGENT_CLOUD_AUTHORIZATION": "bearer file",
        "GUI_AGENT_MAX_STEPS": "12",
    }), encoding="utf-8")
    monkeypatch.setenv("GUI_AGENT_SETTINGS", str(path))
    settings = load_runtime_settings({})
    assert settings.ready
    assert settings.decision.url == "https://gw/file"
    assert settings.max_steps == 12
    # 进程环境变量优先于设置文件
    settings = load_runtime_settings({"BAGENT_DECISION_MODEL": "from-env"})
    assert settings.decision.name == "from-env"


def test_invalid_number_rejected():
    with pytest.raises(ValueError):
        load_runtime_settings({"GUI_AGENT_MCP_PORT": "not-a-number"})
    with pytest.raises(ValueError):
        load_runtime_settings({"GUI_AGENT_BROWSER_MODE": "shared"})


def test_browser_lifecycle_option():
    # 默认 service：浏览器随服务常驻（登录态保温）
    settings = load_runtime_settings({"BAGENT_DECISION_APIKEY": "k"})
    assert settings.browser_lifecycle == "service"
    # task：浏览器随任务关闭（进程干净）
    settings = load_runtime_settings({"BAGENT_DECISION_APIKEY": "k",
                                      "GUI_AGENT_BROWSER_LIFECYCLE": "task"})
    assert settings.browser_lifecycle == "task"
    assert settings.describe()["browser"]["lifecycle"] == "task"
    with pytest.raises(ValueError):
        load_runtime_settings({"GUI_AGENT_BROWSER_LIFECYCLE": "sometimes"})
