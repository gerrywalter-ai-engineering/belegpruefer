"""Metrics from spec §7.2, computed per document and aggregated per run.

Field-F1           shown fields whose value matches the ground truth
Evidence precision correct fields whose evidence box overlaps the ground-truth location
Hallucination rate shown fields the document does not support (invented field, or wrong value
                   taken from a place where the true value is not)
Error recall       injected invoice errors that the rule engine reported
Risk recall        placed contract risks that were flagged
Calibration (ECE)  confidence of shown fields vs. their correctness
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from belegpruefer.evals.generators import GroundTruth, GTField
from belegpruefer.normalize import values_match
from belegpruefer.schemas import DocumentResult, Evidence, ExtractedField

# Findings the generator can inject; other finding codes are not counted as false alarms of
# injected errors, but they are reported.
INJECTABLE = {
    "totals_mismatch",
    "vat_mismatch",
    "invalid_vat_rate",
    "missing_vat_id",
    "missing_service_date",
    "invalid_iban",
    "duplicate_invoice",
}
RISKS = {"auto_renewal_over_12_months", "unilateral_price_adjustment", "liability_capped_to_fees", "missing_dpa"}


def _overlap(ev: Evidence, gt: GTField, tol: float = 2.0) -> bool:
    if ev.page != gt.page:
        return False
    x0, y0, x1, y1 = ev.bbox
    for gx0, gy0, gx1, gy1 in gt.bboxes:
        if x0 - tol < gx1 and gx0 < x1 + tol and y0 - tol < gy1 and gy0 < y1 + tol:
            return True
    return False


@dataclass
class DocScore:
    id: str
    doc_type: str
    variant: str = "digital"
    tp: int = 0
    fp: int = 0
    fn: int = 0
    evidence_ok: int = 0
    shown: int = 0
    hallucinated: int = 0
    rejected: int = 0
    errors_expected: int = 0
    errors_found: int = 0
    error_false_alarms: int = 0
    risks_expected: int = 0
    risks_found: int = 0
    risk_false_alarms: int = 0
    classified_ok: bool = True
    review: int = 0  # shown but unverified (review queue)
    cost_usd: float = 0.0
    latency_ms: int = 0
    conf_correct: list[tuple[float, bool]] = field(default_factory=list)
    per_field: dict[str, list[int]] = field(default_factory=dict)  # name -> [tp, fp, fn]
    misses: list[str] = field(default_factory=list)


def score(gt: GroundTruth, res: DocumentResult) -> DocScore:
    s = DocScore(
        gt.id,
        gt.doc_type,
        variant=gt.variant,
        classified_ok=res.doc_type == gt.doc_type,
        cost_usd=res.cost_usd,
        latency_ms=res.latency_ms,
    )
    shown: list[ExtractedField] = [f for f in res.fields if f.shown] if s.classified_ok else []
    if gt.meta.get("partial"):
        # Partial ground truth (real documents): only fields the ground truth knows are scored.
        known = {g.name for g in gt.fields}
        shown = [f for f in shown if f.name in known]
    s.rejected = sum(1 for f in res.fields if f.status == "rejected")
    s.review = sum(1 for f in shown if f.status == "unverified")
    unmatched_gt = list(gt.fields)
    for f in shown:
        s.shown += 1
        pf = s.per_field.setdefault(f.name, [0, 0, 0])
        match = next((g for g in unmatched_gt if g.name == f.name and values_match(f.name, f.value, g.value)), None)
        if match:
            unmatched_gt.remove(match)
            s.tp += 1
            pf[0] += 1
            if any(_overlap(ev, match) for ev in f.evidence):
                s.evidence_ok += 1
            s.conf_correct.append((f.confidence, True))
            continue
        s.fp += 1
        pf[1] += 1
        s.conf_correct.append((f.confidence, False))
        same_field = [g for g in gt.fields if g.name == f.name]
        if not same_field or not any(_overlap(ev, g) for ev in f.evidence for g in same_field):
            s.hallucinated += 1
        s.misses.append(f"FP {f.name}={f.value!r}")
    for g in unmatched_gt:
        s.fn += 1
        s.per_field.setdefault(g.name, [0, 0, 0])[2] += 1
        s.misses.append(f"FN {g.name}={g.value!r}")
    found = {f.code for f in res.findings}
    if gt.doc_type == "invoice":
        s.errors_expected = len(gt.errors)
        s.errors_found = len(set(gt.errors) & found)
        s.error_false_alarms = len((found & INJECTABLE) - set(gt.errors))
    else:
        flagged = {r.code for r in res.risk_flags} if s.classified_ok else set()
        s.risks_expected = len(gt.risks)
        s.risks_found = len(set(gt.risks) & flagged)
        # Real contracts only label some risks; flags of other kinds are neither hits nor false alarms.
        pool = set(gt.meta.get("risks_scored") or RISKS)
        s.risk_false_alarms = len((flagged & pool) - set(gt.risks))
    return s


def _div(a: float, b: float) -> float:
    return a / b if b else 0.0


def ece(pairs: list[tuple[float, bool]], bins: int = 5) -> float:
    if not pairs:
        return 0.0
    total = 0.0
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        b = [(c, ok) for c, ok in pairs if lo <= c < hi or (i == bins - 1 and c == 1.0)]
        if b:
            total += len(b) / len(pairs) * abs(statistics.mean(c for c, _ in b) - statistics.mean(ok for _, ok in b))
    return total


def aggregate(scores: list[DocScore]) -> dict:
    def block(sel: list[DocScore]) -> dict:
        tp, fp, fn = (sum(getattr(s, k) for s in sel) for k in ("tp", "fp", "fn"))
        p, r = _div(tp, tp + fp), _div(tp, tp + fn)
        lat = sorted(s.latency_ms for s in sel) or [0]
        return {
            "docs": len(sel),
            "field_precision": round(p, 4),
            "field_recall": round(r, 4),
            "field_f1": round(_div(2 * p * r, p + r), 4),
            "evidence_precision": round(_div(sum(s.evidence_ok for s in sel), tp), 4),
            "hallucination_rate": round(_div(sum(s.hallucinated for s in sel), sum(s.shown for s in sel)), 4),
            "review_share": round(_div(sum(s.review for s in sel), sum(s.shown for s in sel)), 4),
            "rejected_claims": sum(s.rejected for s in sel),
            "classification_accuracy": round(_div(sum(s.classified_ok for s in sel), len(sel)), 4),
            "cost_usd_total": round(sum(s.cost_usd for s in sel), 5),
            "cost_usd_per_doc": round(_div(sum(s.cost_usd for s in sel), len(sel)), 6),
            "latency_ms_p50": lat[len(lat) // 2],
            "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))],
            "ece": round(ece([pc for s in sel for pc in s.conf_correct]), 4),
        }

    inv = [s for s in scores if s.doc_type == "invoice"]
    con = [s for s in scores if s.doc_type == "contract"]
    out = {
        "all": block(scores),
        "invoice": block(inv),
        "contract": block(con),
        "invoice_digital": block([s for s in inv if s.variant == "digital"]),
        "invoice_scan": block([s for s in inv if s.variant == "scan"]),
    }
    out["invoice"]["error_detection_recall"] = round(
        _div(sum(s.errors_found for s in inv), sum(s.errors_expected for s in inv)), 4
    )
    out["invoice"]["error_false_alarms"] = sum(s.error_false_alarms for s in inv)
    out["contract"]["risk_recall"] = round(_div(sum(s.risks_found for s in con), sum(s.risks_expected for s in con)), 4)
    out["contract"]["risk_false_alarms"] = sum(s.risk_false_alarms for s in con)
    per_field: dict[str, list[int]] = {}
    for s in scores:
        for name, (a, b, c) in s.per_field.items():
            acc = per_field.setdefault(name, [0, 0, 0])
            acc[0] += a
            acc[1] += b
            acc[2] += c
    out["per_field_f1"] = {k: round(_div(2 * v[0], 2 * v[0] + v[1] + v[2]), 3) for k, v in sorted(per_field.items())}
    return out
