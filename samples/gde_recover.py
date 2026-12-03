"""确定性 GDE 导出兜底：Agent 已打开 IDP 编辑器但没完成导出时使用。"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--port", type=int, default=9340)
    args = parser.parse_args()
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{args.port}")
        except Exception as exc:
            print("connect failed", exc)
            return 2
        page = next((pg for ctx in browser.contexts for pg in ctx.pages
                     if "gdemate.gts.huawei.com" in pg.url), None)
        if page is None:
            print("no gdemate page")
            browser.close()
            return 2
        editor = next((f for f in page.frames
                       if "commoneditor/IdpLiteView/editor.html" in f.url), None)
        if editor is None or editor.locator("#tree_export").count() == 0:
            print("no #tree_export")
            browser.close()
            return 2
        editor.evaluate("document.querySelector('#tree_export').click()")
        page.wait_for_timeout(2500)
        export = next((f for f in page.frames
                       if "TerminalProtocolLiteExport.html" in f.url), None)
        if export is None:
            print("no export frame")
            browser.close()
            return 2
        export.evaluate("""() => {
          const els=[...document.querySelectorAll('span,button,div')]
            .filter(e => (e.innerText||'').trim() === '导出Word');
          const el=els[els.length-1];
          if (el) (el.closest('button') || el).click();
        }""")
        for _ in range(150):
            state = export.evaluate("""() => [...document.querySelectorAll('span,button')]
              .map(e => (e.innerText||'').trim())
              .filter(t => t && t.length < 20)""")
            if "下载" in state:
                with page.expect_download(timeout=30000) as event:
                    export.evaluate("""() => {
                      const el=[...document.querySelectorAll('span,button,a')]
                        .find(e => (e.innerText||'').trim() === '下载'
                                   && e.getBoundingClientRect().width > 0);
                      if (el) (el.closest('button') || el).click();
                    }""")
                event.value.save_as(str(out))
                print("saved", out, out.stat().st_size)
                browser.close()
                return 0
            time.sleep(2)
        print("download control not found")
        browser.close()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
