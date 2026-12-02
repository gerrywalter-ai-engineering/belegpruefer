"""Run an extractor over the dataset and write a JSON + Markdown report.

    python -m belegpruefer.evals.run --extractor dummy
    python -m belegpruefer.evals.run --extractor oracle
    python -m belegpruefer.evals.run --extractor llm --profile offline-small --limit 20
    python -m belegpruefer.evals.run --extractor llm --profile cloud --no-verifier   # ablation

Cloud runs are protected by the budget guard (see belegpruefer/budget.py).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from belegpruefer.budget import BudgetExceeded
from belegpruefer.evals.dataset import DEFAULT_DATA, Item, load
from belegpruefer.evals.generators import GroundTruth
from belegpruefer.evals.metrics import DocScore, aggregate, score
from belegpruefer.pipeline import rules
from belegpruefer.pipeline.extraction import prompt_hash
from belegpruefer.pipeline.run import Options, process_pdf
from belegpruefer.schemas import DocumentResult, Evidence, ExtractedField, FieldStatus, fields_for

RESULTS = Path(__file__).resolve().parent / "results"
TODAY = date(2026, 12, 1)  # fixed reference date so deadline findings are reproducible


def dummy(item: Item) -> DocumentResult:
    return DocumentResult(doc_type=item.gt.doc_type, fields=[])  # type: ignore[arg-type]


def oracle_fields(gt: GroundTruth) -> list[ExtractedField]:
    out = []
    for g in gt.fields:
        ev = [Evidence(page=g.page, bbox=tuple(b), quote=g.anchor) for b in g.bboxes[:1]]  # type: ignore[arg-type]
        out.append(ExtractedField(name=g.name, value=g.value, evidence=ev, confidence=1.0, status=FieldStatus.VERIFIED))
    names = {g.name for g in gt.fields}
    out += [ExtractedField(name=n) for n in fields_for(gt.doc_type) if n not in names]  # type: ignore[arg-type]
    return out


def oracle(item: Item, registry: rules.DuplicateRegistry) -> DocumentResult:
    """Ground truth as extraction + the real rule engine: checks the harness and the rules."""
    fields = oracle_fields(item.gt)
    res = DocumentResult(doc_type=item.gt.doc_type, fields=fields)  # type: ignore[arg-type]
    if item.gt.doc_type == "invoice":
        res.findings = rules.check_invoice(fields, registry=registry, doc_id=item.id)
    else:
        res.findings = rules.check_contract(fields, today=TODAY)
        res.risk_flags = rules.contract_risks(fields)
    return res


def _commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "nocommit"


def run(
    extractor: str, items: list[Item], *, profile: str = "cloud", opts: Options | None = None, progress: bool = True
) -> tuple[list[DocScore], dict[str, Any]]:
    registry = rules.DuplicateRegistry()
    llm = None
    if extractor == "llm":
        from belegpruefer.llm import GatewayLLM

        llm = GatewayLLM(profile)
    scores: list[DocScore] = []
    predictions: list[dict[str, Any]] = []
    errors: list[str] = []
    for n, item in enumerate(items, 1):
        try:
            if extractor == "dummy":
                res = dummy(item)
            elif extractor == "oracle":
                res = oracle(item, registry)
            else:
                assert llm is not None
                res = process_pdf(item.pdf, llm, opts or Options(today=TODAY), registry=registry, doc_id=item.id)
        except BudgetExceeded as e:
            errors.append(f"{item.id}: {e}")
            print(f"STOP: {e}", file=sys.stderr)
            break
        except Exception as e:  # keep going, count as empty result
            errors.append(f"{item.id}: {type(e).__name__}: {e}")
            res = dummy(item)
            res.fields = []
        s = score(item.gt, res)
        scores.append(s)
        predictions.append({"id": item.id, "result": res.model_dump(mode="json", exclude={"calls"})})
        if progress:
            print(
                f"[{n}/{len(items)}] {item.id} tp={s.tp} fp={s.fp} fn={s.fn} cost=${s.cost_usd:.5f} {s.latency_ms} ms",
                flush=True,
            )
    return scores, {"errors": errors, "predictions": predictions}


def report(name: str, scores: list[DocScore], meta: dict[str, Any]) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    agg = aggregate(scores)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    base = RESULTS / f"{stamp}_{meta['commit']}_{name}"
    payload = {
        "meta": meta,
        "metrics": agg,
        "predictions": meta.pop("predictions", []),
        "worst": [[s.id, s.fp + s.fn, s.misses[:6]] for s in sorted(scores, key=lambda s: -(s.fp + s.fn))[:15]],
    }
    base.with_suffix(".json").write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    a, i, c = agg["all"], agg["invoice"], agg["contract"]
    md = [
        f"# Eval run `{name}`",
        "",
        f"- extractor: `{meta['extractor']}`, profile: `{meta['profile']}`, "
        f"split: `{meta['split']}`, documents: {a['docs']}",
        f"- commit `{meta['commit']}`, prompts `{meta['prompt_hash']}`, options {meta['options']}",
        "",
        "| Metric | All | Invoices | Contracts |",
        "|---|---|---|---|",
    ]
    for k in (
        "field_f1",
        "field_precision",
        "field_recall",
        "evidence_precision",
        "hallucination_rate",
        "review_share",
        "classification_accuracy",
        "cost_usd_per_doc",
        "latency_ms_p95",
        "ece",
    ):
        md.append(f"| {k} | {a[k]} | {i[k]} | {c[k]} |")
    md += [
        f"| error_detection_recall | | {i['error_detection_recall']} | |",
        f"| risk_recall | | | {c['risk_recall']} |",
        f"| field_f1 digital / scanned invoices | | {agg['invoice_digital']['field_f1']} / {agg['invoice_scan']['field_f1']} | |",
        f"| false alarms (errors / risks) | | {i['error_false_alarms']} | {c['risk_false_alarms']} |",
        "",
        f"Total cost: ${a['cost_usd_total']}",
        "",
    ]
    if meta.get("errors"):
        md += ["## Errors", *[f"- {e}" for e in meta["errors"][:20]], ""]
    md += [
        "## Per-field F1",
        "",
        "| Field | F1 |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in agg["per_field_f1"].items()],
    ]
    base.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return base.with_suffix(".md")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", choices=["dummy", "oracle", "llm"], default="dummy")
    ap.add_argument("--profile", default="cloud")
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--kinds", default="invoice,contract")
    ap.add_argument("--variant", choices=["digital", "scan"])
    ap.add_argument("--no-verifier", action="store_true")
    ap.add_argument("--no-retry", action="store_true")
    ap.add_argument("--no-model-risks", action="store_true")
    ap.add_argument("--no-seller-check", action="store_true")
    ap.add_argument("--tau", type=float, default=0.7)
    ap.add_argument("--name", default="")
    a = ap.parse_args(argv)
    items = load(a.data, a.split, tuple(a.kinds.split(",")), a.limit, a.variant)
    if not items:
        sys.exit(f"no documents in {a.data} for split {a.split}; run: python -m belegpruefer.evals.dataset build")
    opts = Options(
        verifier=not a.no_verifier,
        retry=not a.no_retry,
        model_risks=not a.no_model_risks,
        seller_check=not a.no_seller_check,
        tau=a.tau,
        today=TODAY,
    )
    started = time.monotonic()
    scores, extra = run(a.extractor, items, profile=a.profile, opts=opts)
    meta = {
        "extractor": a.extractor,
        "profile": a.profile if a.extractor == "llm" else "-",
        "ocr_engine": __import__("belegpruefer.pipeline.parsing", fromlist=["x"]).ocr_engine_name(),
        "data": str(a.data),
        "split": a.split,
        "commit": _commit(),
        "prompt_hash": prompt_hash(),
        "seconds": round(time.monotonic() - started, 1),
        "options": {
            "verifier": opts.verifier,
            "retry": opts.retry,
            "model_risks": opts.model_risks,
            "seller_check": opts.seller_check,
            "tau": opts.tau,
        },
        **extra,
    }
    name = a.name or f"{a.extractor}_{a.profile if a.extractor == 'llm' else ''}_{a.split}".replace("__", "_")
    path = report(name, scores, meta)
    print(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
