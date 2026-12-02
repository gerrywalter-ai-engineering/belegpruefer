"""Real contracts with expert labels: CUAD v1 (Contract Understanding Atticus Dataset, 510
commercial contracts from SEC filings, labelled by lawyers, CC BY 4.0).

CUAD's categories map onto the contract fields: Parties -> party, Effective / Agreement Date ->
contract_start, Renewal Term -> auto_renewal + renewal_period, Notice Period To Terminate
Renewal -> notice_period, Governing Law -> jurisdiction, Cap On Liability -> liability_cap.
A field is kept only when its labelled text is found on the page (that gives the evidence box).
The only risk that follows from the labels alone is a renewal of more than 12 months, so it is the
only risk scored on this set (`meta.risks_scored`).

    download https://zenodo.org/records/4595826/files/CUAD_v1.zip and unzip it, then
    python -m belegpruefer.evals.real_contracts --cuad CUAD_v1 --out data_cuad --n 30 --max-pages 6
    python -m belegpruefer.evals.run --data data_cuad --split all --kinds contract --extractor llm

Source: https://www.atticusprojectai.org/cuad (CC BY 4.0, The Atticus Project).
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import random
import re
from datetime import date
from pathlib import Path

import pymupdf

from belegpruefer.evals.generators import SEARCH_FLAGS, GroundTruth, GTField
from belegpruefer.normalize import parse_days, parse_months

csv.field_size_limit(10_000_000)


def _spans(cell: str | None) -> list[str]:
    if not cell or not cell.strip().startswith("["):
        return []
    try:
        out = ast.literal_eval(cell)
    except (ValueError, SyntaxError):
        return []
    return [re.sub(r"\s+", " ", s).strip() for s in out if isinstance(s, str) and s.strip()]


def us_date(raw: str | None) -> date | None:
    """CUAD answers dates as m/d/yy or m/d/yyyy."""
    m = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\s*", raw or "")
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y = y + (2000 if y < 50 else 1900) if y < 100 else y
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def party_names(answer: str | None) -> list[str]:
    """'PSiTech Corporation ("Licensor"); Empirical Ventures, Inc ("Licensee")' -> names."""
    names = []
    for part in (answer or "").split(";"):
        name = re.sub(r"\(.*?\)|\".*?\"|“.*?”", "", part).strip(" ,.;")
        if len(name) >= 3:
            names.append(name)
    return names


def _find(doc: pymupdf.Document, text: str) -> tuple[str, int, list[list[float]]] | None:
    """Locate a labelled span: the whole span when short, else its first and last words."""
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    if len(text) <= 80:
        for page_no, page in enumerate(doc, start=1):
            rects = page.search_for(text, flags=SEARCH_FLAGS)
            if rects:
                return text, page_no, [_box(r) for r in rects[:2]]
        if len(words) < 5:
            return None
    # Long clauses: a short opening ("This Agreement") occurs everywhere, so the first five and the
    # last five words must both be found on the same page, the end below the start.
    head_probe, tail_probe = " ".join(words[:5]), " ".join(words[-5:])
    for page_no, page in enumerate(doc, start=1):
        head = page.search_for(head_probe, flags=SEARCH_FLAGS)
        tail = page.search_for(tail_probe, flags=SEARCH_FLAGS)
        if head and tail:
            below = [t for t in tail if t.y0 >= head[0].y0 - 1] or tail
            return text, page_no, [_box(head[0]), _box(min(below, key=lambda t: t.y0))]
    for page_no, page in enumerate(doc, start=1):  # clause runs over a page break: its start counts
        head = page.search_for(" ".join(words[:7]), flags=SEARCH_FLAGS)
        if head:
            return text, page_no, [_box(head[0])]
    return None


def _box(r: pymupdf.Rect) -> list[float]:
    return [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)]


def ground_truth(row: dict[str, str], pdf: Path, doc_id: str) -> GroundTruth | None:
    fields: list[GTField] = []
    risks: list[str] = []
    with pymupdf.open(pdf) as doc:
        if sum(len(p.get_text()) for p in doc) < 500:
            return None  # no text layer

        def add(name: str, value: str, span: str) -> bool:
            hit = _find(doc, span)
            if hit:
                anchor, page, boxes = hit
                fields.append(GTField(name=name, value=value, anchor=anchor[:200], page=page, bboxes=boxes))
            return bool(hit)

        for name in party_names(row.get("Parties-Answer")):
            add("party", name, name)
        start = us_date(row.get("Effective Date-Answer")) or us_date(row.get("Agreement Date-Answer"))
        start_spans = _spans(row.get("Effective Date")) or _spans(row.get("Agreement Date"))
        if start and start_spans:
            add("contract_start", start.isoformat(), start_spans[0])
        renewal_spans = _spans(row.get("Renewal Term"))
        renewal_answer = (row.get("Renewal Term-Answer") or "").strip()
        months = parse_months(renewal_answer)
        auto = bool(renewal_spans) and re.search(r"automatic|unless", renewal_spans[0], re.IGNORECASE)
        if auto and add("auto_renewal", "yes", renewal_spans[0]) and months:
            add("renewal_period", renewal_answer, renewal_spans[0])
            if months > 12:
                risks.append("auto_renewal_over_12_months")
        notice_answer = (row.get("Notice Period To Terminate Renewal- Answer") or "").strip()
        notice_spans = _spans(row.get("Notice Period To Terminate Renewal"))
        if notice_spans and (parse_days(notice_answer) is not None or parse_months(notice_answer) is not None):
            add("notice_period", notice_answer, notice_spans[0])
        law = (row.get("Governing Law-Answer") or "").strip()
        law_spans = _spans(row.get("Governing Law"))
        if law and law_spans:
            add("jurisdiction", law, law_spans[0])
        cap_spans = _spans(row.get("Cap On Liability"))
        if (row.get("Cap On Liability-Answer") or "").strip().lower() == "yes" and cap_spans:
            add("liability_cap", cap_spans[0], cap_spans[0])
    if len(fields) < 4:
        return None
    return GroundTruth(
        id=doc_id,
        doc_type="contract",
        layout=f"cuad:{pdf.parent.name}",
        fields=fields,
        risks=sorted(set(risks)),
        variant="real",
        meta={
            "source": "CUAD v1 (CC BY 4.0)",
            "file": pdf.name,
            "partial": True,
            "risks_scored": ["auto_renewal_over_12_months"],
        },
    )


def build(cuad: Path, out: Path, n: int = 30, max_pages: int = 6, seed: int = 42) -> list[GroundTruth]:
    rows = list(csv.DictReader((cuad / "master_clauses.csv").open(encoding="utf-8")))
    pdfs = {p.name: p for p in cuad.rglob("*") if p.suffix.lower() == ".pdf"}
    rng = random.Random(seed)
    rng.shuffle(rows)
    # Renewal clauses are rare in short contracts; take up to half the set from contracts that have
    # one, so renewal, notice period and the renewal risk are measured at all.
    with_renewal = [r for r in rows if _spans(r.get("Renewal Term"))]
    rows = with_renewal[: n // 2 * 3] + [r for r in rows if r not in with_renewal[: n // 2 * 3]]
    renewal_quota = n // 2
    out.mkdir(parents=True, exist_ok=True)
    gts: list[GroundTruth] = []
    for row in rows:
        if len(gts) >= n:
            break
        pdf = pdfs.get(row["Filename"]) or pdfs.get(row["Filename"].replace(".pdf", ".PDF"))
        if pdf is None:
            continue
        with pymupdf.open(pdf) as d:
            if d.page_count > max_pages:
                continue
        doc_id = f"cuad-{len(gts):04d}"
        gt = ground_truth(row, pdf, doc_id)
        if gt is None:
            continue
        has_renewal = any(f.name == "auto_renewal" for f in gt.fields)
        if has_renewal:
            if renewal_quota <= 0:
                continue
            renewal_quota -= 1
        (out / f"{doc_id}.pdf").write_bytes(pdf.read_bytes())
        (out / f"{doc_id}.json").write_text(json.dumps(gt.to_json(), indent=1, ensure_ascii=False), encoding="utf-8")
        gts.append(gt)
    return gts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cuad", type=Path, required=True, help="unzipped CUAD_v1 folder")
    ap.add_argument("--out", type=Path, default=Path("data_cuad"))
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--max-pages", type=int, default=6)
    a = ap.parse_args()
    gts = build(a.cuad, a.out, a.n, a.max_pages)
    n_fields = sum(len(g.fields) for g in gts)
    n_risk = sum(bool(g.risks) for g in gts)
    print(
        f"{len(gts)} real contracts with {n_fields} labelled, located fields ({n_risk} with a long renewal) in {a.out}"
    )


if __name__ == "__main__":
    main()
