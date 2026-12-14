"""Read Excel rows and inspect or edit OpenDocument and Office files."""

from contextlib import contextmanager
from copy import copy
from itertools import chain
import os
from pathlib import Path
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile


_ODF_SUFFIXES = {".odt", ".ods", ".odp", ".odg", ".ott", ".ots", ".otp", ".otg"}
_OOXML_SUFFIXES = {".docx", ".xlsx", ".pptx"}
_TEXT_SUFFIXES = (".xml", ".rels", ".txt", ".json", ".svg")
_ODF_MIMETYPE_PREFIX = b"application/vnd.oasis.opendocument."


def excel_cell(path, sheet, header, row, *, header_row=1):
    """Read a cell by exact sheet and unique column name, with 1-based row numbers.

    Preserve text and blank columns. Formulas return their saved result, if available.
    """
    from openpyxl import load_workbook
    from ._playwright_session import task_path

    if not 1 <= header_row < row <= 1048576 or not header:
        raise ValueError("Specify a nonempty header and a data row below the header.")
    book = load_workbook(task_path(path), read_only=True, data_only=True, keep_links=False)
    try:
        table = book[sheet]
        headers = next(table.iter_rows(min_row=header_row, max_row=header_row, values_only=True), ())
        matching = [i for i, name in enumerate(headers, 1) if name == header]
        if len(matching) != 1:
            raise ValueError("Column name is missing or ambiguous.")
        return table.cell(row=row, column=matching[0]).value
    finally:
        book.close()


def _new_temporary_file(path):
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=".docedit-")
    os.close(descriptor)
    return Path(name)


@contextmanager
def _atomic_output(path):
    staged = _new_temporary_file(path)
    try:
        yield staged
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


@contextmanager
def _edit_archive(path, backup=True):
    """Collect changes and publish one complete archive after closing the source."""
    path = Path(path)
    is_odf = path.suffix.lower() in _ODF_SUFFIXES
    staged = None
    try:
        with zipfile.ZipFile(path) as source:
            entries = source.infolist()
            if is_odf:
                entries.sort(key=lambda info: info.filename != "mimetype")
            changes = {}
            yield source, entries, changes
            if not changes:
                return
            staged = _new_temporary_file(path)
            with zipfile.ZipFile(staged, "w") as destination:
                destination.comment = source.comment
                for entry in entries:
                    output = copy(entry)
                    if is_odf and entry.filename == "mimetype":
                        output.compress_type = zipfile.ZIP_STORED
                        output.extra = b""
                    if entry.filename in changes:
                        destination.writestr(output, changes[entry.filename])
                        continue
                    with source.open(entry) as data, destination.open(output, "w") as target:
                        shutil.copyfileobj(data, target)
        if backup:
            with _atomic_output(path.with_name(path.name + ".bak")) as target:
                shutil.copyfile(path, target)
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def list_parts(path):
    """Return the internal ZIP part names and their uncompressed sizes in bytes."""
    with zipfile.ZipFile(path) as archive:
        return {entry.filename: entry.file_size for entry in archive.infolist()}


def read_part(path, part):
    """Read one internal part as UTF-8 text, replacing undecodable bytes."""
    with zipfile.ZipFile(path) as archive:
        return archive.read(part).decode("utf-8", errors="replace")


def write_part(path, part, text, backup=True):
    """Replace one existing part and return the resulting part names.

    Accepts text or bytes and creates a `<path>.bak` copy by default.
    """
    if isinstance(text, str):
        text = text.encode("utf-8")
    with _edit_archive(path, backup) as (archive, entries, changes):
        if archive.getinfo(part).is_dir():
            raise ValueError(f"{part!r} is a directory entry")
        changes[part] = text
        return [entry.filename for entry in entries]


def replace_in_part(path, part, old, new, count=0):
    """Replace text in one part and return the number of replacements made.

    With count=0, replace all occurrences. The original archive is backed up.
    """
    limit = int(count)
    with _edit_archive(path) as (archive, _, changes):
        entry = archive.getinfo(part)
        if entry.is_dir():
            raise ValueError(f"{part!r} is a directory entry")
        text = archive.read(entry).decode("utf-8", errors="replace")
        matches = text.count(old)
        replacements = min(matches, limit) if limit > 0 else matches
        if replacements:
            changes[part] = text.replace(old, new, replacements).encode("utf-8")
        return replacements


def replace_all(path, old, new, parts=None):
    """Replace text across parts and return the replacement count per part.

    Use a list of exact part names or a substring to select parts. Updates
    publish together, with a single backup of the original archive.
    """
    counts = {}
    with _edit_archive(path) as (archive, entries, changes):
        for entry in entries:
            name = entry.filename
            if entry.is_dir() or not (name.lower().endswith(_TEXT_SUFFIXES) or name == "mimetype"):
                continue
            if isinstance(parts, str):
                if parts not in name:
                    continue
            elif parts is not None and name not in parts:
                continue
            text = archive.read(entry).decode("utf-8", errors="replace")
            matches = text.count(old)
            if matches:
                counts[name] = matches
                changes[name] = text.replace(old, new).encode("utf-8")
    return counts


def extract_part(path, part, dest):
    """Copy one internal part as bytes to an explicit destination path."""
    target = Path(dest)
    if target.resolve() == Path(path).resolve():
        raise ValueError("The destination must differ from the source archive")
    with zipfile.ZipFile(path) as archive, archive.open(part) as data:
        with _atomic_output(target) as staged, staged.open("wb") as output:
            shutil.copyfileobj(data, output)
    return dest


def _numbered_parts(names, prefix):
    numbered = []
    for name in names:
        match = re.fullmatch(rf"{prefix}(\d+)\.xml", name)
        if match:
            numbered.append((int(match[1]), name))
    return [name for _, name in sorted(numbered)]


def _main_parts(names):
    for name in ("content.xml", "word/document.xml"):
        if name in names:
            return [name]
    for prefix in ("ppt/slides/slide", "xl/worksheets/sheet"):
        if parts := _numbered_parts(names, prefix):
            return parts
    if "xl/sharedStrings.xml" in names:
        return ["xl/sharedStrings.xml"]
    return [name for name in names if name.endswith(".xml")]


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _joined_runs(element):
    fragments = []
    separators = {"tab": "\t", "br": "\n", "cr": "\n"}
    for child in element.iter():
        kind = _tag(child)
        if kind == "t":
            fragments.append(child.text or "")
        elif kind in separators:
            fragments.append(separators[kind])
    return "".join(fragments)


def _worksheet_text(root, shared):
    for row in root.iter():
        if _tag(row) != "row":
            continue
        cells = []
        for cell in row:
            if _tag(cell) != "c":
                continue
            value = cell.findtext("{*}v", default="")
            kind = cell.get("t")
            if kind == "s":
                index = int(value) if value.isascii() and value.isdigit() else len(shared)
                value = shared[index] if index < len(shared) else ""
            elif kind == "inlineStr":
                value = _joined_runs(cell)
            elif not value and (formula := cell.findtext("{*}f")):
                value = "=" + formula
            cells.append(value)
        if any(cells):
            yield "\t".join(cells)


def _part_text(archive, part, shared):
    if part.lower().endswith((".txt", ".json")):
        yield archive.read(part).decode("utf-8", errors="replace")
        return
    with archive.open(part) as stream:
        root = ET.parse(stream).getroot()
    if part.startswith("xl/worksheets/"):
        yield from _worksheet_text(root, shared)
    elif part == "xl/sharedStrings.xml":
        yield from (_joined_runs(entry) for entry in root if _tag(entry) == "si")
    elif part == "word/document.xml" or part.startswith("ppt/slides/"):
        paragraphs = [_joined_runs(entry) for entry in root.iter() if _tag(entry) == "p"]
        yield from paragraphs if any(paragraphs) else root.itertext()
    elif part == "content.xml":
        yield from ("".join(entry.itertext()) for entry in root.iter() if _tag(entry) in {"p", "h"})
    else:
        yield from root.itertext()


def text_of(path, parts=None, max_chars=20000):
    """Read text from a document's main parts or from explicitly named parts."""
    limit = int(max_chars)
    if limit < 0:
        raise ValueError("max_chars must be non-negative")
    chunks = []
    remaining = limit
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if parts is None:
            selected = _main_parts(names)
        else:
            selected = [parts] if isinstance(parts, str) else list(parts)
        shared = []
        if any(part.startswith("xl/worksheets/") for part in selected) and "xl/sharedStrings.xml" in names:
            shared = list(_part_text(archive, "xl/sharedStrings.xml", []))
        for name in selected:
            if name not in names:
                continue
            for line in chain((f"== {name} ==",), _part_text(archive, name, shared)):
                line = line.strip()
                if not line:
                    continue
                chunk = ("\n" if chunks else "") + line
                chunks.append(chunk[:remaining])
                remaining -= min(len(chunk), remaining)
                if not remaining:
                    return "".join(chunks)
    return "".join(chunks)


def validate(path):
    """Check ZIP integrity, XML syntax, and OpenDocument packaging rules."""
    problems = []
    try:
        with zipfile.ZipFile(path) as archive:
            corrupt = archive.testzip()
            if corrupt is not None:
                problems.append(f"corrupt ZIP entry: {corrupt}")
            entries = archive.infolist()
            for entry in entries:
                name = entry.filename
                if name != corrupt and name.lower().endswith((".xml", ".svg", ".rels")):
                    try:
                        with archive.open(entry) as stream:
                            ET.parse(stream)
                    except (ET.ParseError, LookupError, ValueError) as exc:
                        problems.append(f"XML parse error in {name}: {exc}")
                if Path(name).suffix.lower() in _ODF_SUFFIXES | _OOXML_SUFFIXES:
                    problems.append(f"nested document archive: {name}")
            if Path(path).suffix.lower() in _ODF_SUFFIXES:
                if "mimetype" not in archive.namelist():
                    problems.append("mimetype part missing")
                else:
                    entry = archive.getinfo("mimetype")
                    if entries[0].filename != "mimetype":
                        problems.append("mimetype is not the first entry")
                    if entry.compress_type != zipfile.ZIP_STORED:
                        problems.append("mimetype must be stored uncompressed")
                    if not archive.read(entry).startswith(_ODF_MIMETYPE_PREFIX):
                        problems.append("mimetype does not identify an OpenDocument file")
    except (EOFError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        problems.append(f"could not read ZIP archive: {exc}")
    return {"ok": not problems, "problems": problems}
