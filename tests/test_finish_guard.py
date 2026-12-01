from types import SimpleNamespace

from hybrid_agent.pipeline import finish_request_feedback


def test_finish_requests_are_capped_until_new_action():
    state = SimpleNamespace(finish_attempts=0)
    assert finish_request_feedback(state, "request_finish") is None
    assert finish_request_feedback(state, "request_finish") is None
    assert "禁止" in finish_request_feedback(state, "request_finish") or \
        "不要" in finish_request_feedback(state, "request_finish")
    # 中间执行了真实动作后允许再次请求验收
    assert finish_request_feedback(state, "click") is None
    assert state.finish_attempts == 0
    assert finish_request_feedback(state, "request_finish") is None
