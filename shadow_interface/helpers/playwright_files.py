"""Download, upload and export files from the assigned browser."""

import os
from pathlib import Path
import tempfile

from ._playwright_session import task_path
from ._playwright_targets import get_locator, get_page


async def download(selector, path=None, *, page=None, frame=None, overwrite=False, timeout=30_000):
    """Click a locator, wait for the download, and return its saved absolute path and size."""
    target = await get_page(page)
    locator = await get_locator(page, selector, frame)
    async with target.expect_download(timeout=timeout) as waiting:
        await locator.click(timeout=timeout)
    item = await waiting.value
    name = Path(item.suggested_filename).name
    if not name or name in {".", ".."}:
        raise ValueError("Supply a destination for the download.")
    destination = task_path(path or Path("downloads") / name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, staged_name = tempfile.mkstemp(prefix=".download-", dir=destination.parent)
    os.close(fd)
    staged = Path(staged_name)
    try:
        await item.save_as(staged)
        (staged.replace if overwrite else staged.rename)(destination)
    finally:
        staged.unlink(missing_ok=True)
    return {"path": str(destination), "filename": name, "url": item.url,
            "size": destination.stat().st_size}


def _paths(paths):
    return [task_path(path) for path in ([paths] if isinstance(paths, (str, Path)) else paths)]


async def upload(selector, paths, *, page=None, frame=None, timeout=15_000):
    """Set a file input to one or more local paths. An empty list clears the input."""
    resolved = _paths(paths)
    await (await get_locator(page, selector, frame)).set_input_files(resolved, timeout=timeout)
    return [str(path) for path in resolved]


async def choose_files(selector, paths, *, page=None, frame=None, timeout=15_000):
    """Click a picker control and set the browser file chooser to the provided paths."""
    target = await get_page(page)
    locator = await get_locator(page, selector, frame)
    resolved = _paths(paths)
    async with target.expect_file_chooser(timeout=timeout) as waiting:
        await locator.click(timeout=timeout)
    chooser = await waiting.value
    await chooser.set_files(resolved, timeout=timeout)
    return [str(path) for path in resolved]


async def export_pdf(path, *, page=None, **options):
    """Print the page to a PDF and return its absolute path. Options include format and margins."""
    destination = task_path(path)
    await (await get_page(page)).pdf(path=destination, **options)
    return str(destination)
