"""Infer deterministic file contract from a natural-language task.

MCP callers often only send the instruction.  When it already names the target
directory and final filename, the server can still verify the artifact instead
of ending with ``completion_inconclusive``.
"""

import ntpath
import os
import re
from typing import Iterable, List, Optional, Tuple

_WINDOWS_PATH = re.compile(r"[A-Za-z]:\\[^\s，。；;、\"'“”]+")
_FINAL_NAME = re.compile(
    r"(?:重命名为|命名为|保存为|另存为)\s*[“\"「']?"
    r"([^”\"」'\n，。；;]+?\.[A-Za-z0-9]{1,8})")


def _clean_path(value: str) -> str:
    value = value.strip().strip("\"'“”")
    value = re.sub(r"(目录|文件夹)$", "", value)
    return value.rstrip("\\/")


def infer_artifact_contract(instruction: str, output_dir: str = "",
                            expected_files: Optional[Iterable[str]] = None
                            ) -> Tuple[str, List[str]]:
    """Return (output_dir, expected_files), filling only missing values."""
    expected = [str(item) for item in (expected_files or []) if str(item).strip()]
    directory = (output_dir or "").strip()
    text = str(instruction or "")

    paths = [_clean_path(match) for match in _WINDOWS_PATH.findall(text)]
    paths = [path for path in paths if path]
    name_match = _FINAL_NAME.search(text)
    final_name = name_match.group(1).strip() if name_match else ""

    if not directory:
        # A path without a file extension is the requested destination folder.
        folders = [path for path in paths if not ntpath.splitext(path)[1]]
        if folders:
            directory = folders[-1]
    if not expected and final_name:
        if directory:
            expected = [ntpath.join(directory, final_name)]
        else:
            with_name = [path for path in paths
                         if ntpath.basename(path).lower() == final_name.lower()]
            if with_name:
                expected = [with_name[-1]]
    return directory, expected
