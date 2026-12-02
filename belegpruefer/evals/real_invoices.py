"""Real invoices with automatic ground truth: ZUGFeRD / Factur-X PDFs carry the structured
invoice as embedded XML (Cross Industry Invoice). This module reads that XML and keeps every field
whose value is both in the XML and visibly printed on the page; the printed occurrence gives the
evidence box. No manual annotation, no guessing.

    git clone --depth 1 --filter=blob:none --sparse https://github.com/ZUGFeRD/corpus.git
    (cd corpus && git sparse-checkout set ZUGFeRDv2/correct ZUGFeRDv1/correct XML-Rechnung/FX)
    python -m belegpruefer.evals.real_invoices --corpus corpus --out data_real
    python -m belegpruefer.evals.run --data data_real --split all --kinds invoice --extractor llm

Source: https://github.com/ZUGFeRD/corpus (Apache-2.0).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymupdf

from belegpruefer.evals.generators import SEARCH_FLAGS, GroundTruth, GTField

XML_NAMES = ("factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml", "zugferd_invoice.xml", "order-x.xml")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first(el: ET.Element | None, *path: str) -> ET.Element | None:
    """Namespace-agnostic: first descendant matching the chain of local names."""
    if el is None:
        return None
    if not path:
        return el
    for child in el.iter():
        if child is not el and _local(child.tag) == path[0]:
            found = _first(child, *path[1:])
            if found is not None:
                return found
    return None


def _text(el: ET.Element | None, *path: str) -> str | None:
    node = _first(el, *path)
    return node.text.strip() if node is not None and node.text and node.text.strip() else None


def _date(raw: str | None) -> date | None:
    if raw and len(raw) >= 8 and raw[:8].isdigit():
        try:
            return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
        except ValueError:
            return None
    return None


def _amount(raw: str | None) -> Decimal | None:
    try:
        return Decimal(raw).quantize(Decimal("0.01")) if raw else None
    except InvalidOperation:
        return None


def embedded_xml(pdf: Path) -> bytes | None:
    with pymupdf.open(pdf) as doc:
        names = doc.embfile_names()
        pick = next((n for n in names if n.lower() in XML_NAMES), None) or next(
            (n for n in names if n.lower().endswith(".xml")), None
        )
        return doc.embfile_get(pick) if pick else None


def values_from_xml(xml: bytes) -> dict[str, object]:
    root = ET.fromstring(xml)
    doc = _first(root, "ExchangedDocument") or _first(root, "HeaderExchangedDocument")
    seller, buyer = _first(root, "SellerTradeParty"), _first(root, "BuyerTradeParty")
    # The header summation is the one with a grand total (line items have their own summations).
    summ = next(
        (
            e
            for e in root.iter()
            if _local(e.tag).endswith("MonetarySummation") and _first(e, "GrandTotalAmount") is not None
        ),
        None,
    )
    out: dict[str, object] = {
        "invoice_number": _text(doc, "ID"),
        "invoice_date": _date(_text(doc, "IssueDateTime", "DateTimeString")),
        "service_date": _date(_text(root, "ActualDeliverySupplyChainEvent", "OccurrenceDateTime", "DateTimeString")),
        "currency": _text(root, "InvoiceCurrencyCode"),
        "iban": _text(root, "IBANID"),
        "net_total": _amount(_text(summ, "TaxBasisTotalAmount")),
        "vat_amount": _amount(_text(summ, "TaxTotalAmount")),
        "gross_total": _amount(_text(summ, "GrandTotalAmount")),
    }
    for role, party in (("issuer", seller), ("recipient", buyer)):
        out[f"{role}_name"] = _text(party, "Name")
        out[f"{role}_street"] = _text(party, "PostalTradeAddress", "LineOne")
        out[f"{role}_city"] = _text(party, "PostalTradeAddress", "CityName")
        out[f"{role}_postcode"] = _text(party, "PostalTradeAddress", "PostcodeCode")
    if seller is not None:
        for reg in seller.iter():
            if _local(reg.tag) == "ID" and reg.get("schemeID") in ("VA", "FC") and reg.text:
                out["issuer_vat_id" if reg.get("schemeID") == "VA" else "issuer_tax_number"] = reg.text.strip()
    rates = set()
    settlement = _first(root, "ApplicableHeaderTradeSettlement") or _first(root, "ApplicableSupplyChainTradeSettlement")
    if settlement is not None:
        for tax in settlement:
            if _local(tax.tag) == "ApplicableTradeTax":
                r = _text(tax, "RateApplicablePercent") or _text(tax, "ApplicablePercent")
                if r:
                    rates.add(Decimal(r).normalize())
    out["vat_rate"] = next(iter(rates)) if len(rates) == 1 else None
    out["line_item_net"] = [
        a
        for a in (
            _amount(_text(li, "LineTotalAmount"))
            for li in root.iter()
            if _local(li.tag) == "IncludedSupplyChainTradeLineItem"
        )
        if a is not None
    ]
    return out


def amount_forms(a: Decimal) -> list[str]:
    s = f"{a:.2f}"
    whole, frac = s.split(".")
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    groups = f"{int(whole):,}"
    sign = "-" if neg else ""
    return [
        f"{sign}{groups.replace(',', '.')},{frac}",
        f"{sign}{whole},{frac}",
        f"{sign}{groups}.{frac}",
        f"{sign}{whole}.{frac}",
    ]


def date_forms(d: date) -> list[str]:
    return [f"{d:%d.%m.%Y}", f"{d.day}.{d.month}.{d.year}", d.isoformat(), f"{d:%d/%m/%Y}", f"{d:%d.%m.%y}"]


def iban_forms(iban: str) -> list[str]:
    raw = iban.replace(" ", "")
    return [" ".join(raw[i : i + 4] for i in range(0, len(raw), 4)), raw]


def rate_forms(r: Decimal) -> list[str]:
    n = f"{r:f}".rstrip("0").rstrip(".") if "." in f"{r:f}" else f"{r:f}"
    return [f"{n} %", f"{n}%", f"{n},00 %", f"{n},00%", f"{n}.00 %", f"{n}.00%", f"{n},0 %", f"{n},0%"]


def _find(doc: pymupdf.Document, candidates: list[str]) -> tuple[str, int, list[list[float]]] | None:
    for cand in candidates:
        for page_no, page in enumerate(doc, start=1):
            rects = page.search_for(cand, flags=SEARCH_FLAGS)
            if rects:
                return cand, page_no, [[round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)] for r in rects]
    return None


def ground_truth(pdf: Path, doc_id: str, layout: str) -> GroundTruth | None:
    xml = embedded_xml(pdf)
    if not xml:
        return None
    try:
        v = values_from_xml(xml)
    except ET.ParseError:
        return None
    fields: list[GTField] = []
    with pymupdf.open(pdf) as doc:
        if sum(len(p.get_text()) for p in doc) < 50:
            return None  # image-only; out of scope for this set

        def add(name: str, value: str, candidates: list[str]) -> None:
            hit = _find(doc, [c for c in candidates if c])
            if hit:
                anchor, page, boxes = hit
                fields.append(GTField(name=name, value=value, anchor=anchor, page=page, bboxes=boxes))

        for name in ("invoice_number", "issuer_name", "recipient_name", "issuer_vat_id", "issuer_tax_number"):
            if v.get(name):
                add(name, str(v[name]), [str(v[name])])
        for role in ("issuer", "recipient"):
            street, city, pc = v.get(f"{role}_street"), v.get(f"{role}_city"), v.get(f"{role}_postcode")
            if street:
                value = f"{street}, {pc or ''} {city or ''}".strip().rstrip(",")
                add(f"{role}_address", value, [str(street)])
        for name in ("invoice_date", "service_date"):
            d = v.get(name)
            if isinstance(d, date):
                add(name, d.isoformat(), date_forms(d))
        for name in ("net_total", "vat_amount", "gross_total"):
            a = v.get(name)
            if isinstance(a, Decimal):
                add(name, str(a), amount_forms(a))
        rate = v.get("vat_rate")
        if isinstance(rate, Decimal):
            add("vat_rate", f"{rate:f}", rate_forms(rate))
        if v.get("currency"):
            cur = str(v["currency"])
            add("currency", cur, [cur, "€"] if cur == "EUR" else [cur])
        if v.get("iban"):
            add("iban", str(v["iban"]).replace(" ", ""), iban_forms(str(v["iban"])))
        items = v.get("line_item_net") or []
        assert isinstance(items, list)
        for a in items:
            add("line_item_net", str(a), amount_forms(a))
    if len(fields) < 5:
        return None
    return GroundTruth(
        id=doc_id,
        doc_type="invoice",
        layout=layout,
        fields=fields,
        variant="real",
        meta={"source": "ZUGFeRD corpus", "file": pdf.name, "partial": True},
    )


def build(corpus: Path, out: Path) -> list[GroundTruth]:
    out.mkdir(parents=True, exist_ok=True)
    gts: list[GroundTruth] = []
    seen: set[str] = set()
    seen_keys: set[str] = set()
    for pdf in sorted(corpus.rglob("*.pdf")):
        if "/fail/" in pdf.as_posix() or pdf.stat().st_size > 8_000_000:
            continue
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        if sha in seen:
            continue
        seen.add(sha)
        doc_id = f"real-{len(gts):04d}"
        gt = ground_truth(pdf, doc_id, f"zugferd:{pdf.parent.name}")
        if gt is None:
            continue
        # The corpus holds many variants of the same sample invoice: keep one per issuer, number and total.
        g = {f.name: f.value for f in gt.fields}
        key = f"{g.get('issuer_name')}|{g.get('invoice_number')}|{g.get('gross_total')}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        (out / f"{doc_id}.pdf").write_bytes(pdf.read_bytes())
        (out / f"{doc_id}.json").write_text(json.dumps(gt.to_json(), indent=1, ensure_ascii=False), encoding="utf-8")
        gts.append(gt)
    return gts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("data_real"))
    a = ap.parse_args()
    gts = build(a.corpus, a.out)
    n_fields = sum(len(g.fields) for g in gts)
    print(f"{len(gts)} real invoices with {n_fields} printed, XML-confirmed fields written to {a.out}")


if __name__ == "__main__":
    main()
