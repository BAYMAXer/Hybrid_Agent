from hybrid_agent.pipeline import is_attachment_target


def test_attachment_targets_bypass_dom_reference_guard():
    assert is_attachment_target("GTC2026洞察-物理AI相关议题推荐.pdf")
    assert is_attachment_target("GTC2026洞察-从GTC议题看英伟达...", [
        "D:/out/GTC2026洞察-从GTC议题看英伟达物理智能业务布局和趋势.pdf"])
    assert is_attachment_target("附件 下载图标")
    assert not is_attachment_target("搜索按钮")
    assert not is_attachment_target("")
