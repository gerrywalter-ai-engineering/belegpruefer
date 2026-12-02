"""Re-score a stored eval run after changing the deterministic parts (seller check, address check,
region detection, rules) without calling a model again: the stored model fields are replayed
through the current code. Costs nothing.

    python -m belegpruefer.evals.replay belegpruefer/evals/results/<run>.json --data data_en
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from belegpruefer.evals.dataset import load
from belegpruefer.evals.metrics import aggregate, score
from belegpruefer.pipeline import roles, rules
from belegpruefer.pipeline.parsing import parse_pdf
from belegpruefer.pipeline.run import RISK_FIELD, risk_plausible
from belegpruefer.schemas import DocumentResult

TODAY = date(2026, 12, 1)


def replay(report: Path, data: Path) -> dict:
    run = json.loads(report.read_text(encoding="utf-8"))
    items = {i.id: i for i in load(data, "all", ("invoice", "contract"))}
    registry = rules.DuplicateRegistry()
    scores = []
    for p in run["predictions"]:
        item = items[p["id"]]
        res = DocumentResult.model_validate(p["result"])
        if not res.fields:
            pass  # the pipeline returned early (unknown type or empty document): nothing to replay
        elif res.doc_type == "invoice":
            doc = parse_pdf(item.pdf)
            roles.fix_roles(doc, res.fields)
            roles.fix_recipient_address(doc, res.fields)
            region = rules.detect_region(res.fields, doc.text())
            res.region = region
            res.findings = rules.check_invoice(res.fields, registry=registry, doc_id=item.id, region=region)
        elif res.doc_type == "contract":
            res.findings = rules.check_contract(res.fields, today=TODAY)
            flags = rules.contract_risks(res.fields)
            have, judged = {f.code for f in flags}, {f.name for f in res.fields if f.shown}
            flags += [
                f
                for f in res.risk_flags
                if f.source == "model"
                and f.code not in have
                and RISK_FIELD.get(f.code) not in judged
                and risk_plausible(f)
            ]
            res.risk_flags = flags
        scores.append(score(item.gt, res))
    return aggregate(scores)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("report", type=Path)
    ap.add_argument("--data", type=Path, required=True)
    a = ap.parse_args()
    m = replay(a.report, a.data)
    keys = ("field_f1", "field_precision", "evidence_precision", "hallucination_rate")
    for part in ("invoice", "contract"):
        if m[part]["docs"]:
            extra = (
                ("error_detection_recall", "error_false_alarms")
                if part == "invoice"
                else ("risk_recall", "risk_false_alarms")
            )
            print(part, {k: m[part][k] for k in (*keys, *extra)})
    print("per field", m["per_field_f1"])


if __name__ == "__main__":
    main()
