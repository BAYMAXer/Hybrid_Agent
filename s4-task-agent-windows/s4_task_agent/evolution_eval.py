"""Import Windows evaluation tasks and verify their actual browser end state."""

from contextlib import contextmanager, nullcontext
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import math
from pathlib import PurePosixPath
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from zipfile import BadZipFile, ZipFile

from websockets.sync.client import connect

from examples.browser_api_smoke import _chrome, _chrome_path, _pages, _request, _wait_for
from shadow_interface.helpers import browser_cdp, docs, pdf


MAX_WORKBOOK_BYTES = 4 * 1024 * 1024
SCENES = {
    "read": "订单页面提供标题和订单编号",
    "navigate": "首页链接通往 /details",
    "wait": "点击加载后，状态由 loading 变为 ready",
    "form": "填写并提交订单表单",
    "pdf": "下载 report.pdf",
    "docx": "下载 report.docx",
}
CHECKS = {
    "url": "最终网页路径，或完整 URL，填写在期望值中",
    "text": "CSS 元素包含期望文本",
    "value": "CSS 元素的值等于期望值",
    "reply_text": "任务回复包含期望内容，适用于网页读取题",
    "submitted": "本地表单收到的字段值等于期望值，目标填 order",
    "file_exists": "下载目录中存在指定文件，期望值留空",
    "pdf_text": "指定下载 PDF 的文本包含期望内容",
    "doc_text": "指定下载 Office 文件的文本包含期望内容",
}
_TASK_COLUMNS = ("任务 ID", "分组", "场景 ID", "任务说明")
_CHECK_COLUMNS = ("任务 ID", "校验类型", "检查目标", "期望值", "权重")
_SPLITS = {"训练": "train", "验证": "validation"}
_FILE_CHECKS = {"file_exists", "pdf_text", "doc_text"}


def _filename(value):
    parts = value.split("/")
    return bool(value and all(part not in {"", ".", ".."} and not any(c in part for c in '\\:*?"<>|')
                              and not part.endswith((".", " ")) for part in parts))


def _sheet(book, name, columns):
    if name not in book.sheetnames:
        raise ValueError(f"缺少工作表「{name}」。")
    sheet = book[name]
    # Recompute dimensions from actual rows, including files produced by streaming writers.
    sheet.reset_dimensions()
    rows = sheet.iter_rows(max_col=len(columns))
    header = next(rows, ())
    if tuple(cell.value.strip() if isinstance(cell.value, str) else cell.value for cell in header) != columns:
        raise ValueError(f"「{name}」第 1 行应为：{'、'.join(columns)}")
    for number, row in enumerate(rows, 2):
        if number > 10001:
            raise ValueError(f"「{name}」最多支持 10,000 行。")
        if any(cell.data_type in {"f", "e"} for cell in row):
            raise ValueError(f"「{name}」第 {number} 行包含公式或错误单元格，请填写静态值。")
        values = ["" if cell.value is None else str(cell.value).strip() for cell in row]
        if any(values):
            yield number, values


def parse_workbook(data):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    if len(data) > MAX_WORKBOOK_BYTES:
        raise ValueError("工作簿超过 4 MiB。")
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if (len(entries) > 1000 or sum(item.file_size for item in entries) > 32 * 1024 * 1024
                    or any("vbaProject" in item.filename or item.flag_bits & 1 for item in entries)):
                raise ValueError("工作簿包含宏、加密内容，或解压后超过限制。")
        book = load_workbook(BytesIO(data), read_only=True, keep_links=False)
    except (BadZipFile, InvalidFileException, KeyError, OSError, SyntaxError) as exc:
        raise ValueError("无法读取 .xlsx 工作簿。") from exc
    try:
        tasks = {}
        positions = {}
        for number, (ident, split, scene, instruction) in _sheet(book, "任务", _TASK_COLUMNS):
            if not ident or ident in tasks or len(ident) > 96:
                raise ValueError(f"「任务」第 {number} 行的任务 ID 为空、太长或已出现。")
            if split not in _SPLITS or scene not in SCENES or not instruction or len(instruction) > 12000:
                raise ValueError(f"「任务」第 {number} 行的分组、场景 ID 或任务说明无效。")
            tasks[ident] = {"id": ident, "split": _SPLITS[split], "scene": scene, "instruction": instruction, "checks": []}
            positions[ident] = number
        for number, (ident, kind, target, expected, weight) in _sheet(book, "校验", _CHECK_COLUMNS):
            try:
                value = float(weight) if weight else 1.0
            except ValueError:
                value = 0
            if ident not in tasks or kind not in CHECKS or not 0 < value <= 1e12:
                raise ValueError(f"「校验」第 {number} 行的任务 ID、校验类型或权重无效。")
            if ((kind in _FILE_CHECKS and not _filename(target)) or (kind in {"text", "value", "submitted"} and not target)
                    or (kind not in {"value", "file_exists"} and not expected) or (kind == "file_exists" and expected)
                    or (kind == "url" and not expected.startswith(("/", "http://", "https://")))):
                raise ValueError(f"「校验」第 {number} 行的检查目标或期望值无效。")
            tasks[ident]["checks"].append({"kind": kind, "target": target, "expected": expected, "weight": value})
        for task in tasks.values():
            if task["split"] == "validation" and not task["checks"]:
                raise ValueError(f"「任务」第 {positions[task['id']]} 行是验证任务，至少需要一项校验。")
        if not tasks:
            raise ValueError("「任务」没有任务数据。")
        return {"tasks": list(tasks.values())}
    finally:
        book.close()


def _pdf_fixture():
    content = b"BT /F1 18 Tf 28 85 Td (Quarterly browser report) Tj ET"
    values = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
              b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 160] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
              b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
              f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, value in enumerate(values, 1):
        offsets.append(len(data))
        data += f"{index} 0 obj\n".encode() + value + b"\nendobj\n"
    start = len(data)
    data += (f"xref\n0 {len(values)+1}\n0000000000 65535 f \n" +
             "".join(f"{offset:010} 00000 n \n" for offset in offsets) +
             f"trailer\n<< /Root 1 0 R /Size {len(values)+1} >>\nstartxref\n{start}\n%%EOF\n").encode()
    return bytes(data)


def _doc_fixture():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Quarterly office report</w:t></w:r></w:p></w:body></w:document>')
    return data.getvalue()


@contextmanager
def _scenario(scene):
    state = {}
    bodies = {
        "read": '<h1 id="title">Orders</h1><p id="order">A123</p>',
        "navigate": '<a id="details" href="/details">Open order details</a>',
        "wait": '<button id="load" onclick="setTimeout(() => document.querySelector(\'#status\').textContent=\'ready\', 350)">Load status</button><p id="status">loading</p>',
        "form": '<form method="get" action="/submitted"><label>Order <input id="order" name="order" required></label><button id="submit">Submit</button></form>',
        "pdf": '<a id="download" href="/report.pdf" download>Download PDF report</a>',
        "docx": '<a id="download" href="/report.docx" download>Download Word report</a>',
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            if path in {"/report.pdf", "/report.docx"} and path.endswith("." + scene):
                data, mime = ((_pdf_fixture(), "application/pdf") if scene == "pdf" else
                              (_doc_fixture(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))
                self.send_response(200)
                self.send_header("Content-Disposition", f'attachment; filename="report.{scene}"')
            else:
                if path == "/":
                    body = bodies[scene]
                elif path == "/details" and scene == "navigate":
                    body = '<h1 id="title">Order details</h1>'
                elif path == "/submitted" and scene == "form":
                    state["order"] = parse_qs(url.query).get("order", [""])[0]
                    body = f'<p id="receipt">{escape(state["order"])}</p><input id="order" value="{escape(state["order"], quote=True)}" readonly>'
                else:
                    self.send_error(404)
                    return
                data = ('<!doctype html><meta charset="utf-8"><title>S4 browser benchmark</title>' + body).encode()
                mime = "text/html; charset=utf-8"
                self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/", state
        finally:
            server.shutdown()
            thread.join()


def _observe(check, targets, port, origin, downloads, state, reply):
    kind, target, expected = (check[key] for key in ("kind", "target", "expected"))
    if kind == "reply_text":
        return reply[:1200], expected in reply
    if kind == "submitted":
        return state.get(target), state.get(target) == expected
    if kind in _FILE_CHECKS:
        path = downloads.joinpath(*PurePosixPath(target).parts)
        if not path.resolve().is_relative_to(downloads) or not path.is_file():
            return None, False
        if kind == "file_exists":
            return path.name, True
        try:
            actual = pdf.text(path) if kind == "pdf_text" else docs.text_of(path)
        except (ValueError, OSError, RuntimeError, BadZipFile) as exc:
            return f"文件无法读取：{exc}", False
    elif kind == "url":
        urls = [item["url"] for item in targets]
        wanted = origin.rstrip("/") + expected if expected.startswith("/") else expected
        return urls, wanted in urls
    else:
        actual = []
        for page in targets:
            property_name = "innerText" if kind == "text" else "value"
            expression = f"document.querySelector({json.dumps(target)})?.{property_name}"
            result = browser_cdp.cdp_eval(expression, port=port, tab=page["id"], timeout=4)
            if "error" in result:
                raise RuntimeError(result["error"])
            if result.get("value") is not None:
                actual.append(str(result["value"]))
        return actual, any(expected in value if kind == "text" else expected == value for value in actual)
    return actual[:1200], expected in actual


@contextmanager
def _download_session(port, folder):
    # Chrome applies this policy to the browser connection. Keep it alive
    # until the task and its file checks have both finished.
    details = _request(port, "/json/version", timeout=4)
    path = urlsplit(details["webSocketDebuggerUrl"]).path
    with connect(f"ws://127.0.0.1:{port}{path}", proxy=None, open_timeout=5) as connection:
        connection.send(json.dumps({"id": 1, "method": "Browser.setDownloadBehavior",
                                    "params": {"behavior": "allow", "downloadPath": str(folder)}}))
        result = json.loads(connection.recv(timeout=5))
        if "error" in result:
            raise RuntimeError(f"Chrome 下载配置失败: {result['error']}")
        yield


def execute_case(task, work_dir, invoke):
    """Invoke the production runner, then score actual local browser/file state."""
    outcome = {"score": None, "passed": False, "failure_type": None, "checks": [], "run_id": None}
    downloads = (work_dir / "downloads").resolve()
    downloads.mkdir(parents=True, exist_ok=True)
    try:
        scene = task["scene"]
        with _scenario(scene) as (start_url, state), _chrome(_chrome_path(None), start_url) as port, (
            _download_session(port, downloads) if scene in {"pdf", "docx"} else nullcontext()
        ):
            tab = _wait_for(lambda: next((page for page in _pages(port) if page["url"] == start_url), None),
                            12, "本地评测页未能打开。")
            prompt = (f"{task['instruction']}\n\nLocal fixture: {start_url}\nChrome CDP port: {port}\n"
                      f"Initial tab ID: {tab['id']}\nDownload directory: {downloads}\n"
                      "Use the assigned Chrome instance and the local test page for this task.")
            run = invoke(prompt)
            result = run.get("result") or {}
            outcome["run_id"] = run.get("run_id")
            outcome["run_status"] = result.get("status")
            for key in ("elapsed_seconds", "tool_calls", "tokens"):
                outcome[key] = result.get(key)
            error = str(result.get("error") or run.get("error_detail") or run.get("error") or "")
            if not result or any(reason in error.lower() for reason in ("429", "401", "403", "credit_balance", "connection", "local model", "no model", "internal server", "api key")):
                return {**outcome, "failure_type": "infrastructure", "error": error or "没有任务结果。"}
            targets = [page for page in _pages(port) if page.get("url", "").startswith(start_url)]
            if scene in {"pdf", "docx"} and any(c["kind"] in _FILE_CHECKS for c in task["checks"]):
                expected_file = downloads / f"report.{scene}"
                try:
                    _wait_for(lambda: True if expected_file.is_file() else None, 3, "下载文件未出现。")
                except RuntimeError:
                    pass  # Missing artifacts are scored by the configured checks.
            for check in task["checks"]:
                actual, passed = _observe(check, targets, port, start_url, downloads, state, result.get("reply", ""))
                outcome["checks"].append({**check, "actual": actual, "passed": passed,
                                          "score": float(passed), "detail": f"Found {str(actual)[:1200]}; expected {check['expected']}"})
    except (OSError, RuntimeError, ValueError, BadZipFile, KeyError) as exc:
        return {**outcome, "failure_type": "infrastructure", "error": str(exc)}
    checks = outcome["checks"]
    if checks:
        score = math.fsum(item["weight"] * item["score"] for item in checks) / math.fsum(item["weight"] for item in checks)
        score = 1.0 if math.isclose(score, 1.0, abs_tol=1e-12, rel_tol=0.0) else score
        outcome.update(score=score, passed=score == 1.0)
    if outcome["run_status"] not in {"completed", "verified"}:
        outcome["failure_type"] = "task_execution"
        outcome["error"] = error
    return outcome
