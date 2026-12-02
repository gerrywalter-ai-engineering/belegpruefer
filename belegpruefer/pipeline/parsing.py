"""PDF -> numbered text blocks with page and bounding box.

Digital PDFs use the text layer (PyMuPDF). Pages without text fall back to OCR
(RapidOCR, optional extra `ocr`). The parser owns every coordinate: the model only ever
cites block IDs, so evidence positions are always real.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Literal

import pymupdf

from belegpruefer.schemas import Block, ParsedDocument

MIN_TEXT_CHARS = 20
# Expand ligatures (fi, fl) instead of keeping them as single glyphs.
TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()


def _lines_from_text_layer(page: pymupdf.Page) -> list[tuple[tuple[float, float, float, float], str]]:
    lines = []
    for block in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            text = clean("".join(span["text"] for span in line["spans"]))
            if text:
                lines.append((tuple(round(c, 1) for c in line["bbox"]), text))
    return merge_rows(lines)


def merge_rows(
    lines: list[tuple[tuple[float, float, float, float], str]], tol: float = 2.5
) -> list[tuple[tuple[float, float, float, float], str]]:
    """Join lines that sit on the same visual row (table cells) into one block, separated by
    ' | ', so a line item or a 'label: value' pair reaches the model as one unit."""
    lines = sorted(lines, key=lambda item: (item[0][1], item[0][0]))
    rows: list[list[tuple[tuple[float, float, float, float], str]]] = []
    for item in lines:
        if rows and abs(item[0][1] - rows[-1][0][0][1]) <= tol:
            rows[-1].append(item)
        else:
            rows.append([item])
    merged = []
    for row in rows:
        row.sort(key=lambda item: item[0][0])
        if len(row) < 3:  # two columns side by side (e.g. sender | recipient) stay separate
            merged.extend(row)
            continue
        x0 = min(b[0] for b, _ in row)
        y0 = min(b[1] for b, _ in row)
        x1 = max(b[2] for b, _ in row)
        y1 = max(b[3] for b, _ in row)
        merged.append(((x0, y0, x1, y1), " | ".join(t for _, t in row)))
    return merged


def _lines_from_ocr(page: pymupdf.Page) -> list[tuple[tuple[float, float, float, float], str]]:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return []
    import numpy as np

    zoom = 2.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    engine = _ocr_engine(RapidOCR)
    result, _ = engine(img)
    lines = []
    for box, text, _score in result or []:
        xs = [p[0] / zoom for p in box]
        ys = [p[1] / zoom for p in box]
        text = clean(text)
        if text:
            lines.append(((min(xs), min(ys), max(xs), max(ys)), text))
    return merge_rows(lines, tol=6.0)


_ENGINE = None


def _ocr_engine(factory):
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = factory()
    return _ENGINE


def ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def parse_pdf(path: str | Path | bytes, *, force_ocr: bool = False) -> ParsedDocument:
    data = path if isinstance(path, bytes) else Path(path).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    doc = pymupdf.open(stream=data, filetype="pdf")
    blocks: list[Block] = []
    sizes: list[tuple[float, float]] = []
    used_ocr = False
    for page_no, page in enumerate(doc, start=1):
        sizes.append((page.rect.width, page.rect.height))
        lines = [] if force_ocr else _lines_from_text_layer(page)
        if sum(len(t) for _, t in lines) < MIN_TEXT_CHARS:
            ocr_lines = _lines_from_ocr(page)
            if ocr_lines:
                lines, used_ocr = ocr_lines, True
        for bbox, text in lines:
            blocks.append(Block(id=len(blocks), page=page_no, bbox=bbox, text=text))
    doc.close()
    source: Literal["text_layer", "ocr", "empty"] = "empty" if not blocks else ("ocr" if used_ocr else "text_layer")
    return ParsedDocument(blocks=blocks, page_sizes=sizes, source=source, sha256=sha)
