"""Prompting: classification, field extraction (with map-reduce and one verified retry) and
model-proposed contract risks. The model only returns block IDs and quotes; positions come
from the parser and every claim is checked by the grounding verifier."""

from __future__ import annotations

import hashlib
import re
from functools import cache
from pathlib import Path
from typing import Any

from belegpruefer.llm import LLMClient
from belegpruefer.pipeline.grounding import quote_score, verify_claim
from belegpruefer.schemas import (
    REPEATABLE_FIELDS,
    Block,
    CallRecord,
    Claim,
    Classification,
    DocType,
    ExtractionOutput,
    ParsedDocument,
    RiskFlag,
    RiskOutput,
    fields_for,
)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

FIELD_GUIDE = {
    "invoice_number": "the invoice number (Invoice No., Rechnungsnummer)",
    "invoice_date": "date the invoice was issued (Invoice Date, Date, Rechnungsdatum)",
    "service_date": "date of supply or end of the service period (Tax point, Date of supply, Service period, Leistungsdatum, "
    "Lieferdatum, Ausführungsdatum)",
    "issuer_name": "company name of the seller who issued the invoice. Find it in the footer line that also "
    "holds the VAT ID, tax number or company number and the bank details (or the letterhead with them). "
    "Name only, without address",
    "issuer_address": "street and city of the seller (from the same footer line as issuer_name)",
    "issuer_vat_id": "VAT ID / VAT registration number of the issuer (VAT Reg No., USt-IdNr., e.g. GB123456789, "
    "DE123456789)",
    "issuer_tax_number": "tax number of the issuer (Steuernummer, e.g. 12/345/67890; US: EIN / Tax ID)",
    "recipient_name": "name of the customer the invoice is addressed to (Bill To, Invoice To): the address block in the header "
    "whose name is NOT the seller's name from the footer. Name only",
    "recipient_address": "street and city of the customer (recipient), not of the seller",
    "line_item_net": "(repeat) net amount of one line item, from the last amount column of the item table",
    "net_total": "total net amount (Subtotal, Net total, Nettobetrag, Summe netto, Zwischensumme)",
    "vat_rate": "VAT or sales tax rate in percent (e.g. 20, 19, 8.25)",
    "vat_amount": "VAT or sales tax amount (VAT, Sales Tax, Umsatzsteuer, MwSt.)",
    "gross_total": "gross total to pay (Total, Total due, Amount due, Balance due, Gesamtbetrag, Brutto, "
    "Rechnungsbetrag, Zu zahlen)",
    "currency": "currency of the amounts as written next to the total (EUR, €, GBP, £, USD, $); cite the total line",
    "payment_terms": "payment terms sentence (Payment terms, Net 30, due within ..., Zahlungsziel, zahlbar innerhalb ...)",
    "iban": "IBAN of the bank account for payment (only an IBAN, not a US account or routing number)",
    "party": "(repeat) company name of one contracting party, name only, without city or role",
    "contract_start": "date the contract takes effect",
    "term": "initial term of the contract (e.g. 24 months)",
    "minimum_term": "minimum term",
    "notice_period": "notice period for termination or for stopping the renewal (e.g. 3 months, 60 days), as written",
    "auto_renewal": "yes or no: does the contract renew automatically? Cite the renewal clause.",
    "renewal_period": "length of each automatic renewal",
    "price_amount": "fee amount (number only, as written)",
    "price_interval": "fee interval: month or year",
    "price_adjustment_clause": "the sentence that says how fees can be changed",
    "liability_cap": "the sentence that limits or caps liability (the provider's or either party's), e.g. "
    "excludes indirect or consequential damages or caps damages at an amount or at the fees paid",
    "jurisdiction": "the country or state whose law governs the contract (e.g. Germany, England and Wales, New York)",
    "dpa_present": "yes if a data processing agreement (Art. 28 GDPR) is part of the contract, otherwise null",
}

RISK_GUIDE = {
    "auto_renewal_over_12_months": "renews automatically for more than 12 months at a time",
    "unilateral_price_adjustment": "the provider may change prices and the customer has no termination right",
    "liability_capped_to_fees": "provider liability is limited to the fees paid",
}


@cache
def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def prompt_hash() -> str:
    h = hashlib.sha256()
    for p in sorted(PROMPTS.glob("*.md")):
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def render_blocks(blocks: list[Block]) -> str:
    out, page = [], 0
    for b in blocks:
        if b.page != page:
            page = b.page
            out.append(f"--- page {page} ---")
        out.append(f"[{b.id}] {b.text}")
    return "\n".join(out)


# --- classification -----------------------------------------------------------------------

INVOICE_HINTS = (
    r"\b(rechnung|invoice|ust|mwst|umsatzsteuer|iban|netto|brutto|zahlbar|vat|subtotal|bill to|amount due|sales tax)\b"
)
CONTRACT_HINTS = r"\b(agreement|vertrag|terminat|liability|governed|notice|renew|party|parties)\b"


def classify_heuristic(doc: ParsedDocument) -> tuple[DocType, float]:
    text = doc.text().lower()[:6000]
    inv = len(re.findall(INVOICE_HINTS, text))
    con = len(re.findall(CONTRACT_HINTS, text))
    if inv == con == 0:
        return "unknown", 0.0
    total = inv + con
    return ("invoice", inv / total) if inv >= con else ("contract", con / total)


def classify(doc: ParsedDocument, llm: LLMClient | None, mode: str = "auto") -> tuple[DocType, list[CallRecord]]:
    """auto: keyword heuristic when it is clear (>= 80 %), the model otherwise."""
    guess, share = classify_heuristic(doc)
    if mode == "heuristic" or llm is None or (mode == "auto" and share >= 0.8):
        return guess, []
    head = render_blocks(doc.blocks[:40])
    out, rec = llm.structured(
        "classify",
        [{"role": "system", "content": prompt("classify")}, {"role": "user", "content": head}],
        Classification,
        max_tokens=50,
    )
    return out.doc_type, [rec]


# --- extraction ---------------------------------------------------------------------------


def field_guide(doc_type: DocType) -> str:
    return "\n".join(f"- {f}: {FIELD_GUIDE[f]}" for f in fields_for(doc_type))


CONTRACT_CHUNK_CHARS = 12_000


def chunk_blocks(blocks: list[Block], max_chars: int) -> list[list[Block]]:
    chunks: list[list[Block]] = [[]]
    size = 0
    for b in blocks:
        if size + len(b.text) + 8 > max_chars and chunks[-1]:
            chunks.append([])
            size = 0
        chunks[-1].append(b)
        size += len(b.text) + 8
    return chunks


def _messages(doc_type: DocType, blocks: list[Block]) -> list[dict[str, Any]]:
    system = prompt("extract").format(doc_type=doc_type, field_guide=field_guide(doc_type))
    return [{"role": "system", "content": system}, {"role": "user", "content": render_blocks(blocks)}]


def _clean(claims: list[Claim], doc_type: DocType) -> list[Claim]:
    allowed = set(fields_for(doc_type))
    out = [c for c in claims if c.field in allowed]
    seen: set[str] = set()
    unique = []
    for c in out:  # first claim per scalar field wins inside one response
        if c.field in REPEATABLE_FIELDS or c.field not in seen:
            unique.append(c)
            seen.add(c.field)
    return unique


def extract(
    doc: ParsedDocument, doc_type: DocType, llm: LLMClient, *, retry: bool = True, max_tokens: int = 1800
) -> tuple[list[Claim], list[CallRecord]]:
    calls: list[CallRecord] = []
    window_chars = max(2000, (llm.context_window("extract") - max_tokens - 1500) * 3)
    # Contracts go in sections: in one long prompt a small model overlooks the clauses near the end
    # (governing law, liability, renewal), measured on real CUAD contracts.
    limit = CONTRACT_CHUNK_CHARS if doc_type == "contract" else 60_000
    chunks = chunk_blocks(doc.blocks, min(window_chars, limit))
    claims: list[Claim] = []
    for chunk in chunks:  # map
        out, rec = llm.structured("extract", _messages(doc_type, chunk), ExtractionOutput, max_tokens=max_tokens)
        calls.append(rec)
        claims.extend(_clean(out.claims, doc_type))
    # reduce: per scalar field keep the first claim that has a value
    merged: list[Claim] = []
    taken: set[str] = set()
    for c in claims:
        if c.field in REPEATABLE_FIELDS:
            merged.append(c)
        elif c.field not in taken and c.value not in (None, ""):
            merged.append(c)
            taken.add(c.field)
    if not retry:
        return merged, calls
    problems = []
    for c in merged:
        v = verify_claim(c, doc)
        if v.reason:
            problems.append(
                f"- {c.field}: you said {c.value!r} citing blocks {c.block_ids} with quote {c.quote!r}, but {v.reason}."
            )
    if not problems:
        return merged, calls
    msgs = _messages(doc_type, doc.blocks if len(chunks) == 1 else doc.blocks[: len(chunks[0])])
    msgs.append({"role": "user", "content": prompt("retry").format(problems="\n".join(problems))})
    out, rec = llm.structured("extract", msgs, ExtractionOutput, max_tokens=max_tokens)
    calls.append(rec)
    fixed = {c.field: c for c in _clean(out.claims, doc_type) if c.field not in REPEATABLE_FIELDS}
    fixed_rep = [c for c in _clean(out.claims, doc_type) if c.field in REPEATABLE_FIELDS]
    result = []
    for c in merged:
        if c.field in fixed and verify_claim(c, doc).reason:
            result.append(fixed.pop(c.field))
        else:
            result.append(c)
    return result + list(fixed.values()) + fixed_rep, calls


def model_risks(doc: ParsedDocument, llm: LLMClient) -> tuple[list[RiskFlag], list[CallRecord]]:
    guide = "\n".join(f"- {k}: {v}" for k, v in RISK_GUIDE.items())
    msgs = [
        {"role": "system", "content": prompt("risk").format(risk_guide=guide)},
        {"role": "user", "content": render_blocks(doc.blocks)},
    ]
    out, rec = llm.structured("risk_flags", msgs, RiskOutput, max_tokens=600)
    flags = []
    for r in out.risks:
        if r.code not in RISK_GUIDE or not r.quote:
            continue
        cited = [b for b in (doc.block(i) for i in r.block_ids) if b is not None]
        best = max(cited or doc.blocks, key=lambda b: quote_score(r.quote or "", b.text), default=None)
        if best is None or quote_score(r.quote, best.text) < 90:
            continue  # a risk without proof is dropped
        from belegpruefer.schemas import Evidence

        flags.append(
            RiskFlag(
                code=r.code,
                message=RISK_GUIDE[r.code],
                source="model",
                evidence=[Evidence(page=best.page, bbox=best.bbox, quote=r.quote)],
            )
        )
    return flags, [rec]
