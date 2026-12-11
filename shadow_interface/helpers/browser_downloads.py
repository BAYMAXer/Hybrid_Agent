"""Observe completed Chrome downloads in a task's assigned folder."""

import os
from pathlib import Path, PureWindowsPath
import stat
import time

from .browser_cdp import _duration


_PARTIAL_SUFFIXES = (".crdownload", ".part", ".tmp", ".download")


def _directory(value):
    folder = Path(value).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Use the existing download directory assigned to the task")
    return folder


def _scan(folder):
    files, pending = {}, []
    for entry in sorted(folder.iterdir(), key=lambda path: os.path.normcase(path.name)):
        try:
            info = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue  # Chrome can rename a temporary file during the scan.
        if not stat.S_ISREG(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            continue
        if entry.name.lower().endswith(_PARTIAL_SUFFIXES):
            pending.append(entry.name)
        else:
            files[entry.name] = {"name": entry.name, "path": str(entry), "size_bytes": info.st_size,
                                 "mtime_ns": info.st_mtime_ns, "file_id": info.st_ino}
    return files, pending


def list_downloads(directory):
    """Snapshot files and pending download names in the task's Chrome download folder.

    `value` maps complete filenames to their paths, sizes and timestamps.
    Capture the snapshot before clicking a download and pass it as `before`
    to wait_for_download. Subfolders and links are ignored.
    """
    try:
        folder = _directory(directory)
        files, pending = _scan(folder)
        return {"directory": str(folder), "value": files, "pending": pending}
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        return {"error": str(exc)}


def _filename(value):
    if (not isinstance(value, str) or not value or value.endswith((" ", "."))
            or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in value)
            or PureWindowsPath(value).is_reserved() or value.lower().endswith(_PARTIAL_SUFFIXES)):
        raise ValueError("filename must be one complete filename in the assigned directory")
    return os.path.normcase(value)


def wait_for_download(directory, filename=None, before=None, timeout=30, interval=0.25):
    """Wait for one new or changed Chrome download and return a file receipt.

    Call list_downloads before starting the download and pass its result as
    `before`. Without a snapshot, only changes after this call are considered.
    `filename` is an optional exact basename. With multiple matches, choose
    an explicit filename. The file must be unchanged across two polls.
    Returns ready, value, and attempts, with pending names on timeout. Use the
    receipt's path with existing file tools. Timeout is capped at 55 seconds.
    """
    attempts = 0
    try:
        folder = _directory(directory)
        requested = _filename(filename) if filename is not None else None
        delay = _duration(interval, "interval")
        deadline = time.monotonic() + min(_duration(timeout, "timeout"), 55)
        if before is None:
            old, _ = _scan(folder)
        elif (isinstance(before, dict) and before.get("directory") == str(folder)
              and isinstance(before.get("value"), dict)):
            old = before["value"]
        else:
            raise ValueError("before must be a list_downloads snapshot of the same directory")
        old = {os.path.normcase(name): item for name, item in old.items()}
        previous = None
        while True:
            files, pending = _scan(folder)
            attempts += 1
            partial_targets = {os.path.normcase(Path(name).stem) for name in pending}
            matches = [item for name, item in files.items()
                       if (requested is None or requested == os.path.normcase(name))
                       and os.path.normcase(name) not in partial_targets
                       and item != old.get(os.path.normcase(name))]
            if len(matches) > 1:
                return {"ready": False, "value": None, "attempts": attempts,
                        "error": "Multiple downloads changed. Pass an exact filename.",
                        "matches": [item["name"] for item in matches]}
            current = matches[0] if matches else None
            if current is not None and current == previous:
                return {"ready": True, "value": current, "attempts": attempts}
            previous = current
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"ready": False, "value": None, "attempts": attempts, "pending": pending}
            time.sleep(min(delay, remaining))
    except (OSError, TypeError, ValueError, RuntimeError, OverflowError) as exc:
        return {"ready": False, "value": None, "attempts": attempts, "error": str(exc)}
