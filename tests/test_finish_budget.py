"""完成核查止损预算：同一子任务连续 3 次未通过 → 诚实结束（防死循环）。"""
from types import SimpleNamespace

from hybrid_agent.pipeline import note_finish_rejection


def _state(step_id="s1"):
    queue = SimpleNamespace(current={"id": step_id} if step_id else None)
    return SimpleNamespace(queue=queue, finish_rejections=0, finish_rejection_step=None)


def test_three_rejections_same_subtask_terminate():
    state = _state("s1")
    assert note_finish_rejection(state) is False  # 第 1 次：继续
    assert note_finish_rejection(state) is False  # 第 2 次：继续
    assert note_finish_rejection(state) is True   # 第 3 次：止损结束


def test_subtask_progress_resets_budget():
    state = _state("s1")
    note_finish_rejection(state)
    note_finish_rejection(state)
    # 模型推进到下一个子任务 → 计数重置
    state.queue.current = {"id": "s2"}
    assert note_finish_rejection(state) is False
    assert note_finish_rejection(state) is False
    assert note_finish_rejection(state) is True


def test_actions_do_not_reset_budget():
    """旧计数器在任何动作后清零导致循环无界；新计数只看子任务推进。"""
    state = _state("s1")
    note_finish_rejection(state)
    note_finish_rejection(state)
    # 模型做了 JS/点击等动作（子任务没变）→ 计数不清零
    assert note_finish_rejection(state) is True


def test_no_queue_never_resets():
    state = SimpleNamespace(queue=None, finish_rejections=0, finish_rejection_step=None)
    assert note_finish_rejection(state) is False
    assert note_finish_rejection(state) is False
    assert note_finish_rejection(state) is True
