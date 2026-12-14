"""Exercise loss of a dedicated test browser before and after mutations. No user profile."""
from argparse import Namespace
import asyncio
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from s4_task_agent.browser_service import ChromeHost, TaskSession
from s4_task_agent.runtime_state import read_state
from playwright.async_api import async_playwright


async def main(root):
    args = Namespace(browser_channel="chrome", profile_dir=root / "chrome", touch=False, login_host=[])
    host = ChromeHost(args)
    async with async_playwright() as driver:
        async def run(name):
            folder = root / name
            folder.mkdir()
            session = TaskSession(host, args, folder)
            await session.start()
            return session
        task = await run("first")
        try:
            assert host.context is None
            lease = await task.command("before")
            client = await driver.chromium.connect(lease["endpoint"])
            assert lease["window"] == (await task.command("connect"))["window"]
            extra = await client.contexts[0].new_page()
            debugger = await client.contexts[0].new_cdp_session(extra)
            tab = await debugger.send("Browser.getWindowForTarget")
            assert tab["windowId"] == lease["window"], "New tab opened in management window"
            await debugger.detach()
            await task.end()
            await asyncio.sleep(.2)
            assert not host.pages() and host.connected()
            print("client disconnected on release:", not client.is_connected())
            task = await run("clean")
            clean = await task.command("before")
            assert clean["window"] != lease["window"] and clean["pid"] == lease["pid"]
            assert not client.is_connected(), "A previous task still has an active connection"
            await host.context.browser.close()
            retry = await task.command("before")
            assert retry["retry"] and retry["generation"] > clean["generation"]
            await host.context.browser.close()
            try:
                await task.command("before")
            except RuntimeError:
                assert task.failure == "browser_failed"
            else:
                raise AssertionError("Second browser loss must terminate automatic recovery")
            await task.end()
            task = await run("submission")
            await task.command("before", business=True)
            await host.context.browser.close()
            try:
                await task.command("after")
            except RuntimeError:
                assert read_state(task.folder / "browser-state.json")["failure"] == "needs_review"
            else:
                raise AssertionError("A mutation with unknown outcome must not be replayed")
            assert host.connected() and not host.pages()
            print("PASS one recovery, no duplicate business action")
        finally:
            await task.end()
            await host.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="s4-recovery-") as temp:
        asyncio.run(main(Path(temp)))
