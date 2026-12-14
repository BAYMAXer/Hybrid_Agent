"""Extract ZIP archives and inspect Office Open XML files."""

import xml.etree.ElementTree as ET
import zipfile


def extract_zip(path, destination):
    """Extract up to 1000 regular files (100 MiB total) to a new folder. Never overwrite."""
    import os
    from pathlib import Path, PureWindowsPath
    import shutil
    import stat
    import tempfile
    from ._playwright_session import task_path

    output = task_path(destination)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(task_path(path)) as archive, tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        entries = archive.infolist()
        if len(entries) > 1000 or sum(item.file_size for item in entries) > 100 * 1024**2:
            raise ValueError("Archive exceeds the maximum size or file count.")
        staged = Path(tmp) / "files"
        staged.mkdir()
        paths = []
        for entry in entries:
            relative = PureWindowsPath(entry.filename)
            if (not relative.parts or relative.anchor or relative.is_reserved() or
                    stat.S_ISLNK(entry.external_attr >> 16) or
                    any(p == ".." or ":" in p or p.endswith((" ", ".")) or
                        PureWindowsPath(p).is_reserved() for p in relative.parts)):
                raise ValueError("Invalid ZIP member path.")
            dest = staged.joinpath(*relative.parts)
            if not dest.resolve().is_relative_to(staged.resolve()):
                raise ValueError("Archive path escapes destination.")
            if entry.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, dest.open("xb") as target:
                shutil.copyfileobj(source, target)
            paths.append(str(output.joinpath(*relative.parts)))
        os.rename(staged, output)
        return paths


def get_ooxml_structure(filepath):
    """Map every .xml part in an OOXML zip (.docx/.pptx/.xlsx) to its root tag
    and child count. Returns {part_path: {"tag": ..., "children": N} | {"error": ...}}."""
    parts = {}
    with zipfile.ZipFile(filepath) as z:
        for name in z.namelist():
            if name.endswith(".xml"):
                try:
                    root = ET.parse(z.open(name)).getroot()
                    parts[name] = {"tag": root.tag, "children": len(root)}
                except ET.ParseError:
                    parts[name] = {"error": "parse failed"}
    return parts


def get_ooxml_text(filepath):
    """Extract every non-empty text node from every .xml part of an OOXML zip.
    Returns a list of stripped strings, in document order."""
    texts = []
    with zipfile.ZipFile(filepath) as z:
        for name in z.namelist():
            if name.endswith(".xml"):
                try:
                    for elem in ET.parse(z.open(name)).iter():
                        if elem.text and elem.text.strip():
                            texts.append(elem.text.strip())
                except ET.ParseError:
                    pass
    return texts
