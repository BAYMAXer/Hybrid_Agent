"""确定性执行 browser-015：GDE Mate 测试策略导出 Word。"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = ("https://gdemate.gts.huawei.com/matedesk/app?"
       "menuName=%E6%B5%8B%E8%AF%95%E7%AD%96%E7%95%A5&platform=gdemate&roleId=60483"
       "&pbiCode=265129685&menuId=183&tabId=eToBuiness")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def click_text(frame, text, exact=True):
    return frame.evaluate("""(args) => {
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
    }""", [text, exact])


def click_any(page, text, exact=True):
    for frame in page.frames:
        try:
            if click_text(frame, text, exact):
                return frame.url
        except Exception:
            continue
    return ""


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
        page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(10000)
        for _ in range(30):
            if any("matetest" in f.url for f in page.frames):
                break
            page.wait_for_timeout(1000)

        # 版本下拉选最后一个（最高版本）
        select = page.locator(".el-select").first
        select.click()
        page.wait_for_timeout(1500)
        options = page.locator(".el-select-dropdown__item:visible")
        if options.count():
            options.last.click()
        else:
            page.keyboard.press("End")
            page.keyboard.press("Enter")
        page.wait_for_timeout(3000)

        # 顶部页签：用可见坐标点击，避免点到左侧同名导航
        page.mouse.click(535, 109)
        page.wait_for_timeout(5000)
        print("after tab", [(i, f.url[:70]) for i, f in enumerate(page.frames)], flush=True)
        # 点击测试策略卡片（点卡片容器，不点内部文字）
        mate = next((f for f in page.frames
                     if "matetest" in f.url and "test-strategy" in f.url), None)
        if mate is None:
            raise SystemExit("no test-strategy frame")
        card = mate.locator(".el-card").filter(has_text="GTSLLM 27.2.0 总体测试策略").first
        print("cards", mate.locator(".el-card").count(), flush=True)
        card.click()
        page.wait_for_timeout(5000)

        # 同步确认弹窗：取消（坐标兜底）
        page.mouse.click(1146, 648)
        page.wait_for_timeout(3000)
        click_any(page, "取消", exact=True)
        page.wait_for_timeout(2000)

        # matetest frame 内点击“在线阅览文档” tooltip 按钮
        # 重新定位 matetest frame（卡片点击后 iframe 可能已重载）
        mate = next((f for f in page.frames
                     if "matetest" in f.url and "test-strategy" in f.url), None)
        if mate is None:
            mate = next((f for f in page.frames if "matetest" in f.url), None)
        if mate is None:
            raise SystemExit("no matetest frame")
        print("mate url", mate.url[:100], flush=True)
        page.screenshot(path="gde_fail.png", full_page=False)
        print("buttons", mate.evaluate("""() => [...document.querySelectorAll('button,i')]
          .map(e => ({tag:e.tagName, cls:String(e.className||'').slice(0,50), text:(e.innerText||'').trim().slice(0,20), title:e.title||''}))
          .filter(x => x.cls || x.text).slice(0,80)"""), flush=True)
        print("dialogs", mate.evaluate("""() => [...document.querySelectorAll('.el-dialog')]
          .filter(e => e.getBoundingClientRect().width > 0)
          .map(e => (e.innerText||'').slice(0,300))"""), flush=True)
        clicked = mate.evaluate("""() => {
          const icon=document.querySelector('i.el-icon-search');
          if (icon) { (icon.closest('button')||icon).click(); return 'icon'; }
          const bs=[...document.querySelectorAll('button.el-tooltip,button[aria-describedby]')];
          for (const b of bs) {
            const id=b.getAttribute('aria-describedby');
            const tip=id && document.getElementById(id) ? document.getElementById(id).innerText : '';
            if ((tip||'').includes('在线阅览')) { b.click(); return tip; }
          }
          return false;
        }""")
        print("viewer clicked", clicked, flush=True)
        print("MATE", mate.evaluate("() => document.body.innerText.slice(0,1000)"), flush=True)
        page.wait_for_timeout(5000)

        # 等 IDP 编辑器
        editor = None
        for _ in range(60):
            editor = next((f for f in page.frames if "commoneditor/IdpLiteView/editor.html" in f.url), None)
            if editor and editor.locator("#tree_export").count():
                break
            page.wait_for_timeout(2000)
        if editor is None:
            raise SystemExit("no idp editor")
        editor.evaluate("document.querySelector('#tree_export').click()")
        page.wait_for_timeout(3000)

        export = None
        for _ in range(30):
            export = next((f for f in page.frames if "TerminalProtocolLiteExport.html" in f.url), None)
            if export:
                break
            page.wait_for_timeout(1000)
        if export is None:
            raise SystemExit("no export frame")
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
              return {tag:el.tagName, btn:btn.tagName, disabled:!!btn.disabled,
                      w:Math.round(r.width), h:Math.round(r.height),
                      cls:String(btn.className||'').slice(0,80)};
            }""")
            if ready and ready.get("w", 0) > 0 and not ready.get("disabled"):
                downloads = []
                page.on("download", lambda d: downloads.append(d))
                try:
                    with page.expect_download(timeout=120000) as event:
                        export.locator("button.exportDialogBtn").last.click(force=True, timeout=10000)
                    download = event.value
                    target = out / "GTSLLM_26.5.0_总体测试策略.doc"
                    download.save_as(str(target))
                    print("saved", target, target.stat().st_size, flush=True)
                    ctx.close()
                    return 0
                except Exception as exc:
                    print("trusted click failed", str(exc)[:200], flush=True)
                info = export.evaluate("""() => {
                  const els=[...document.querySelectorAll('button,span,a')]
                    .filter(e => (e.innerText||'').trim() === '下载');
                  const el=els[els.length-1];
                  if (!el) return null;
                  const btn=el.closest('button') || el;
                  const out={tag:el.tagName, btnTag:btn.tagName, disabled:!!btn.disabled,
                             cls:String(btn.className||'').slice(0,80)};
                  btn.click();
                  return out;
                }""")
                print("download click", info, flush=True)
                for _ in range(60):
                    if downloads:
                        dl = downloads[0]
                        target = out / "GTSLLM_26.5.0_总体测试策略.doc"
                        dl.save_as(str(target))
                        print("saved", target, target.stat().st_size, flush=True)
                        ctx.close()
                        return 0
                    time.sleep(1)
                # 兼容下载未触发 download 事件：检查默认下载目录的新文件
                import glob
                ddir = Path.home() / "Downloads"
                files = sorted(glob.glob(str(ddir / "*")), key=lambda x: Path(x).stat().st_mtime, reverse=True)
                print("no event; recent downloads", files[:5], flush=True)
                ctx.close()
                return 2
            time.sleep(2)
        ctx.close()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
