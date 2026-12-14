"""Offline order round trip. Uses a disposable native Windows Edit control, never sends keys."""
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import Workbook

from browser_first_step import DEV, local_api, serving
from hybrid_smoke import Fixture, check, START


class Orders(Fixture):
    received = []

    def do_GET(self):
        self.received.append(self.path)
        self.send_response(200)
        if self.path == "/export/000123/7":
            buf = BytesIO()
            with ZipFile(buf, "w") as z:
                z.writestr("order.txt", "000123")
            self.send_header("Content-Disposition", 'attachment; filename="receipt.zip"')
            self.send_header("Content-Type", "application/zip")
            self.end_headers()
            self.wfile.write(buf.getvalue())
            return
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        if self.path == "/orders":
            self.wfile.write(b"<form action='/query'><input name='id'><button>Lookup</button></form>")
        elif self.path == "/query?id=000123":
            self.wfile.write(b"""<h1>Order 000123</h1><a href='/export/000122/6'>receipt.zip</a>
                <div id='out'>Generating</div><script>setTimeout(()=>{
                document.querySelector('#out').innerHTML='<a id="ready" href="/export/000123/7">Ready 000123 #7</a>'
                }, 300)</script>""")


# Execute in the task's kernel. Keep the synthetic app on a separate message pump.
APP = """
import threading, win32gui, win32con, queue
from shadow_interface.helpers import atree
window_title = 'S4 test ' + sentinel[1]
created = queue.Queue()
def test_app(q, title):
    main = win32gui.CreateWindow('STATIC', title, win32con.WS_OVERLAPPEDWINDOW | win32con.WS_VISIBLE,
                                100, 100, 340, 100, 0, 0, 0, None)
    edit = win32gui.CreateWindow('EDIT','',win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.WS_BORDER,
                                5, 5, 300, 32, main, 707, 0, None)
    win32gui.SetForegroundWindow(main)
    win32gui.SetFocus(edit)
    q.put((main, edit))
    while win32gui.IsWindow(main):
        win32gui.PumpWaitingMessages()
        time.sleep(.01)
import time
threading.Thread(target=test_app,args=(created,window_title),daemon=True).start()
hwnd, edit = created.get(timeout=3)
try:
    assert gui.get_active_window() == window_title
    try:
        atree.set_focused_value(hwnd, 'Different title', '707', order)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Mismatched foreground title accepted")
    assert win32gui.GetWindowText(edit) == ''
    assert atree.set_focused_value(hwnd, window_title, '707', order)['verified']
    assert win32gui.GetWindowText(edit) == order
    print('verified', order, sentinel)
finally:
    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
"""


def main():
    label = "order-" + uuid4().hex[:8]
    book = Workbook()
    book.active.title = "PO"
    for row in (["Supplier", None, "Order"], ["test", None, "000122"], ["test", None, "000123"]):
        book.active.append(row)
    dest = DEV / label / "po.xlsx"
    dest.parent.mkdir(parents=True)
    book.save(dest)
    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Orders)) as port:
        url = f"http://127.0.0.1:{port}"
        with local_api(label, base_url=url+"/v1", timeout=35) as submit:
            events = check(submit, START,
                f"""from shadow_interface.helpers import docs, cli_ops, browser, playwright_files, playwright_observe
path = files.copy({str(dest)!r}, 'copy.xlsx')['path']
order = docs.excel_cell(path, 'PO', 'Order', 3)
assert order == '000123'
print(order)""",
                f"""view = await browser.open_and_observe('{url}/orders')
await browser.fill('input', order)
result = await browser.click('button')
assert order in str(result)
print(result)""",
                """assert await playwright_observe.text('#ready') == 'Ready '+order+' #7'
receipt = await playwright_files.download('#ready')
assert receipt['size'] and os.path.isabs(receipt['path'])
print(receipt)""",
                """paths = cli_ops.extract_zip(receipt['path'], 'expanded')
assert len(paths) == 1 and files.read_text(paths[0]) == order
final = files.move(paths[0], 'sorted-'+order+'.txt')
assert files.read_text(final['path']) == order
print(final)""",
                """assert 'Ready '+order+' #7' in str(await browser.observe(view['page']))
assert sentinel[0] == os.getpid()
print(sentinel)""", APP)
            assert [x["event"] for x in events] == ["window", "business_started", "submit_reserved", "released"], events
            Fixture.instructions[:] = [
                f"""from shadow_interface.helpers import browser
for _ in range(2):
    await browser.open_and_observe('{url}/orders')
    await browser.fill('input', '000123')
    print(await browser.click('button'))"""]
            blocked = submit("Verify duplicate submit detection")
            assert blocked["result"]["status"] == "needs_review", blocked["result"]
            trace = (Path(blocked["run_dir"]).parent / "browser-events.jsonl").read_text()
            assert trace.count("submit_reserved") == trace.count("duplicate_submit_blocked") == 1
    assert Orders.received.count("/query?id=000123") == 2  # one per task, including the attempted replay
    assert Orders.received.count("/export/000123/7") == 1
    assert "/export/000122/6" not in Orders.received
    print("PASS order 000123, export, ZIP, round trip, desktop edit and duplicate-submit prevention")


if __name__ == "__main__":
    main()
