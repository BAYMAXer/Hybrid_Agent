"""决策效率修复：frame 重复检查预防 / 视觉目标误拒 / JSON 纠错反馈。"""
from types import SimpleNamespace

from hybrid_agent.actions import Action, parse_decision_error
from hybrid_agent.decision_context import current_brief
from hybrid_agent.pipeline import (Pipeline, premature_archive_delete_feedback,
                                   similar_artifact_hint)
from hybrid_agent.prompts import build_format_feedback


def _brief_state(**extra):
    return SimpleNamespace(
        queue=None, task="测试任务", execution_feedback={}, step_review={},
        step_progress={}, finish_feedback="", recovery={}, routing_hint={},
        download_facts=[], paper_resolution={}, **extra)


def test_brief_hints_frames_already_inspected():
    state = _brief_state(gde_inspected=True)
    assert "inspect_frames 已完成" in current_brief(state)
    assert "click_frame" in current_brief(state)
    state = _brief_state(gde_inspected=False)
    assert "inspect_frames 已完成" not in current_brief(state)


def _obs(nodes):
    return SimpleNamespace(
        info={"scene": {"browser_use": 1, "structure_available": True,
                        "mode": "browser_dom", "reason": "detected",
                        "snapshot_id": ""}},
        context=[{"kind": "browser_ax", "snapshot_id": "", "nodes": nodes}])


_NODES = [
    {"ref": "12", "name": "导出EXCEL", "role": "button", "direct": True, "states": {}},
    {"ref": "13", "name": "查询", "role": "button", "direct": True, "states": {}},
]


class _FakeAgent:
    """_dom_reference_feedback 只依赖 env.route_action 和 expected_files。"""

    expected_files = []

    def __init__(self, route=None):
        self.env = SimpleNamespace(route_action=route or (lambda action, obs: None))

    _dom_reference_feedback = Pipeline._dom_reference_feedback


def _state(obs):
    return SimpleNamespace(obs=obs)


def test_dom_ref_rejected_when_target_matches_exposed_node():
    """target 就是 AX 里的元素名却没带 ref：仍要求补 ref（懒惰输出要纠正）。"""
    agent = _FakeAgent()
    action = Action(action="click", args={"target": "导出EXCEL"})
    assert agent._dom_reference_feedback(action, _state(_obs(_NODES))) is not None


def test_dom_ref_allows_visual_target_not_in_ax():
    """目标不在 AX（如行内复选框未暴露）：按提示词指引走视觉定位，不再反复拒绝。

    browser-013 实测：同一个正确意图被旧守卫拒绝 8 次，每次浪费一整个决策调用。
    """
    agent = _FakeAgent()
    action = Action(action="click",
                    args={"target": "下一条记录AcceptanceDetail_20261203164129.zip左侧复选框方框"})
    assert agent._dom_reference_feedback(action, _state(_obs(_NODES))) is None


def test_dom_ref_casefold_and_whitespace_match():
    agent = _FakeAgent()
    action = Action(action="click", args={"target": "  导出excel "})
    assert agent._dom_reference_feedback(action, _state(_obs(_NODES))) is not None


def test_dom_ref_allowed_when_route_resolves():
    agent = _FakeAgent(route=lambda action, obs: {"channel": "browser_dom"})
    action = Action(action="click", args={"target": "导出EXCEL"})
    assert agent._dom_reference_feedback(action, _state(_obs(_NODES))) is None


def test_dom_ref_allowed_without_interactive_nodes():
    agent = _FakeAgent()
    action = Action(action="click", args={"target": "随便什么"})
    assert agent._dom_reference_feedback(action, _state(_obs([]))) is None


def test_parse_decision_error_locates_missing_colon():
    bad = '{"next_action":{"type":"type","target":"x","分隔符","#poNumber"}}'
    err = parse_decision_error(bad)
    assert err and "列" in err
    assert parse_decision_error('{"next_action":{"type":"click"}}') == ""


def test_format_feedback_carries_json_hints():
    feedback = build_format_feedback("输出不是合法 JSON 对象：Expecting ':' delimiter（第 1 行第 30 列附近）")
    assert "冒号" in feedback
    assert "单引号" in feedback
    plain = build_format_feedback("当前 AX 有可操作元素，但此动作没有可确定的 DOM 引用")
    assert "冒号" not in plain


# ---- 过早删除下载压缩包守卫（browser-002 实测失败模式） -----------------------

def _archive_state(tmp_path, zip_name="附件下载的压缩包.zip"):
    return SimpleNamespace(obs=SimpleNamespace(info={
        "artifacts": [{"path": str(tmp_path / zip_name), "completed": True}],
        "download_events": [],
    }))


def test_premature_archive_delete_rejected_while_expected_missing(tmp_path):
    expected = [str(tmp_path / "form1.pdf"), str(tmp_path / "word记录.docx")]
    action = Action(action="cli", args={
        "operation": "shell",
        "command": 'del "%s"' % (tmp_path / "附件下载的压缩包.zip")})
    err = premature_archive_delete_feedback(action, _archive_state(tmp_path), expected)
    assert err and "先解压" in err


def test_archive_delete_allowed_after_expected_files_exist(tmp_path):
    (tmp_path / "form1.pdf").write_bytes(b"pdf")
    (tmp_path / "word记录.docx").write_bytes(b"doc")
    expected = [str(tmp_path / "form1.pdf"), str(tmp_path / "word记录.docx")]
    action = Action(action="cli", args={
        "operation": "shell",
        "command": 'del "%s"' % (tmp_path / "附件下载的压缩包.zip")})
    assert premature_archive_delete_feedback(action, _archive_state(tmp_path), expected) is None


def test_archive_delete_ignored_for_non_downloaded_paths(tmp_path):
    expected = [str(tmp_path / "form1.pdf")]
    action = Action(action="cli", args={
        "operation": "shell",
        "command": 'del "%s"' % (tmp_path / "别的旧文件.zip")})
    assert premature_archive_delete_feedback(action, _archive_state(tmp_path), expected) is None


def test_archive_delete_ignored_for_non_destructive_cli(tmp_path):
    expected = [str(tmp_path / "form1.pdf")]
    action = Action(action="cli", args={
        "operation": "shell",
        "command": 'powershell Expand-Archive -Path "%s"' % (tmp_path / "附件下载的压缩包.zip")})
    assert premature_archive_delete_feedback(action, _archive_state(tmp_path), expected) is None


# ---- 相似产物改名提示（browser-015 实测失败模式） -----------------------------

def test_similar_artifact_hint_flags_version_mismatch(tmp_path):
    (tmp_path / "GTSLLM 27.2.0 总体测试策略.docx").write_bytes(b"doc")
    expected = [str(tmp_path / "GTSLLM_26.5.0_总体测试策略.doc")]
    hints = similar_artifact_hint(expected)
    assert hints and "cli rename" in hints[0]
    assert "GTSLLM 27.2.0 总体测试策略.docx" in hints[0]


def test_similar_artifact_hint_silent_when_file_exact(tmp_path):
    (tmp_path / "GTSLLM_26.5.0_总体测试策略.doc").write_bytes(b"doc")
    expected = [str(tmp_path / "GTSLLM_26.5.0_总体测试策略.doc")]
    assert similar_artifact_hint(expected) == []


def test_similar_artifact_hint_silent_without_similar_file(tmp_path):
    (tmp_path / "完全无关.txt").write_bytes(b"x")
    expected = [str(tmp_path / "GTSLLM_26.5.0_总体测试策略.doc")]
    assert similar_artifact_hint(expected) == []
