"""The agent loop for one document: parse -> classify -> extract -> verify (+ one retry) ->
rules -> risks -> confidence."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from belegpruefer.llm import LLMClient
from belegpruefer.normalize import durations
from belegpruefer.pipeline import extraction, roles, rules
from belegpruefer.pipeline.grounding import DEFAULT_TAU, accept_unverified, collapse, verify_claim
from belegpruefer.pipeline.parsing import parse_pdf
from belegpruefer.schemas import DocumentResult, FieldStatus, ParsedDocument, RiskFlag, fields_for

RISK_FIELD = {
    "auto_renewal_over_12_months": "renewal_period",
    "unilateral_price_adjustment": "price_adjustment_clause",
    "liability_capped_to_fees": "liability_cap",
}


@dataclass
class Options:
    verifier: bool = True
    retry: bool = True
    model_risks: bool = True
    classify: str = "auto"  # auto | heuristic | llm
    tau: float = DEFAULT_TAU
    today: date | None = None
    force_ocr: bool = False
    seller_check: bool = True


def risk_plausible(flag: RiskFlag) -> bool:
    """A model-proposed risk must be backed by what its own quote says, checked by code: a renewal
    risk needs a duration over 12 months in the quote, a fee cap needs fees or amounts paid, a price
    change needs prices or fees."""
    quote = " ".join(e.quote for e in flag.evidence).lower()
    if flag.code == "auto_renewal_over_12_months":
        months = [int(d[:-1]) for d in durations(quote) if d.endswith("m")]
        return bool(months) and max(months) > 12
    if flag.code == "liability_capped_to_fees":
        return bool(re.search(r"\b(fees?|amounts?|charges|paid|payable|price)\b", quote))
    if flag.code == "unilateral_price_adjustment":
        return bool(re.search(r"\b(prices?|fees?|rates?|charges)\b", quote))
    return True


def adjust_confidence(result: DocumentResult) -> None:
    """Fields involved in a failed consistency rule are less certain -> review queue."""
    suspicious: set[str] = set()
    for f in result.findings:
        if f.severity == "error" and not f.code.startswith("missing_") and f.code != "duplicate_invoice":
            suspicious.update(f.fields)
    for fld in result.fields:
        if fld.name in suspicious and fld.status == FieldStatus.VERIFIED:
            fld.confidence = round(fld.confidence - 0.2, 2)


def apply_tau(result: DocumentResult, tau: float) -> None:
    for fld in result.fields:
        if fld.status in (FieldStatus.VERIFIED, FieldStatus.UNVERIFIED):
            fld.status = FieldStatus.VERIFIED if fld.confidence >= tau else FieldStatus.UNVERIFIED


def process_parsed(
    doc: ParsedDocument,
    llm: LLMClient,
    opts: Options | None = None,
    *,
    registry: rules.DuplicateRegistry | None = None,
    doc_id: str = "",
) -> DocumentResult:
    opts = opts or Options()
    started = time.monotonic()
    doc_type, calls = extraction.classify(doc, llm, opts.classify)
    result = DocumentResult(
        doc_type=doc_type,
        fields=[],
        profile=getattr(llm, "profile", ""),
        parse_source=f"ocr:{doc.ocr_engine}" if doc.ocr_engine else doc.source,
    )
    if doc_type == "unknown" or not doc.blocks:
        result.calls = calls
        result.latency_ms = int((time.monotonic() - started) * 1000)
        return result
    claims, ext_calls = extraction.extract(doc, doc_type, llm, retry=opts.retry and opts.verifier)
    calls += ext_calls
    if opts.verifier:
        fields = [verify_claim(c, doc, tau=opts.tau).field for c in claims]
    else:
        fields = [accept_unverified(c, doc) for c in claims]
    result.fields = collapse(fields, fields_for(doc_type))
    if doc_type == "invoice":
        if opts.seller_check:
            roles.fix_roles(doc, result.fields)
            roles.fix_recipient_address(doc, result.fields)
        region = rules.detect_region(result.fields, doc.text())
        result.region = region
        result.findings = rules.check_invoice(result.fields, registry=registry, doc_id=doc_id, region=region)
    else:
        result.findings = rules.check_contract(result.fields, today=opts.today)
        flags: list[RiskFlag] = rules.contract_risks(result.fields)
        if opts.model_risks:
            extra, risk_calls = extraction.model_risks(doc, llm)
            calls += risk_calls
            # A model proposal only counts where the rules could not judge the clause themselves
            # (the clause was not extracted and verified); otherwise the rule decides.
            have = {f.code for f in flags}
            judged = {f.name for f in result.fields if f.shown}
            flags += [
                f for f in extra if f.code not in have and RISK_FIELD.get(f.code) not in judged and risk_plausible(f)
            ]
        result.risk_flags = flags
    adjust_confidence(result)
    apply_tau(result, opts.tau)
    result.calls = calls
    result.latency_ms = int((time.monotonic() - started) * 1000)
    return result


def process_pdf(pdf: str | Path | bytes, llm: LLMClient, opts: Options | None = None, **kw) -> DocumentResult:
    opts = opts or Options()
    return process_parsed(parse_pdf(pdf, force_ocr=opts.force_ocr), llm, opts, **kw)
