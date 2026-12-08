"""CLI 守卫测试：解压结果回读 + 同路径轮询止损。"""
from types import SimpleNamespace

from hybrid_agent.pipeline import (cli_archive_result_feedback,
                                   repeated_cli_poll_feedback)


def _state(history=None):
    return SimpleNamespace(cli_poll_history=history or [])


def _cli_action(operation="list", path="D:\\out\\extracted"):
    from hybrid_agent.actions import Action
    return Action(action="cli", args={"operation": operation, "path": path})


def test_poll_feedback_first_three_allowed():
    state = _state()
    assert repeated_cli_poll_feedback(state, _cli_action()) is None
    assert repeated_cli_poll_feedback(state, _cli_action()) is None
    assert repeated_cli_poll_feedback(state, _cli_action()) is None  # 第3次仍放行


def test_poll_feedback_fourth_rejected():
    state = _state()
    for _ in range(3):
        repeated_cli_poll_feedback(state, _cli_action())
    err = repeated_cli_poll_feedback(state, _cli_action())  # 第4次
    assert err and "不会产生新证据" in err


def test_poll_feedback_other_path_resets():
    state = _state()
    for _ in range(3):
        repeated_cli_poll_feedback(state, _cli_action())
    other = repeated_cli_poll_feedback(
        state, _cli_action(path="D:\\other"))
    assert other is None


def test_poll_feedback_ignores_non_cli():
    from hybrid_agent.actions import Action
    state = _state()
    assert repeated_cli_poll_feedback(
        state, Action(action="click", args={"target": "x"})) is None


def test_archive_feedback_expand_archive_with_dest(tmp_path):
    src = tmp_path / "pack.zip"
    src.write_bytes(b"zip")
    dest = tmp_path / "extracted"
    dest.mkdir()
    (dest / "a.docx").write_bytes(b"a")
    (dest / "b.docx").write_bytes(b"b")
    info = {"channel": "cli", "operation": "shell",
            "command": f"powershell Expand-Archive -Path '{src}' -DestinationPath '{dest}'"}
    note = cli_archive_result_feedback(info)
    assert note and "2 个条目" in note and "a.docx" in note


def test_archive_feedback_empty_dest(tmp_path):
    src = tmp_path / "pack.zip"
    src.write_bytes(b"zip")
    dest = tmp_path / "empty"
    dest.mkdir()
    info = {"channel": "cli", "operation": "shell",
            "command": f"powershell Expand-Archive -Path '{src}' -DestinationPath '{dest}'"}
    note = cli_archive_result_feedback(info)
    assert note and "为空" in note and "不要反复列目录" in note


def test_archive_feedback_ignores_non_archive():
    info = {"channel": "cli", "operation": "shell",
            "command": "dir /s /b D:\\out"}
    assert cli_archive_result_feedback(info) is None
