from types import SimpleNamespace

from hybrid_agent.adapters.windows_env import WindowsEnvironment


def _obs(nodes):
    return SimpleNamespace(context=[{"kind": "browser_ax", "nodes": nodes}])


def test_strict_text_ref_ignores_icon_glyph():
    obs = _obs([
        {"ref": "14", "direct": True, "name": "\ue65b导出"},
        {"ref": "51", "direct": False, "name": "导出"},
    ])
    assert WindowsEnvironment._strict_text_ref(obs, "导出") == "14"


def test_strict_text_ref_rejects_ambiguity_and_fuzzy():
    assert WindowsEnvironment._strict_text_ref(
        _obs([{"ref": "1", "direct": True, "name": "导出"},
              {"ref": "2", "direct": True, "name": "导出"}]), "导出") is None
    # 不做包含/模糊匹配，避免把卡片描述误配到无关控件
    assert WindowsEnvironment._strict_text_ref(
        _obs([{"ref": "1", "direct": True, "name": "导出全部内容"}]), "导出") is None
