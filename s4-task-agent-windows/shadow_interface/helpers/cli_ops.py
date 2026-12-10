"""Agent S4 seed CLI operations, adapted to report an unavailable GNOME backend."""

import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile


def _run_gsettings(*args):
    try:
        return subprocess.run(
            ["gsettings", *args], capture_output=True, text=True, timeout=10,
        )
    except FileNotFoundError as exc:
        if sys.platform == "win32":
            raise RuntimeError("GNOME gsettings is unavailable on this Windows installation.") from exc
        raise


def gsettings_get(schema, key):
    """Read a setting via GNOME gsettings (requires a GNOME environment).

    Returns the trimmed stdout, typically a quoted string or 'true'/'false'.
    """
    return _run_gsettings("get", schema, key).stdout.strip()


def gsettings_set(schema, key, value):
    """Write a setting via GNOME gsettings (requires a GNOME environment).

    Returns {'returncode', 'stderr'} with a nonzero code if the write failed.
    """
    result = _run_gsettings("set", schema, key, str(value))
    return {"returncode": result.returncode, "stderr": result.stderr}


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
