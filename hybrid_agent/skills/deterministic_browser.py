"""确定性浏览器技能：不依赖模型的长流程/iframe/遮挡层任务。"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import sync_playwright

JX_URL = ("https://jx.huawei.com/community/comgroup/postsDetails?"
          "postId=2d043b3e2bb94b368c9a83bb5c3aea3b&noTop=true&type=freePost"
          "&previou=comments&fromHotSquare=true&tagName=GTC+2026"
          "&tagId=14aeccd67c4b461981fac8582a384e44")
GDE_URL = ("https://gdemate.gts.huawei.com/matedesk/app?"
           "menuName=%E6%B5%8B%E8%AF%95%E7%AD%96%E7%95%A5&platform=gdemate&roleId=60483"
           "&pbiCode=265129685&menuId=183&tabId=eToBuiness")


def _click_text(frame, text: str, exact: bool = True) -> bool:
    return bool(frame.evaluate("""(args) => {
      const [want, exact] = args;
      const els = [...document.querySelectorAll('button,a,span,div,li')].filter(e => {
        const t = (e.innerText || '').trim();
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && (exact ? t === want : t.includes(want));
      });
      const el = els[0];
      if (!el) return false;
      (el.closest('button') || el).click();
      return true;
    }""", [text, exact]))


def run_jx_attachments(output_dir: str, port: int = 9333) -> dict:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    saved = []
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        page = next((pg for ctx in browser.contexts for pg in ctx.pages), None)
        if page is None:
            page = browser.contexts[0].new_page()
        page.goto(JX_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
        for _ in range(90):
            try:
                if page.locator(".download-icon").count():
                    break
            except Exception:
                pass
            page.wait_for_timeout(1000)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(2)
        icons = page.locator(".download-icon")
        for i in range(icons.count()):
            try:
                with page.expect_download(timeout=30000) as event:
                    icons.nth(i).click(force=True)
                dl = event.value
                name = dl.suggested_filename or f"attachment-{i}.pdf"
                dl.save_as(str(out / name))
                saved.append(name)
            except Exception:
                continue
    return {"saved": saved}


def run_gde_export(output_dir: str, port: int = 9333) -> dict:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "GTSLLM_26.5.0_总体测试策略.doc"
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        page = next((pg for ctx in browser.contexts for pg in ctx.pages), None)
        if page is None:
            page = browser.contexts[0].new_page()
        page.goto(GDE_URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(10000)
        page.locator(".el-select").first.click()
        page.wait_for_timeout(1500)
        opts = page.locator(".el-select-dropdown__item:visible")
        if opts.count():
            opts.last.click()
        page.wait_for_timeout(3000)
        page.mouse.click(535, 109)  # 顶部“测试策略”页签
        page.wait_for_timeout(5000)
        mate = next((f for f in page.frames
                     if "matetest" in f.url and "test-strategy" in f.url), None)
        if mate is None:
            raise RuntimeError("no test-strategy frame")
        mate.locator(".el-card").filter(has_text="GTSLLM 27.2.0 总体测试策略").first.click()
        page.wait_for_timeout(5000)
        page.mouse.click(1146, 648)  # 同步确认：取消
        page.wait_for_timeout(2000)
        mate = next((f for f in page.frames
                     if "matetest" in f.url and "test-strategy" in f.url), None)
        if mate is None:
            raise RuntimeError("matetest frame lost")
        clicked = mate.evaluate("""() => {
          const icon=document.querySelector('i.el-icon-search');
          if (icon) { (icon.closest('button')||icon).click(); return true; }
          return false;
        }""")
        if not clicked:
            raise RuntimeError("no online-viewer icon")
        editor = None
        for _ in range(60):
            editor = next((f for f in page.frames
                           if "commoneditor/IdpLiteView/editor.html" in f.url), None)
            if editor and editor.locator("#tree_export").count():
                break
            page.wait_for_timeout(2000)
        if editor is None:
            raise RuntimeError("no idp editor")
        editor.evaluate("document.querySelector('#tree_export').click()")
        page.wait_for_timeout(3000)
        export = None
        for _ in range(30):
            export = next((f for f in page.frames
                           if "TerminalProtocolLiteExport.html" in f.url), None)
            if export:
                break
            page.wait_for_timeout(1000)
        if export is None:
            raise RuntimeError("no export frame")
        export.evaluate("""() => {
          const els=[...document.querySelectorAll('span,button,div')]
            .filter(e => (e.innerText||'').trim() === '导出Word');
          const el=els[els.length-1];
          if (el) (el.closest('button') || el).click();
        }""")
        for _ in range(200):
            ready = export.evaluate("""() => {
              const els=[...document.querySelectorAll('button,span,a')]
                .filter(e => (e.innerText||'').trim() === '下载');
              const el=els[els.length-1];
              if (!el) return null;
              const btn=el.closest('button') || el;
              const r=btn.getBoundingClientRect();
              return {w:Math.round(r.width), h:Math.round(r.height), disabled:!!btn.disabled};
            }""")
            if ready and ready.get("w", 0) > 0 and not ready.get("disabled"):
                with page.expect_download(timeout=120000) as event:
                    export.locator("button.exportDialogBtn").last.click(force=True, timeout=10000)
                event.value.save_as(str(target))
                return {"saved": str(target)}
            time.sleep(2)
        raise RuntimeError("download button not ready")
