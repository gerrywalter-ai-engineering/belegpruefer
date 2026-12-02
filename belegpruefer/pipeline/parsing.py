"""PDF -> numbered text blocks with page and bounding box.

Digital PDFs use the text layer (PyMuPDF). Pages without text fall back to OCR. The parser owns
every coordinate: the model only ever cites block IDs, so evidence positions are always real.

OCR engine (BELEGPRUEFER_OCR):

    rapid    default. RapidOCR, local, optional extra `ocr`
    mistral  Mistral OCR API (OCR 4, block bounding boxes). Sends the page image to Mistral:
             needs MISTRAL_API_KEY, costs about 0.004 USD per page, capped by
             BELEGPRUEFER_OCR_BUDGET_USD (default 0.20). Results are cached per page image in
             BELEGPRUEFER_OCR_CACHE (default .ocr-cache) so no page is paid for twice.
    none     no OCR; scanned pages stay empty
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import unicodedata
import urllib.request
from pathlib import Path
from typing import Any, Literal

import pymupdf

from belegpruefer.schemas import Block, ParsedDocument

MISTRAL_URL = "https://api.mistral.ai/v1/ocr"
MISTRAL_COST_PER_PAGE = 0.004  # USD, OCR 4 list price (4 USD per 1,000 pages)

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


_TAGS = re.compile(r"<[^>]+>")


def _block_lines(content: str) -> list[str]:
    """Text lines of one Mistral block. Markdown tables become 'cell | cell' like the text-layer
    rows; HTML tables are flattened the same way; markdown markup is dropped."""
    if "<tr" in content.lower():
        content = re.sub(r"(?i)</t[dh]>", " | ", content)
        content = re.sub(r"(?i)</tr>", "\n", content)
        content = _TAGS.sub("", content)
    lines = []
    for raw in content.splitlines():
        line = raw.strip()
        if line.startswith("|") or line.count(" | ") >= 1:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) or not c for c in cells):
                continue  # |---|---| separator
            line = " | ".join(re.sub(r"\*\*|__|`", "", c) for c in cells if c)
        else:
            line = re.sub(r"^#{1,6}\s+|^[-*]\s+|\*\*|__|`", "", line)
        line = clean(line)
        if line:
            lines.append(line)
    return lines


def lines_from_mistral_page(
    page: dict[str, Any], width: float, height: float
) -> list[tuple[tuple[float, float, float, float], str]]:
    """Mistral OCR page (with include_blocks) -> lines in PDF points. A block that holds several
    lines is split into equal horizontal bands, one per line."""
    dims = page.get("dimensions") or {}
    coords = [
        v
        for b in page.get("blocks") or []
        for v in (b.get("top_left_x"), b.get("top_left_y"), b.get("bottom_right_x"), b.get("bottom_right_y"))
        if v is not None
    ]
    normalized = bool(coords) and max(coords) <= 1.0
    sx = width if normalized else width / float(dims.get("width") or width)
    sy = height if normalized else height / float(dims.get("height") or height)
    out: list[tuple[tuple[float, float, float, float], str]] = []
    for b in page.get("blocks") or []:
        if b.get("type") == "image":
            continue
        lines = _block_lines(str(b.get("content") or ""))
        if not lines:
            continue
        x0, y0 = float(b["top_left_x"]) * sx, float(b["top_left_y"]) * sy
        x1, y1 = float(b["bottom_right_x"]) * sx, float(b["bottom_right_y"]) * sy
        band = (y1 - y0) / len(lines)
        for i, text in enumerate(lines):
            out.append(((round(x0, 1), round(y0 + i * band, 1), round(x1, 1), round(y0 + (i + 1) * band, 1)), text))
    return out


def _mistral_request(image_png: bytes) -> dict[str, Any]:
    key = os.environ.get("MISTRAL_API_KEY")
    if not key:
        raise RuntimeError("BELEGPRUEFER_OCR=mistral needs MISTRAL_API_KEY")
    body = {
        "model": os.environ.get("MISTRAL_OCR_MODEL", "mistral-ocr-latest"),
        "document": {"type": "image_url", "image_url": "data:image/png;base64," + base64.b64encode(image_png).decode()},
        "include_blocks": True,
    }
    req = urllib.request.Request(
        MISTRAL_URL,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def _lines_from_mistral(page: pymupdf.Page) -> list[tuple[tuple[float, float, float, float], str]]:
    from belegpruefer.budget import Budget

    png = page.get_pixmap(dpi=150).tobytes("png")
    cache_dir = Path(os.environ.get("BELEGPRUEFER_OCR_CACHE", ".ocr-cache"))
    cache = cache_dir / f"{hashlib.sha256(png).hexdigest()}.json"
    if cache.exists():
        result = json.loads(cache.read_text(encoding="utf-8"))
    else:
        budget = Budget(
            cap_usd=float(os.environ.get("BELEGPRUEFER_OCR_BUDGET_USD", "0.20")),
            path=Path(os.environ.get("BELEGPRUEFER_OCR_BUDGET_FILE", "ocr-ledger.json")),
        )
        budget.check(MISTRAL_COST_PER_PAGE)
        result = _mistral_request(png)
        budget.record(MISTRAL_COST_PER_PAGE, str(result.get("model", "mistral-ocr")), "ocr")
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(result), encoding="utf-8")
    pages = result.get("pages") or []
    if not pages:
        return []
    return merge_rows(lines_from_mistral_page(pages[0], page.rect.width, page.rect.height), tol=6.0)


def ocr_engine_name() -> str:
    return os.environ.get("BELEGPRUEFER_OCR", "rapid").strip().lower()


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
    engine = ocr_engine_name()
    for page_no, page in enumerate(doc, start=1):
        sizes.append((page.rect.width, page.rect.height))
        lines = [] if force_ocr else _lines_from_text_layer(page)
        if sum(len(t) for _, t in lines) < MIN_TEXT_CHARS and engine != "none":
            ocr_lines = _lines_from_mistral(page) if engine == "mistral" else _lines_from_ocr(page)
            if ocr_lines:
                lines, used_ocr = ocr_lines, True
        for bbox, text in lines:
            blocks.append(Block(id=len(blocks), page=page_no, bbox=bbox, text=text))
    doc.close()
    source: Literal["text_layer", "ocr", "empty"] = "empty" if not blocks else ("ocr" if used_ocr else "text_layer")
    ocr = ("mistral" if engine == "mistral" else "rapidocr") if used_ocr else ""
    return ParsedDocument(blocks=blocks, page_sizes=sizes, source=source, sha256=sha, ocr_engine=ocr)
