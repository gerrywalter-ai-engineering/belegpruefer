"""Synthetic document generators. Ground truth (values, evidence positions, injected errors)
is written while the document is generated, so it never has to be annotated by hand."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pymupdf

# Expand ligatures (fi, fl) so searches match plain text.
SEARCH_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP


@dataclass
class GTField:
    name: str
    value: str
    anchor: str  # unique text on the page that contains the value (used to locate evidence)
    page: int = 1
    bboxes: list[list[float]] = field(default_factory=list)


@dataclass
class GroundTruth:
    id: str
    doc_type: str
    layout: str
    fields: list[GTField]
    errors: list[str] = field(default_factory=list)  # expected rule-finding codes
    risks: list[str] = field(default_factory=list)  # expected risk-flag codes
    variant: str = "digital"
    meta: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def iban_checksum_ok(iban: str) -> bool:
    s = iban.replace(" ", "").upper()
    if len(s) < 15 or not s[:2].isalpha():
        return False
    rearranged = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1


def make_iban(rng: random.Random, valid: bool = True) -> str:
    bban = "".join(str(rng.randint(0, 9)) for _ in range(18))
    check = 98 - int("".join(str(int(c, 36)) for c in bban + "DE00")) % 97
    if not valid:
        check = (check + rng.randint(1, 50)) % 97 or 7
    raw = f"DE{check:02d}{bban}"
    return " ".join(raw[i : i + 4] for i in range(0, len(raw), 4))


def locate(pdf_bytes: bytes, gt: GroundTruth) -> None:
    """Fill in page and bounding boxes for every ground-truth field from its anchor text."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    for f in gt.fields:
        for page_no, page in enumerate(doc, start=1):
            rects = (
                _row_rects(page, f.anchor)
                if f.anchor.startswith("ROW:")
                else page.search_for(f.anchor, flags=SEARCH_FLAGS) or _long_rects(page, f.anchor)
            )
            if rects:
                f.page = page_no
                f.bboxes = [[round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)] for r in rects]
                break
        else:
            raise ValueError(f"{gt.id}: anchor not found for {f.name}: {f.anchor!r}")
    doc.close()


def _long_rects(page: pymupdf.Page, anchor: str) -> list[pymupdf.Rect]:
    """Sentences that wrap over several lines: locate their first and last words separately."""
    words = anchor.split()
    if len(words) < 4:
        return []
    head: list[pymupdf.Rect] = []
    tail: list[pymupdf.Rect] = []
    for k in (5, 4, 3, 2):
        head = head or page.search_for(" ".join(words[:k]), flags=SEARCH_FLAGS)
        tail = tail or page.search_for(" ".join(words[-k:]), flags=SEARCH_FLAGS)
    if not head:
        return []
    if tail:
        below = [t for t in tail if t.y0 >= head[0].y0 - 1]
        return [head[0], min(below, key=lambda t: t.y0)] if below else [head[0]]
    return [head[0]]


def _row_rects(page: pymupdf.Page, anchor: str) -> list[pymupdf.Rect]:
    """'ROW:<label>|<value>': the value cell on the same table row as the label -> row box."""
    label, value = anchor[4:].split("|", 1)
    value = value.split(" ")[0]  # amount without currency (the currency may wrap in the cell)
    label_rects = page.search_for(label, flags=SEARCH_FLAGS) or page.search_for(label.split(" ")[0], flags=SEARCH_FLAGS)
    for lr in label_rects:
        same_row = [r for r in page.search_for(value, flags=SEARCH_FLAGS) if r.x0 > lr.x0 and abs(r.y0 - lr.y0) < 10]
        if same_row:
            right = max(same_row, key=lambda r: r.x0)
            return [lr | right]
    return []


def html_to_pdf(html: str, css: str, pages_hint: int = 1) -> bytes:
    """Render simple HTML into an A4 PDF with PyMuPDF's Story engine (no external tools)."""
    story = pymupdf.Story(html=html, user_css=css)
    buf = pymupdf.open()
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (50, 50, -50, -50)  # noqa: RUF005 - Rect arithmetic, not tuple concatenation
    writer_stream = __import__("io").BytesIO()
    writer = pymupdf.DocumentWriter(writer_stream)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    buf.close()
    return writer_stream.getvalue()


def write_pair(out_dir: Path, gt: GroundTruth, pdf: bytes) -> None:
    import json

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{gt.id}.pdf").write_bytes(pdf)
    (out_dir / f"{gt.id}.json").write_text(json.dumps(gt.to_json(), indent=1, ensure_ascii=False), encoding="utf-8")
