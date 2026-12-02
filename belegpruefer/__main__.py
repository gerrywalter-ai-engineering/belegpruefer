"""Check one PDF from the command line.

python -m belegpruefer invoice.pdf                     # profile from LLM_PROFILE (default offline-small)
python -m belegpruefer contract.pdf --profile cloud --json
"""

from __future__ import annotations

import argparse
import os

from belegpruefer.llm import GatewayLLM
from belegpruefer.pipeline.run import Options, process_pdf


def main() -> None:
    ap = argparse.ArgumentParser(prog="belegpruefer")
    ap.add_argument("pdf")
    ap.add_argument("--profile", default=os.environ.get("LLM_PROFILE", "offline-small"))
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    a = ap.parse_args()
    res = process_pdf(a.pdf, GatewayLLM(a.profile), Options())
    if a.json:
        print(res.model_dump_json(indent=1))
        return
    print(f"{a.pdf}: {res.doc_type} · {res.latency_ms / 1000:.1f} s · ${res.cost_usd:.4f}\n")
    for f in res.fields:
        where = f"p.{f.evidence[0].page}" if f.evidence else ""
        print(f"  {f.status.value:<10} {f.name:<24} {f.value or '-':<40} {where}")
    for finding in res.findings:
        print(f"  [{finding.severity}] {finding.code}: {finding.message}")
    for r in res.risk_flags:
        print(f"  [risk] {r.code}: {r.message}")


if __name__ == "__main__":
    main()
