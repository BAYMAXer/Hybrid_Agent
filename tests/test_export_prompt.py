from types import SimpleNamespace

from hybrid_agent.actions import Action
from hybrid_agent.pipeline import export_prompt_feedback


def _state():
    obs = SimpleNamespace(info={}, context=[{
        "kind": "browser_ax",
        "nodes": [
            {"ref": "18", "role": "StaticText", "name": "Excel任务提交成功，系统正在处理，可到 我的导入>", "direct": False},
            {"ref": "19", "role": "link", "name": " 导出查询", "direct": True},
            {"ref": "55", "role": "link", "name": "我的导出", "direct": True},
        ],
    }])
    return SimpleNamespace(obs=obs)


def test_export_prompt_rejects_confirm_click():
    error = export_prompt_feedback(_state(), Action(action="click", args={"target": "确定"}))
    assert error and "导出查询" in error


def test_export_prompt_allows_entry_click():
    assert export_prompt_feedback(_state(), Action(action="click", args={"target": "导出查询"})) is None
    assert export_prompt_feedback(_state(), Action(action="click", args={"target": "我的导出"})) is None
