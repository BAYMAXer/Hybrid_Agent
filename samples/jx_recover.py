"""确定性稼先附件兜底：点击页面所有 .download-icon 并保存下载。"""
from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--port", type=int, default=9340)
    args = parser.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    saved = 0
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{args.port}")
        except Exception as exc:
            print("connect failed", exc)
            return 2
        page = next((pg for ctx in browser.contexts for pg in ctx.pages
                     if "jx.huawei.com" in pg.url), None)
        if page is None:
            print("no jx page")
            browser.close()
            return 2
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1500)
        icons = page.locator(".download-icon")
        count = icons.count()
        print("icons", count)
        for i in range(count):
            try:
                with page.expect_download(timeout=30000) as event:
                    icons.nth(i).click(force=True)
                download = event.value
                name = download.suggested_filename or f"attachment-{i}.pdf"
                target = out / name
                download.save_as(str(target))
                print("saved", target, target.stat().st_size)
                saved += 1
            except Exception as exc:
                print("icon", i, "ERR", str(exc)[:150])
        browser.close()
    return 0 if saved else 2


if __name__ == "__main__":
    raise SystemExit(main())
