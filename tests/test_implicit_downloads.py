"""无契约下载任务的隐式完成判定（外部调用方只传 instruction 的场景）。"""
from hybrid_agent.pipeline import (download_completion_answer,
                                   implicit_download_completion)


def _fact(path, completed=True):
    return {"path": str(path), "completed": completed}


def _report(status="unknown", checks=None):
    return {"status": status, "checks": checks or [], "reason": "no deterministic completion contract"}


def test_implicit_download_passes_when_all_completed(tmp_path):
    target = tmp_path / "报告.docx"
    target.write_bytes(b"doc")
    report = implicit_download_completion(
        _report(), [_fact(target)],
        "打开 wiki 页面，导出 Word 格式，等待下载完成")
    assert report and report["status"] == "passed"
    assert report["checks"][0]["files"] == [str(target)]


def test_implicit_download_requires_download_intent(tmp_path):
    target = tmp_path / "a.pdf"
    target.write_bytes(b"x")
    assert implicit_download_completion(
        _report(), [_fact(target)], "总结这个页面的主要内容") is None


def test_implicit_download_rejects_partial_downloads(tmp_path):
    done = tmp_path / "a.pdf"
    done.write_bytes(b"x")
    assert implicit_download_completion(
        _report(), [_fact(done), _fact(tmp_path / "b.pdf", completed=False)],
        "下载全部附件") is None


def test_implicit_download_rejects_missing_file(tmp_path):
    assert implicit_download_completion(
        _report(), [_fact(tmp_path / "不存在.pdf")], "下载附件") is None


def test_implicit_download_respects_explicit_contract(tmp_path):
    target = tmp_path / "a.pdf"
    target.write_bytes(b"x")
    checks = [{"id": "c1", "kind": "download", "status": "unknown"}]
    assert implicit_download_completion(
        _report(checks=checks), [_fact(target)], "下载附件") is None


def test_download_answer_format(tmp_path):
    target = tmp_path / "报告.docx"
    target.write_bytes(b"x" * 1234)
    answer = download_completion_answer([str(target)])
    assert "报告.docx（1,234 字节）" in answer
    assert "任务完成" in answer
    assert str(tmp_path) in answer
