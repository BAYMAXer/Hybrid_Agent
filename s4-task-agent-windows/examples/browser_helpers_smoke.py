"""Verify S4 browser helpers in Chrome using isolated local fixture tabs."""

import argparse
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from examples.browser_api_smoke import (
    _CHECK_ERRORS, _chrome, _chrome_path, _fixture, _pages, _read_page, _wait_for,
)
from s4_task_agent.evolution_eval import _download_session, _scenario
from shadow_interface.helpers import (
    browser, browser_actions, browser_cdp, browser_downloads, browser_frames,
    browser_page, browser_tabs, docs, pdf,
)


_FORM = """<main id="form">
  <button class="duplicate">Duplicate one</button>
  <button class="duplicate">Duplicate two</button>
  <button id="disabled" disabled>Disabled</button>
  <div style="position:relative;display:inline-block">
    <button id="covered">Covered</button>
    <div id="cover" style="position:absolute;inset:0;z-index:2"></div>
  </div>
  <button id="allowed">Allowed action</button>
  <label for="entry">Editable value</label>
  <input id="entry" value="original">
  <label for="choice">Colour</label>
  <select id="choice">
    <option value="blue">Blue</option>
    <option value="green">Forest green</option>
  </select>
  <button id="start-delay">Start delayed display</button>
  <button id="delayed" hidden>Delayed action</button>
</main>
<script>
  const get = id => document.getElementById(id);
  const state = {blockedClicks: 0, allowedClicks: 0, inputEvents: 0, choiceChanges: 0};
  for (const control of document.querySelectorAll('.duplicate,#disabled,#covered,#cover')) {
    control.addEventListener('click', () => state.blockedClicks++);
  }
  get('allowed').addEventListener('click', () => state.allowedClicks++);
  get('entry').addEventListener('input', () => state.inputEvents++);
  get('choice').addEventListener('change', () => state.choiceChanges++);
  get('start-delay').addEventListener('click', () => {
    setTimeout(() => { get('delayed').hidden = false; }, 1000);
  });
  window.s4FixtureState = () => ({
    ...state, entry: get('entry').value, choice: get('choice').value,
    delayed: !get('delayed').hidden,
  });
</script>"""


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _success(result, operation):
    _require("error" not in result, f"{operation} failed. {result!r}")
    return result


def _test_catalog():
    def cli(*arguments):
        return subprocess.check_output(
            [sys.executable, "-X", "utf8", "-m", "shadow_interface", *arguments],
            encoding="utf-8",
            timeout=30,
        )

    catalog = cli("capabilities", "--available-only")
    modules = (
        "browser_actions", "browser_cdp", "browser_downloads",
        "browser_frames", "browser_page", "browser_tabs",
    )
    for name in modules:
        _require(name in catalog.splitlines(), f"Capability catalog omitted {name}.")
    _require("browser" not in catalog.splitlines(), "Catalog included duplicate legacy browser helpers.")
    legacy = cli("capabilities", "--module", "browser")
    _require("browser" in legacy.splitlines() and "page_text(" in legacy,
             "The explicit legacy module catalog omitted browser.page_text.")
    _require("browser.page_text(" in cli("doc", "browser.page_text"),
             "Legacy helper documentation is unavailable.")


def _state(port, tab):
    result = browser_cdp.cdp_eval("window.s4FixtureState()", port=port, tab=tab)
    return _success(result, "Read fixture state")["value"]


def _wait_for_focus(port, tab):
    def focused():
        result = browser_cdp.cdp_eval("document.hasFocus()", port=port, tab=tab)
        return True if result.get("value") is True else None

    _wait_for(focused, 5, "Chrome did not focus the requested fixture tab.")


def _activate(port, tab):
    result = _success(browser_tabs.activate_tab(tab, port=port), "Activate tab")
    _require(result.get("id") == tab, "Activate returned a different tab ID.")
    _wait_for_focus(port, tab)


def _test_elements(port, first, first_url, second_url):
    target = {"port": port, "tab": first}
    snapshot = _success(browser_page.page_snapshot("#form", **target), "Capture page snapshot")["value"]
    _require(snapshot["url"] == first_url and snapshot["title"] == "S4 form fixture",
             f"Snapshot identified the wrong document. {snapshot!r}")
    entry = next((element for element in snapshot["elements"] if element["name"] == "Editable value"), {})
    entry_selector = entry.get("selector")
    _require(isinstance(entry_selector, str) and entry_selector, "Snapshot lacked the editable control.")
    limited = _success(browser_page.page_snapshot("#form", limit=1, **target), "Capture bounded snapshot")
    _require(len(limited["value"]["elements"]) == 1, "Snapshot ignored the requested element limit.")

    for selector in (".duplicate", "#disabled", "#covered"):
        result = browser_actions.click_element(selector, timeout=1, **target)
        _require("error" in result, f"Click on {selector!r} should have failed. {result!r}")
    _require(_state(port, first)["blockedClicks"] == 0, "A rejected click dispatched an input event.")

    result = browser_actions.click_element("#allowed", expected_url=second_url, timeout=1, **target)
    _require("error" in result, f"Expected URL guard accepted the wrong document. {result!r}")
    _require(_state(port, first)["allowedClicks"] == 0, "The expected URL guard allowed a click.")
    _success(browser_actions.click_element("#allowed", expected_url=first_url, **target), "Click button")

    text = "S4 测试 — café ✓"
    _success(browser_actions.fill_element(entry_selector, text, expected_url=first_url, **target), "Fill field")
    _success(browser_actions.select_option("#choice", "Forest green", by="label", **target), "Select by label")
    state = _state(port, first)
    _require(state["entry"] == text and state["inputEvents"] > 0, "Fill did not replace the text and notify the page.")
    _require(state["choice"] == "green" and state["choiceChanges"] == 1,
             "The option value and change event did not match the requested label.")
    _require(state["allowedClicks"] == 1, "Click did not reach the target exactly once.")

    _require(state["delayed"] is False, "The delayed control started out visible.")
    _success(browser_actions.click_element("#start-delay", **target), "Schedule delayed element")
    ready = _success(browser_actions.wait_for_element("#delayed", timeout=5, **target), "Wait for delayed element")
    _require(ready.get("ready") is True and _state(port, first)["delayed"] is True,
             f"The visibility wait and fixture state disagreed. {ready!r}")


def _test(executable):
    titles = {"/first": "S4 form fixture", "/second": "S4 second form fixture"}
    with _fixture(titles, {route: _FORM for route in titles}) as base_url:
        first_url, second_url = base_url + "/first", base_url + "/second"
        with _chrome(executable, first_url) as port:
            first = _wait_for(lambda: _read_page(port, first_url, titles["/first"]), 10, "Initial tab did not load.")["id"]
            _success(browser_tabs.open_new_tab(second_url, port=port), "Open second tab")
            second = _wait_for(lambda: _read_page(port, second_url, titles["/second"]), 10, "Second tab did not load.")["id"]
            tabs = _success(browser_tabs.list_tabs(port=port), "List tabs")["tabs"]
            urls = {tab["id"]: tab["url"] for tab in tabs}
            _require(urls.get(first) == first_url and urls.get(second) == second_url, "Tab IDs did not match fixture URLs.")
            _activate(port, first)
            _activate(port, second)

            unmodified = _state(port, second)
            _test_elements(port, first, first_url, second_url)
            _require(_state(port, second) == unmodified, "An explicit first-tab action changed the other tab.")

            target = {"port": port, "tab": first}
            title = _success(browser_page.page_text("#allowed", **target), "Read element text")
            _require(title["value"] == "Allowed action" and browser.page_text("#allowed", **target) == title,
                     "The grouped and legacy page helpers did not read the same element.")
            tree = _success(browser_cdp.cdp_call("Page.getFrameTree", **target), "Read CDP frame tree")
            _require(tree["value"]["frameTree"]["frame"]["url"] == first_url, "Raw CDP selected the wrong tab.")
            ready = _success(browser_cdp.wait_for("document.readyState === 'complete'", timeout=3, **target),
                             "Wait for a JavaScript condition")
            _require(ready["ready"], "The raw JavaScript wait missed a loaded document.")

            _activate(port, second)
            with TemporaryDirectory(prefix="s4-browser-helpers-") as folder:
                path = Path(folder) / "browser.png"
                picture = _success(browser_page.page_screenshot(str(path), port=port, tab=first), "Capture screenshot")
                _wait_for_focus(port, first)
                _require(Path(picture["value"]).resolve() == path.resolve(), "Screenshot returned a different output path.")
                with path.open("rb") as stream:
                    header = stream.read(24)
                _require(header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR" and len(header) == 24,
                         "Screenshot did not contain a PNG header.")
                _require(all(struct.unpack(">II", header[16:24])), "Screenshot had invalid dimensions.")

            remaining = {page["id"] for page in _pages(port)} - {second}
            closed = _success(browser_tabs.close_tab(second, port=port), "Close second tab")
            _require(closed.get("id") == second, "Close returned a different tab ID.")

            def closed_only_second():
                ids = {page["id"] for page in _pages(port)}
                return True if ids == remaining else None

            _wait_for(closed_only_second, 10, "Close did not remove only the requested fixture tab.")


def _test_frames(executable):
    routes = {
        "/root": '<iframe src="/same"></iframe><iframe id="cross"></iframe>'
                 '<script>cross.src = "http://localhost:" + location.port + "/cross";</script>',
        "/same": '<button id="same">Same origin</button>',
        "/cross": '<iframe id="nested"></iframe>'
                  '<script>nested.src = "http://127.0.0.1:" + location.port + "/nested";</script>',
        "/nested": '<button id="nested" onclick="this.textContent = \'Clicked\'">Nested</button>',
    }
    with _fixture({path: path for path in routes}, routes) as base_url, _chrome(executable, base_url + "/root") as port:
        tab = _wait_for(lambda: _read_page(port, base_url + "/root", "/root"), 10, "Frame test did not load.")["id"]

        def find_frames():
            result = browser_frames.inspect_frames(port=port, tab=tab)
            records = {frame["url"].rsplit("/", 1)[-1]: frame for frame in result.get("value", [])}
            if records.keys() >= {"root", "same", "cross", "nested"} and records["nested"]["elements"]:
                return records

        frames = _wait_for(find_frames, 10, "Frame inspection did not find the nested cross-site frame.")
        _require(frames["same"]["parent_id"] == tab == frames["cross"]["parent_id"], "Incorrect frame hierarchy.")
        _require(frames["nested"]["parent_id"] == frames["cross"]["id"], "Nested frame lost its cross-site parent.")
        target = frames["nested"]["id"]
        other = _success(browser_tabs.open_new_tab(base_url + "/same", port=port), "Open unrelated tab")
        _require("error" in browser_frames.frame_eval(target, "location.href", port, other["id"]),
                 "A frame ID from another tab was accepted.")
        _success(browser_frames.frame_eval(target, "document.querySelector('button').click()", port, tab), "Click in frame")
        result = _success(browser_frames.frame_eval(target, "document.querySelector('button').innerText", port, tab),
                          "Read nested frame")
        _require(result["value"] == "Clicked", "The nested frame did not receive the click.")


def _test_downloads(executable):
    for extension, read, expected in (("pdf", pdf.text, "Quarterly"),
                                     ("docx", docs.text_of, "Quarterly office report")):
        with (
            TemporaryDirectory(prefix="s4-browser-download-") as folder,
            _scenario(extension) as (url, _),
            _chrome(executable, url) as port,
            _download_session(port, Path(folder)),
        ):
            filename = f"report.{extension}"
            before = _success(browser_downloads.list_downloads(folder), "Snapshot download folder")
            tab = _wait_for(lambda: _read_page(port, url, "S4 browser benchmark"), 10,
                            "Download fixture did not load.")["id"]
            ready = _success(browser_actions.wait_for_element("#download", port=port, tab=tab, timeout=5),
                             "Wait for download button")
            _require(ready["ready"], "Download button did not become visible.")
            _success(browser_actions.click_element("#download", port=port, tab=tab), "Trigger download")
            receipt = _success(browser_downloads.wait_for_download(folder, filename, before=before, timeout=8),
                               "Wait for completed download")
            _require(receipt.get("ready") and receipt["value"]["size_bytes"] > 0, f"Download missing: {receipt!r}")
            _require(expected in read(receipt["value"]["path"]), f"{filename} did not contain the expected text.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, help="Path to chrome.exe outside the default installation folders.")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("This smoke test requires Windows and Chrome.")
    try:
        executable = _chrome_path(args.chrome)
        _test_catalog()
        _test(executable)
        _test_frames(executable)
        _test_downloads(executable)
    except _CHECK_ERRORS as exc:
        print(f"FAIL browser helpers. {exc}", file=sys.stderr)
        return 1
    print("PASS browser helpers. Verified catalog, legacy imports, snapshots, actions, tabs, frames, and downloads.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
