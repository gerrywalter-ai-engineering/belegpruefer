"""Compare eval reports: one table and a cost x F1 plot.

python -m belegpruefer.evals.compare v1_cloud_dev v0_cloud_dev_no_verifier ... --out docs/results.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from belegpruefer.evals.run import RESULTS


def latest(name: str) -> dict:
    files = sorted(RESULTS.glob(f"*_{name}.json"))
    if not files:
        raise SystemExit(f"no report named {name}")
    return json.loads(files[-1].read_text(encoding="utf-8"))


def table(names: list[str]) -> tuple[str, list[tuple[str, float, float]]]:
    rows = [
        "| Run | Docs | Field-F1 inv. | Field-F1 con. | Evidence prec. | Hallucination | Error recall | "
        "Risk recall | Review share | Cost / doc | p95 latency |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    points = []
    for n in names:
        m = latest(n)["metrics"]
        a, i, c = m["all"], m["invoice"], m["contract"]
        rows.append(
            f"| `{n}` | {a['docs']} | {i['field_f1']:.3f} | {c['field_f1']:.3f} | {a['evidence_precision']:.3f} | "
            f"{a['hallucination_rate']:.3f} | {i['error_detection_recall']:.3f} | {c['risk_recall']:.3f} | "
            f"{a['review_share']:.3f} | ${a['cost_usd_per_doc']:.5f} | {a['latency_ms_p95'] / 1000:.1f} s |"
        )
        points.append((n, a["cost_usd_per_doc"], a["field_f1"]))
    return "\n".join(rows), points


def plot(points: list[tuple[str, float, float]], out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7, 4.4))
    markers = "osD^vPX*"
    for k, (name, cost, f1) in enumerate(points):
        ax.scatter(cost * 1000, f1, s=60, marker=markers[k % len(markers)], label=f"{name} (F1 {f1:.2f})")
    ax.legend(fontsize=7.5, loc="lower right", frameon=True)
    ax.set_xlabel("cost per document (USD x 1000; local models = 0)")
    ax.set_ylabel("field F1 (all documents)")
    ax.set_title("Belegprüfer: cost vs. quality")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out, dpi=130)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+")
    ap.add_argument("--plot", type=Path)
    a = ap.parse_args()
    md, points = table(a.names)
    print(md)
    if a.plot:
        plot(points, a.plot)
        print(f"\nplot: {a.plot}")


if __name__ == "__main__":
    main()
