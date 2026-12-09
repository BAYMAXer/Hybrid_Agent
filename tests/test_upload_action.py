from types import SimpleNamespace

import pytest

from hybrid_agent.actions import action_from_decision, get_action_spec, validate_action
from hybrid_agent.decision_context import action_scope, current_brief, system_sections
from hybrid_agent.decision_modes import DecisionMode


def upload(**args):
    return action_from_decision({"next_action": {"type": "upload_file", **args}})


def test_upload_schema_supports_direct_or_triggered_selection():
    spec = get_action_spec("upload_file")
    assert (spec.kind, spec.resolve, spec.params) == ("browser", "none", ["artifact_id"])
    for target in ({}, {"selector": "#video", "frame_url": "/media"}, {"trigger_ref": "12"}):
        assert validate_action(upload(artifact_id="download-1", **target)) is None


@pytest.mark.parametrize("args", [
    {},
    {"artifact_id": " "},
    {"artifact_id": 42},
    {"artifact_id": "/tmp/video.mp4"},
    {"artifact_id": r"C:\Downloads\video.mp4"},
    {"artifact_id": "download-1", "path": "/tmp/video.mp4"},
    {"artifact_id": "download-1", "selector": "#file", "trigger_ref": "12"},
    {"artifact_id": "download-1", "trigger_ref": 12},
    {"artifact_id": "download-1", "frame_url": ""},
])
def test_upload_schema_rejects_invalid_operands(args):
    assert validate_action(upload(**args))


def test_upload_menu_requires_browser_surface_and_completed_receipt():
    obs = SimpleNamespace(info={}, context=[])
    for mode in ("dom", "gui"):
        profile = DecisionMode(mode, "browser", "test")
        obs.info["artifacts"] = [{"artifact_id": "video", "completed": False}]
        assert "upload_file" not in action_scope(None, obs, profile=profile)
        obs.info["artifacts"][0]["completed"] = True
        names = action_scope(None, obs, profile=profile)
        assert "upload_file" in names
        menu = dict(system_sections(names, obs, profile=profile))["actions"]
        assert "upload_file(artifact_id)" in menu and "trigger_ref" in menu
    for mode, surface in (("dialog", "browser"), ("observe", "browser"), ("gui", "desktop"), ("cli", "terminal")):
        assert "upload_file" not in action_scope(None, obs, profile=DecisionMode(mode, surface, "test"))


def test_upload_source_id_is_visible_in_decision_brief():
    state = SimpleNamespace(queue=None, task="下载后上传视频", execution_feedback={}, step_review={},
                            step_progress={}, finish_feedback="", recovery={}, routing_hint={},
                            download_facts=[{"status": "passed", "completed": True,
                                             "artifact_id": "download-1", "path": "/work/video.mp4"}])
    assert '"artifact_id": "download-1"' in current_brief(state)
