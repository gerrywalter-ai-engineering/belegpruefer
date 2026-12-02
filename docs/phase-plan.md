# Phase plan: Belegprüfer

> Principle: **eval first.** Be able to measure before optimising. Reference: [spec.md](spec.md).
> Status as of 2026-12-02. ✅ done · 🟡 partly done · ⬜ open

| Phase | Result | Gate | Status |
|---|---|---|---|
| 0 – Setup & gateway | package, CI, `llm_gateway` from TicketPilot as a dependency, profiles `cloud` / `offline` / `kaggle` | offline profile refuses cloud providers; tests green | ✅ |
| 1 – Data & eval harness | 200 synthetic documents with ground truth, frozen split, harness with all spec metrics | `--extractor dummy` produces a report; oracle scores 1.0 | ✅ |
| 2 – Baseline pipeline | parsing → classification → extraction → JSON | baseline v0 in `belegpruefer/evals/results/` | ✅ |
| 3 – Grounding & rules | verifier, one retry, rule engine (100 % branch coverage), risk flags, confidence | hallucination rate measurably lower than v0 | ✅ |
| 4 – Experiments | verifier / retry ablations, model comparison, digital vs. scan | targets from spec §7.2 on dev, or documented why not | 🟡 |
| 5 – Product & operations | API, web UI with highlights, review queue, metrics, Docker Compose, retention job | runs locally with `docker compose` / `uvicorn` | 🟡 (no public live demo) |
| 6 – Wrap-up | held-out test run, README with results | definition of done | 🟡 |

## Phase 0 – Setup ✅
- Package `belegpruefer/` with `pipeline/`, `evals/`, `app/`, `prompts/`, `config/`; tooling: uv, ruff, mypy, pytest.
- `llm_gateway` is installed from the TicketPilot repository (not copied); roles `classify`, `extract`,
  `risk_flags` per profile in `belegpruefer/config/models.yaml`.
- Offline guarantee: `check_offline` at start-up and a test that runs the whole pipeline with every
  non-loopback connection blocked.
- GitHub Actions: lint, types, tests with enforced 100 % branch coverage of the rule engine, harness
  gate on a small dataset, and the real agent with a local model on the CPU runner.
- Deviation: SQLite + file system instead of Postgres + MinIO (one instance does not need more).

## Phase 1 – Data & eval harness ✅
- Invoice generator: five layouts, German labels, faker data, injected errors with labels,
  scan augmentation (rotation, noise, blur, JPEG, no text layer).
- Contract generator: SaaS agreements with shuffled clauses and placed risks.
- Ground truth, including evidence boxes, is written during generation (no manual annotation).
- Frozen split: 70 / 30, test IDs and their sha256 in `belegpruefer/evals/datasets/split.json`.
- Harness: field F1, evidence precision, hallucination rate, error-detection recall, risk recall,
  ECE, review share, cost, latency; JSON + Markdown reports with commit and prompt hash.
- Gate met: dummy = 0.0, oracle = 1.0 on every metric.
- Real invoices: 41 distinct ZUGFeRD / Factur-X invoices with ground truth from the embedded XML (`evals/real_invoices.py`). Open: real contracts (e.g. CUAD).

## Phase 2 – Baseline pipeline ✅
- Parsing with PyMuPDF (lines, table rows joined), OCR fallback with RapidOCR (docTR replaced: lighter, CPU only).
- Classification: keyword heuristic, model when unsure.
- Extraction: numbered blocks in, `{field, value, block_ids, quote}` out, structured output;
  map-reduce for small context windows.
- Baseline v0 (no verifier, no retry) recorded.

## Phase 3 – Grounding & rules ✅
- Verifier: quote fuzzy ≥ 90 in the cited blocks, value must be supported by the quote (dates,
  amounts, durations parsed), boxes from the parser; relocation with lower confidence.
- One retry with concrete feedback for rejected claims.
- Rule engine: totals, VAT, mandatory details, VAT ID format, IBAN mod 97, duplicates, deadlines.
- Risk flags: rules on verified clauses; model proposals need a verified quote and only count where
  the rules could not judge the clause.
- Confidence: grounding score, relocation penalty, rule consistency, threshold τ.

## Phase 4 – Experiments 🟡
- Done: verifier ablation (cloud and local), retry ablation, gpt-4o-mini vs. gpt-4.1-mini, local Qwen 2.5 1.5B,
  digital vs. scanned invoices. Results: see the README.
- Open: chaos test with OpenRouter fallback (needs an OpenRouter key), τ sweep, self-consistency,
  (a 7B offline run on a Kaggle GPU is done: invoice F1 0.87, contract F1 0.98).

## Phase 5 – Product & operations 🟡
- Done: FastAPI with the endpoints from spec §8, web UI (upload, document view with highlight boxes
  per field, checks, risks, review queue with corrections, metrics), cloud warning in the UI, upload
  size and rate limits, idempotent processing by file hash, retention job, Docker Compose with
  `cloud` and `offline` profiles (offline app container without internet route).
- Open: public live demo.

## Phase 6 – Wrap-up 🟡
- Done: one held-out test run, README with results and error analysis.
- Open: blog post, 2-minute demo video.
