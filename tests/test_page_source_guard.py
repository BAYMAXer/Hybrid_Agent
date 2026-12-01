from types import SimpleNamespace

from hybrid_agent.pipeline import page_source_feedback


def _state(direct=0, page_id="p1", reads=0, last=""):
    return SimpleNamespace(
        obs=SimpleNamespace(info={"ax_direct_count": direct, "page_id": page_id}),
        page_source_reads=reads, page_source_page_id=last)


def test_reject_page_source_when_ax_has_controls():
    assert "禁止" in page_source_feedback(_state(direct=12))


def test_one_source_read_per_page_then_reject():
    state = _state(direct=0, page_id="p1")
    assert page_source_feedback(state) is None
    assert state.page_source_reads == 1
    assert "禁止" in page_source_feedback(state)
    # 页面变化后允许重新读取一次
    state.obs.info["page_id"] = "p2"
    assert page_source_feedback(state) is None
