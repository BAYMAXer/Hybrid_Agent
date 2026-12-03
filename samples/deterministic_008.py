"""确定性执行 browser-008：打开稼先帖子，点击所有 .download-icon 并保存。"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = ("https://jx.huawei.com/community/comgroup/postsDetails?"
       "postId=2d043b3e2bb94b368c9a83bb5c3aea3b&noTop=true&type=freePost"
       "&previou=comments&fromHotSquare=true&tagName=GTC+2026"
       "&tagId=14aeccd67c4b461981fac8582a384e44")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--profile", default=r"D:\gui_agent_test_home\chrome-profile")
    args = parser.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            args.profile, executable_path=CHROME, headless=False,
            args=["--no-first-run", "--no-default-browser-check",
                  "--disable-features=CalculateNativeWinOcclusion"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        for _ in range(60):
            if page.locator(".download-icon").count():
                break
            time.sleep(2)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(2)
        icons = page.locator(".download-icon")
        count = icons.count()
        print("icons", count, flush=True)
        saved = 0
        for i in range(count):
            try:
                with page.expect_download(timeout=30000) as event:
                    icons.nth(i).click(force=True)
                dl = event.value
                name = dl.suggested_filename or f"attachment-{i}.pdf"
                target = out / name
                dl.save_as(str(target))
                print("saved", target, target.stat().st_size, flush=True)
                saved += 1
            except Exception as exc:
                print("icon", i, "ERR", str(exc)[:150], flush=True)
        ctx.close()
        return 0 if saved >= 4 else 2


if __name__ == "__main__":
    raise SystemExit(main())
