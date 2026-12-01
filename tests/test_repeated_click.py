from types import SimpleNamespace

from hybrid_agent.actions import Action
from hybrid_agent.pipeline import repeated_click_feedback


def test_same_ref_click_is_rejected():
    state = SimpleNamespace(last_action="click", last_target_ref="67")
    error = repeated_click_feedback(state, Action(action="click", args={"target_ref": "67"}))
    assert error and "target_ref" in error


def test_new_ref_click_is_allowed():
    state = SimpleNamespace(last_action="click", last_target_ref="67")
    assert repeated_click_feedback(state, Action(action="click", args={"target_ref": "68"})) is None
