from types import SimpleNamespace

from hybrid_agent.actions import Action
from hybrid_agent.pipeline import repeated_type_feedback


def test_repeated_type_on_same_target_requires_submit():
    state = SimpleNamespace(last_action="type", last_target="搜索框")
    error = repeated_type_feedback(state, Action(action="type", args={"target": "搜索框", "text": "GTSLLM"}))
    assert error and "Enter" in error


def test_type_on_new_target_is_allowed():
    state = SimpleNamespace(last_action="type", last_target="搜索框")
    assert repeated_type_feedback(state, Action(action="type", args={"target": "PO编号"})) is None
