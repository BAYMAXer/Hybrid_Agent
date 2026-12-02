from types import SimpleNamespace

from hybrid_agent.pipeline import permission_error_text


def test_detects_edm_permission_error():
    obs = SimpleNamespace(info={}, context=[{
        "kind": "browser_ax",
        "nodes": [{"ref": "18", "role": "StaticText", "name":
                   "EDM-E100: docId:M3T1A51N1197578168885948647, You do not have permission to access the document of this app."}],
    }])
    text = permission_error_text(obs)
    assert "EDM-E100" in text


def test_ignores_permission_menu():
    obs = SimpleNamespace(info={}, context=[{
        "kind": "browser_ax",
        "nodes": [{"ref": "78", "role": "link", "name": "权限管理"}],
    }])
    assert permission_error_text(obs) == ""
