"""Sign in manually using the dedicated task browser profile."""

import argparse
import asyncio
import json
import os
import sys
from urllib.parse import urlsplit

from playwright.async_api import Error

from .browser_runtime import browser_context, DEFAULT_LOGIN_HOSTS, matched_login_host


async def verified_return(page, expected):
    """Verify the application origin and an optional site-specific authenticated account marker."""
    url = urlsplit(page.url)
    if (url.scheme, url.netloc.lower()) not in expected:
        return False
    if not await page.evaluate("document.readyState !== 'loading'"):
        return False
    checks = json.loads(os.environ.get("AGENT_S4_LOGIN_CHECKS", "{}"))
    rule = checks.get(f"{url.scheme}://{url.netloc.lower()}")
    if rule is None:
        return True
    if not isinstance(rule, dict) or not rule.get("selector"):
        raise ValueError("Set a selector for the application's login check.")
    control = page.locator(rule["selector"])
    if not await control.is_visible():
        return False
    return ("text" not in rule or
            (await control.inner_text(timeout=500)).strip() == str(rule["text"]))


async def sign_in(url, channel="chrome"):
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username is not None:
        raise ValueError("Provide the HTTPS application URL without embedded credentials.")
    if matched_login_host(url, DEFAULT_LOGIN_HOSTS):
        raise ValueError("Provide the application URL you expect to reach after signing in.")
    async with browser_context(headed=True, persistent=True, channel=channel) as context:
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        while True:
            await asyncio.to_thread(input, "Sign in in the opened browser. Once the application is visible, press Enter here: ")
            if context.is_closed():
                raise RuntimeError("The login browser was closed before the application could be verified.")
            if any(urlsplit(item.url).netloc.lower() == target.netloc.lower()
                   and urlsplit(item.url).scheme == target.scheme for item in context.pages):
                break
            print("The application is not open on the expected HTTPS origin. Finish signing in and try again.")
    print("Saved the dedicated profile. Start the S4 service using the same browser channel.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    login = parser.add_subparsers(dest="command", required=True).add_parser("login")
    login.add_argument("--url", required=True, help="HTTPS application URL to open for manual sign-in")
    login.add_argument("--browser-channel", choices=("chromium", "chrome", "msedge"), default="chrome",
                       help="Use the same Chromium channel for sign-in and background tasks")
    args = parser.parse_args()
    try:
        asyncio.run(sign_in(args.url, args.browser_channel))
    except KeyboardInterrupt:
        return 130
    except (Error, EOFError, OSError, RuntimeError, ValueError) as exc:
        print(f"Browser sign-in setup failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
