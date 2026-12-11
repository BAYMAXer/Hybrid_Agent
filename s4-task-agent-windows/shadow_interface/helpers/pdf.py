"""Inspect PDFs and render page previews through the bundled PDFium backend."""

from contextlib import closing
from math import isfinite
from operator import index
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

import pypdfium2 as pdfium


# PDFium requires native operations to be serialized even across documents.
_PDFIUM_LOCK = Lock()


def _page_indexes(requested, count):
    if requested is None:
        return range(count)
    try:
        first, last = requested
        first, last = index(first), index(last)
    except (TypeError, ValueError) as exc:
        raise ValueError("pages must be a pair of 1-based integer page numbers") from exc
    if not 1 <= first <= last <= count:
        raise ValueError(f"pages must satisfy 1 <= first <= last <= {count}")
    return range(first - 1, last)


def text(path, pages=None):
    """Extract the PDF text layer, optionally from an inclusive 1-based page range.

    Pass pages=(first, last) to read a range. A PDF without extractable text
    returns an empty string. Use pages() to view scanned pages as PNG files.
    """
    page_texts = []
    with _PDFIUM_LOCK, pdfium.PdfDocument(path) as document:
        for page_index in _page_indexes(pages, len(document)):
            with closing(document[page_index]) as page, closing(page.get_textpage()) as text_page:
                page_texts.append(text_page.get_text_bounded().replace("\r\n", "\n"))
    return "\f".join(page_texts) if any(page_texts) else ""


def pages(path, out_prefix, dpi=100):
    """Render every PDF page to <out_prefix>-<page>.png in page order.

    Returns absolute paths to the PNGs written by this call. Page numbers
    start at 1. Supply a positive DPI for larger or smaller previews.
    """
    dpi = float(dpi)
    if not isfinite(dpi) or dpi <= 0:
        raise ValueError("dpi must be a positive finite number")

    prefix = Path(out_prefix).absolute()
    with _PDFIUM_LOCK, pdfium.PdfDocument(path) as document:
        count = len(document)
        padding = len(str(count))
        prefix.parent.mkdir(parents=True, exist_ok=True)
        outputs = []
        with TemporaryDirectory(prefix=".s4-pdf-", dir=prefix.parent) as stage:
            for page_number in range(1, count + 1):
                name = f"{prefix.name}-{page_number:0{padding}d}.png"
                with closing(document[page_number - 1]) as page:
                    with closing(page.render(scale=dpi / 72)) as bitmap, bitmap.to_pil() as image:
                        image.save(Path(stage) / name, format="PNG")
                outputs.append(prefix.with_name(name))
            for output in outputs:
                (Path(stage) / output.name).replace(output)
    return [str(output) for output in outputs]


def n_pages(path):
    """Return the document's page count as an integer."""
    with _PDFIUM_LOCK, pdfium.PdfDocument(path) as document:
        return len(document)


def info(path):
    """Return PDF metadata, page count and first-page dimensions in points."""
    with _PDFIUM_LOCK, pdfium.PdfDocument(path) as document:
        count = len(document)
        info = document.get_metadata_dict(skip_empty=True)
        info["Pages"] = str(count)
        if count:
            width, height = document.get_page_size(0)
            info["Page size"] = f"{width:g} x {height:g} pts"
        version = document.get_version()
        if version is not None:
            major, minor = divmod(version, 10)
            info["PDF version"] = f"{major}.{minor}"
        return info
