"""Fast checks without Prime, a model endpoint or browser processes."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from openpyxl import Workbook

from shadow_interface import catalog
from shadow_interface.helpers import browser, cli_ops, docs
from s4_task_agent.__main__ import ordinary_prompt
from s4_task_agent.browser_auth import verified_return


class Data(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_excel(self):
        book = Workbook()
        book.active.title = "PO"
        book.active.append(["Id", None, "Order", "Id"])
        book.active.append(["1", None, "000123", "2"])
        file = self.root / "workbook.xlsx"
        book.save(file)
        self.assertEqual(docs.excel_cell(file, "PO", "Order", 2), "000123")
        for key in ["Missing", "Id"]:
            with self.assertRaises(ValueError):
                docs.excel_cell(file, "PO", key, 2)

    def test_zip(self):
        zipfile = self.root / "a.zip"
        dest = self.root / "out"
        for key in ["../bad", r"..\bad", "/absolute", "C:/escape", "a:stream", "COM1.TXT", "name./bad"]:
            with ZipFile(zipfile, "w") as z:
                z.writestr("ok.txt", "OK")
                z.writestr(key, "wrong")
            with self.assertRaises(ValueError):
                cli_ops.extract_zip(zipfile, dest)
            self.assertFalse(dest.exists())
        with ZipFile(zipfile, "w") as z:
            z.writestr("a/a.txt", "OK")
        self.assertEqual(cli_ops.extract_zip(zipfile, dest), [str(dest / "a/a.txt")])
        with self.assertRaises(FileExistsError):
            cli_ops.extract_zip(zipfile, dest)

    def test_discover(self):
        groups = catalog.summary()
        for module in ("browser", "files", "atree", "gui", "docs", "pdf", "Playwright"):
            self.assertIn(module, groups)
        self.assertTrue(any("await browser.open_link" in call for call in catalog.methods("browser")))
        self.assertIn("browser.open_and_observe", ordinary_prompt(json.dumps(groups)))
        self.assertNotIn("browser.open_and_observe", ordinary_prompt('{"files": "read"}'))
        example = ordinary_prompt(json.dumps(groups), "Use gui, files and browser to read inputs.txt")
        self.assertIn("from shadow_interface.helpers import gui, files, browser", example)
        path_hint = ordinary_prompt(json.dumps(groups), r"Read D:\PO items\order.txt")
        self.assertIn("D:/PO items/order.txt", path_hint)
        self.assertEqual(ordinary_prompt(json.dumps(groups), "Visit the URL"), ordinary_prompt(json.dumps(groups)))

    def test_no_navigation(self):
        with patch.dict("os.environ", AGENT_S4_SITES='{"demo":"https://example.invalid/"}'), \
                patch.object(browser, "session", new_callable=AsyncMock) as session:
            for value in ["file:///doc", "unknown", "http://name@example.invalid/"]:
                with self.assertRaises(ValueError):
                    asyncio.run(browser.open_and_observe(value))
            session.assert_not_awaited()

    def test_sign_in_verification(self):
        from unittest.mock import Mock
        page = Mock(url="https://app.invalid/home", evaluate=AsyncMock(return_value=True))
        page.locator.return_value.is_visible = AsyncMock(return_value=True)
        page.locator.return_value.inner_text = AsyncMock(return_value="team A")
        expected = {("https", "app.invalid")}
        with patch.dict("os.environ", AGENT_S4_LOGIN_CHECKS=json.dumps(
                {"https://app.invalid": {"selector": "#account", "text": "team B"}})):
            self.assertFalse(asyncio.run(verified_return(page, expected)))
            page.locator.return_value.inner_text.return_value = "team B"
            self.assertTrue(asyncio.run(verified_return(page, expected)))
            page.url = "https://other.invalid/"
            self.assertFalse(asyncio.run(verified_return(page, expected)))


if __name__ == "__main__":
    unittest.main()
