"""Grounding verifier: a claim is only kept if the document proves it.

For every claim the model returns (field, value, block_ids, quote):
1. the quote must occur (fuzzy, >= 90) in the cited blocks,
2. the quote must support the value (same date, amount, duration or text),
3. the evidence box comes from the parser, never from the model.

A claim that cites the wrong blocks but whose quote occurs verbatim elsewhere is relocated
(lower confidence). Anything else is `rejected` and can be sent back to the model once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from belegpruefer.normalize import (
    AMOUNT_FIELDS,
    BOOL_FIELDS,
    DATE_FIELDS,
    MONTH_FIELDS,
    durations,
    norm_iban,
    norm_text,
    norm_vat_id,
    parse_amount,
    parse_date,
    parse_rate,
)
from belegpruefer.schemas import (
    REPEATABLE_FIELDS,
    Block,
    Claim,
    Evidence,
    ExtractedField,
    FieldStatus,
    ParsedDocument,
)

QUOTE_THRESHOLD = 90
RELOCATE_THRESHOLD = 97
DEFAULT_TAU = 0.7


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("|", " ")).strip().lower()


def quote_score(quote: str, text: str) -> float:
    q, t = _norm(quote), _norm(text)
    if not q or not t:
        return 0.0
    if q in t:
        return 100.0
    return float(fuzz.partial_ratio(q, t))


def value_supported(field: str, value: str, quote: str) -> bool:
    """Does the quote actually say what the value claims?"""
    if field in DATE_FIELDS:
        d = parse_date(value)
        return d is not None and d == parse_date(quote)
    if field == "vat_rate":
        r = parse_rate(value)
        return r is not None and r in {parse_rate(m) for m in re.findall(r"\d+(?:[.,]\d+)?", quote)}
    if field in AMOUNT_FIELDS:
        a = parse_amount(value)
        if a is None:
            return False
        found = {parse_amount(m) for m in re.findall(r"\d[\d.,]*", quote)}
        return a in found
    if field in MONTH_FIELDS:
        # any duration the value states must be stated in the quote ("60 days", "one (1) calendar year")
        wanted = durations(value)
        return bool(wanted) and wanted <= durations(quote)
    if field in BOOL_FIELDS:
        return True  # yes/no is a judgement about the quote; the quote itself must exist
    if field == "iban":
        return norm_iban(value) in norm_iban(quote)
    if field in {"issuer_vat_id", "issuer_tax_number"}:
        return norm_vat_id(value) in norm_vat_id(quote)
    if field in {"currency", "price_interval"}:
        v = norm_text(value)
        q = norm_text(quote)
        aliases = {
            "eur": ("eur", "€", "euro"),
            "gbp": ("gbp", "£", "pound"),
            "usd": ("usd", "$", "dollar"),
            "month": ("month", "monat"),
            "year": ("year", "jahr", "annual"),
        }
        return any(a in q for a in aliases.get(v, (v,)))
    return fuzz.partial_ratio(norm_text(value), norm_text(quote)) >= 85


def _union(blocks: list[Block]) -> list[Evidence]:
    by_page: dict[int, list[Block]] = {}
    for b in blocks:
        by_page.setdefault(b.page, []).append(b)
    out = []
    for page, bs in by_page.items():
        out.append(
            Evidence(
                page=page,
                bbox=(
                    min(b.bbox[0] for b in bs),
                    min(b.bbox[1] for b in bs),
                    max(b.bbox[2] for b in bs),
                    max(b.bbox[3] for b in bs),
                ),
                quote="",
            )
        )
    return out


@dataclass
class Verdict:
    field: ExtractedField
    reason: str = ""


def verify_claim(claim: Claim, doc: ParsedDocument, *, tau: float = DEFAULT_TAU, relocate: bool = True) -> Verdict:
    name = claim.field
    if claim.value is None or not str(claim.value).strip():
        return Verdict(ExtractedField(name=name, status=FieldStatus.MISSING))
    value = str(claim.value).strip()
    quote = (claim.quote or value).strip()
    cited = [b for b in (doc.block(i) for i in claim.block_ids) if b is not None]
    score = quote_score(quote, " ".join(b.text for b in cited)) if cited else 0.0
    relocated = False
    if score < QUOTE_THRESHOLD and relocate:
        best = max(doc.blocks, key=lambda b: quote_score(quote, b.text), default=None)
        if best is not None and quote_score(quote, best.text) >= RELOCATE_THRESHOLD:
            cited, score, relocated = [best], quote_score(quote, best.text), True
    if score < QUOTE_THRESHOLD:
        why = "cited blocks do not exist" if not cited else f"quote not found in blocks {claim.block_ids}"
        return Verdict(ExtractedField(name=name, value=value, status=FieldStatus.REJECTED, note=why), why)
    if not value_supported(name, value, quote):
        why = f"the quote does not support the value {value!r}"
        return Verdict(ExtractedField(name=name, value=value, status=FieldStatus.REJECTED, note=why), why)
    evidence = _union(cited)
    for ev in evidence:
        ev.quote = quote
    confidence = 0.95 if score == 100 else 0.8
    if relocated:
        confidence -= 0.25
    status = FieldStatus.VERIFIED if confidence >= tau else FieldStatus.UNVERIFIED
    note = "block IDs corrected by the verifier" if relocated else ""
    return Verdict(
        ExtractedField(name=name, value=value, evidence=evidence, confidence=confidence, status=status, note=note)
    )


def accept_unverified(claim: Claim, doc: ParsedDocument) -> ExtractedField:
    """Ablation 'verifier off': trust the model; keep whatever blocks it cited as evidence."""
    if claim.value is None or not str(claim.value).strip():
        return ExtractedField(name=claim.field, status=FieldStatus.MISSING)
    cited = [b for b in (doc.block(i) for i in claim.block_ids) if b is not None]
    ev = _union(cited)
    for e in ev:
        e.quote = claim.quote or ""
    return ExtractedField(
        name=claim.field, value=str(claim.value).strip(), evidence=ev, confidence=0.8, status=FieldStatus.VERIFIED
    )


def collapse(fields: list[ExtractedField], allowed: tuple[str, ...]) -> list[ExtractedField]:
    """One result per scalar field (best status/confidence), all distinct values for repeatable
    fields, and a `missing` entry for every expected field the model did not return."""
    rank = {FieldStatus.VERIFIED: 3, FieldStatus.UNVERIFIED: 2, FieldStatus.REJECTED: 1, FieldStatus.MISSING: 0}
    out: list[ExtractedField] = []
    for name in allowed:
        cands = [f for f in fields if f.name == name]
        if name in REPEATABLE_FIELDS:
            seen: set[str] = set()
            for f in sorted(cands, key=lambda f: (-rank[f.status], -f.confidence)):
                key = norm_text(f.value)
                if f.shown and key not in seen:
                    seen.add(key)
                    out.append(f)
            out.extend(f for f in cands if not f.shown and f.status == FieldStatus.REJECTED)
            if not any(f.shown for f in cands):
                out.append(ExtractedField(name=name, status=FieldStatus.MISSING))
            continue
        best = max(cands, key=lambda f: (rank[f.status], f.confidence), default=None)
        out.append(best or ExtractedField(name=name, status=FieldStatus.MISSING))
    return out
