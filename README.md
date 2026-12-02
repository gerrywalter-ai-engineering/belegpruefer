# Belegprüfer: an AI agent that audits invoices and contracts with proof

**Belegprüfer is a document agent for small businesses, freelancers and tax offices.** You upload
invoices or contracts as PDFs; the agent extracts every relevant field, checks it, flags risks, and
shows for **every single claim the exact place in the PDF** it came from (page, highlighted box,
verbatim quote). A claim without valid proof is rejected, not shown.

Generic "chat with your PDF" tools give plausible answers that nobody can verify. In accounting and
contract review, an answer without evidence is worthless. That is the gap this agent closes.

## Results (held-out test split, run once)

61 documents never used during development (40 invoices incl. scans, 21 contracts), profile `cloud`
(`gpt-4o-mini`), all reports in [`belegpruefer/evals/results/`](belegpruefer/evals/results/).

| Metric | Target (spec) | Result |
| --- | --- | --- |
| Field F1, invoices | ≥ 0.90 | **0.928** (digital 0.944 · scanned 0.831) |
| Field F1, contracts | ≥ 0.80 | **0.980** |
| Evidence precision (correct field points to the right place) | ≥ 0.95 | **0.999** |
| Hallucination rate (shown field not supported by the document) | ≤ 1 % | 2.7 % ✗ – see error analysis |
| Error-detection recall (injected invoice errors found) | ≥ 0.95 | **0.962**, 0 false alarms |
| Contract risk recall | – | **1.0**, 0 false alarms |
| Cost per invoice | < 0.02 USD | **0.00055 USD** |
| Latency p95 | < 15 s | invoices 10.0 s · contracts 20.9 s ✗ (extra risk call) |

The held-out run used v2. The seller and address checks added afterwards (v4) were measured on the
dev split and on real invoices only, so the test split stays untouched.

### Real invoices (v4)

41 distinct real ZUGFeRD / Factur-X invoices from the public
[ZUGFeRD corpus](https://github.com/ZUGFeRD/corpus) (Apache-2.0), produced by ten different
invoicing tools. Ground truth comes from the structured invoice embedded in each PDF: a field is
scored only if its XML value is also printed on the page (586 fields). Build it with
`python -m belegpruefer.evals.real_invoices`.

| Metric | Result |
| --- | --- |
| Field F1 | **0.920** (precision 0.94 · recall 0.90) |
| Invoice number / invoice date | 0.986 / 0.985 |
| Seller / recipient name | 0.937 / 0.937 |
| Net / VAT / gross total | 0.917 / 0.904 / 0.849 |
| Evidence precision | **0.950** |
| Hallucination rate | 2.4 % |
| Cost per invoice | 0.00075 USD · p95 latency 13.3 s |

The real invoices also showed where the rule engine was too strict: on correct invoices it reported
143 problems. Invoices with several VAT rates have no single rate, the service date is often left
out when it equals the invoice date, and VAT IDs from countries the rules did not know were called
invalid. After the fixes, 25 findings remain on the correct invoices, mostly the made-up IBANs of
sample invoices (correctly reported) and missing service dates (now a warning).

### Offline with a small local model

`qwen2.5:1.5b` via Ollama on a laptop CPU (i7-1165G7), 6 dev invoices, nothing leaves the machine:

| | With verifier + retry | Without verifier |
| --- | --- | --- |
| Precision (shown values that are correct) | **0.81** | 0.72 |
| Evidence precision (correct value points to the right place) | **0.96** | 0.71 |
| Recall | 0.50 | **0.68** |
| Field F1 | 0.61 | **0.70** |
| Hallucination rate | 17.7 % | 18.8 % |
| p95 latency | 127 s | 59 s |

With a weak model the verifier does what it is built for: what is shown can be trusted and points
to the right place. The price is recall, because the small model often cites the right value with a
sloppy quote and the claim is rejected (38 rejected claims on 6 invoices). It does not lower the
hallucination rate much, because the small model mostly takes real values from the wrong place.
`qwen2.5:3b` on this CPU took up to 11 minutes per invoice, so larger offline runs go to a free
Kaggle GPU with the [notebook](notebooks/kaggle/belegpruefer_offline_eval.ipynb):

| `qwen2.5:7b` via Ollama on a Kaggle T4, 40 dev documents (digital only, no OCR on Kaggle) | Result |
| --- | --- |
| Field F1 invoices / contracts | 0.868 / **0.980** |
| Precision · evidence precision | 0.95 · **0.97** |
| Error-detection recall · contract risk recall | 0.91 · **1.0** |
| Hallucination rate | 4.0 % |
| Cost · p95 latency | 0 USD · 145 s (invoices) to 188 s (contracts) |

A 7B model on a free GPU gets contracts as right as `gpt-4o-mini` and invoices within 9 points of
it, with nothing leaving the machine. It is slow and its invoice recall is lower, which is where the
cloud model still wins.

### Experiments (dev split)

| Run | Docs | F1 invoices | F1 contracts | Evidence prec. | Hallucination | Error recall | Cost / doc | p95 |
|---|---|---|---|---|---|---|---|---|
| v1: first full pipeline | 139 | 0.870 | 0.882 | 0.956 | 4.2 % | 0.953 | $0.00062 | 14.9 s |
| v2: field guide + risk gating | 139 | 0.927 | 0.985 | 0.989 | 2.8 % | 0.953 | $0.00065 | 17.1 s |
| v2 without verifier and retry | 139 | 0.929 | 1.000 | 0.990 | 2.6 % | 0.953 | $0.00052 | 9.4 s |
| v2, 40-doc subset | 40 | 0.908 | 0.977 | 0.988 | 4.1 % | 1.000 | $0.00067 | 16.3 s |
| v2 without retry, same 40 | 40 | 0.907 | 0.977 | 0.986 | 4.7 % | 1.000 | $0.00057 | 9.9 s |
| `gpt-4.1-mini`, same 40 | 40 | **0.983** | 1.000 | 0.986 | **0.6 %** | 1.000 | $0.00216 | 36.9 s |
| v3: + seller check | 139 | 0.952 | 0.985 | 0.990 | **1.0 %** | 0.969 | $0.00065 | 18.6 s |
| v4: + recipient address check | 139 | **0.955** | 0.985 | 0.990 | 1.2 % | 0.969 | $0.00065 | 17.5 s |

![cost vs. quality](docs/cost-vs-quality.png)

**What the numbers say**

- **v1 → v2:** clearer field descriptions (who is the seller, names without address) and a rule that
  a model-proposed risk only counts where the rules could not judge the clause: contract F1
  0.88 → 0.99, risk false alarms 36 → 2, calibration error (ECE) 0.048 → 0.030.
- **The verifier does not pay off with `gpt-4o-mini` on clean synthetic documents.** The model hardly
  invents values here; with and without the verifier the hallucination rate is the same. What it
  does change is calibration (ECE 0.17 without vs. 0.03 with), because unproven claims are marked
  instead of shown with full confidence. Its real job is the weak-model case below.
- **The retry** fixes little on this data (4.7 % → 4.1 % hallucination on 40 docs) and adds latency.
- **`gpt-4.1-mini`** solves almost all remaining errors at 3× the cost, still 10× under the cost target.

**Error analysis and fixes.** After v2 nearly all remaining invoice errors were one pattern:
**seller and recipient swapped** when the seller is a short name ("Werner") and the recipient a
"GmbH". These are real values from the wrong place, so a grounding check cannot catch them.

- **v3, seller check (deterministic):** the seller is the company named next to the VAT ID, tax
  number or bank details. On ground truth it repairs 148 of 150 deliberately swapped invoices and
  swaps one correct invoice by mistake. Dev hallucination rate 2.8 % → 1.0 %, seller name F1
  0.76 → 0.98, invoice F1 0.927 → 0.952.
- **v4, recipient address check:** the model often took the seller's footer address as the
  recipient address. The window address (DIN 5008) sits right under the recipient name, so that
  address replaces a seller address or fills a missing one; a different plausible address (e.g. a
  delivery address) is kept. It never changed a correct address on synthetic or real data.
  Recipient address F1 0.57 → 0.69.
- Scans lose about 11 points of F1, mainly because OCR drops spaces and diacritics in names.

## What the agent does

| You upload | Belegprüfer returns |
| --- | --- |
| Incoming invoices | Which ones miss mandatory details (§14 German VAT Act), where VAT or totals are wrong, which IBANs fail the checksum, which invoices are duplicates |
| A SaaS or service contract | Notice period, automatic renewal, next cancellation deadline, liability cap, price-adjustment clause, data-processing agreement: each with a click to the original sentence |
| Unclear scans | Text via OCR; fields the agent cannot prove or is unsure about go to a review queue |

## How it works

```text
PDF ─► parse     text layer (PyMuPDF) or OCR (RapidOCR): numbered blocks with page + bounding box
    ─► classify  invoice | contract | unknown (keyword heuristic, model only when unsure)
    ─► extract   structured output; the model cites block IDs and a quote, never coordinates
    ─► verify    the quote must occur in the cited blocks AND support the value, else: rejected
                 → one retry with concrete feedback ("quote not found in blocks [12]")
    ─► rules     deterministic: totals, VAT, mandatory fields, VAT ID, IBAN mod 97, duplicates, deadlines
    ─► risks     from verified clauses (rules) + model proposals that come with a verified quote
    ─► result    fields with status, confidence and evidence; review queue below the threshold
```

**Key design decision:** the model returns *block IDs and quotes*, the parser owns the coordinates.
That makes every claim checkable by code instead of by trust, independent of how good the model is.

## A result

```json
{
  "name": "notice_period",
  "value": "3 months",
  "evidence": [{ "page": 2, "bbox": [50.0, 412.3, 545.3, 438.1], "quote": "Either party may terminate this Agreement with three (3) months' notice to the end of the current term." }],
  "confidence": 0.95,
  "status": "verified"
}
```

Field states: `verified`, `unverified` (goes to the review queue), `missing`, `rejected` (the model
claimed something the document does not prove).

## Quickstart

```bash
uv sync --extra ocr
python -m belegpruefer.evals.dataset build          # 150 invoices + 50 contracts in data/
python -m belegpruefer data/inv-0001.pdf            # one document, local model (Ollama)
```

**Web UI and API**

```bash
LLM_PROFILE=offline-small uvicorn belegpruefer.app.api:app --port 8820     # http://127.0.0.1:8820
```

Upload a PDF, click any field to see where it is in the document, correct uncertain fields in the
review queue, watch cost and latency on the metrics page. Endpoints: `POST /documents`,
`GET /documents/{id}`, `GET /documents/{id}/pdf`, `GET /review-queue`,
`POST /fields/{doc_id}:{index}/correction`, `GET /metrics`, `GET /health`.

**Docker**

```bash
docker compose -f infra/docker-compose.yml --profile offline up   # Ollama, no internet route, no API key
OPENAI_API_KEY=... docker compose -f infra/docker-compose.yml --profile cloud up
```

### Model profiles

| Profile | Models | Use |
| --- | --- | --- |
| `cloud` | OpenAI `gpt-4o-mini` → OpenRouter (OpenAI upstream only) | default online |
| `cloud-large` | `gpt-4.1-mini` for extraction | comparison |
| `offline` | Ollama `qwen2.5:3b` → `qwen2.5:1.5b` → lizard-llm | confidential documents, nothing leaves the machine |
| `offline-small` | Ollama `qwen2.5:1.5b` | laptops, CI |
| `kaggle` | Qwen2.5-7B on a free Kaggle GPU (vLLM) | larger offline runs |

All calls go through [`llm_gateway`](https://github.com/gerrywalter-ai-engineering/ticketpilot-ai-support-agent)
(roles, fallback chains, retries, circuit breaker). An offline profile refuses to start if any cloud
provider is in a chain, and a test runs the whole pipeline with every non-loopback connection blocked.

### Cost control

Every cloud call is checked **before** it is sent: the worst case (all input tokens plus the maximum
output, times two for a repair round) must fit under the cap, otherwise it is refused. Actual costs
go to a small ledger that holds across processes. Default cap: `BELEGPRUEFER_BUDGET_USD=0.90`.

## Evaluation

```bash
python -m belegpruefer.evals.run --extractor oracle                         # harness check: must be 1.0
python -m belegpruefer.evals.run --extractor llm --profile offline-small --limit 20
python -m belegpruefer.evals.run --extractor llm --profile cloud            # dev split, ~0.09 USD
python -m belegpruefer.evals.run --extractor llm --profile cloud --no-verifier --no-retry   # ablation
python -m belegpruefer.evals.compare v2_cloud_dev v0_cloud_dev_no_verifier --plot docs/pareto.png
```

The dataset is synthetic and deterministic (seed 42): five invoice layouts with German labels, 21 of
150 invoices as rotated, noisy, image-only scans; 50 SaaS contracts with shuffled clauses. Ground
truth, including the evidence boxes, is written while the documents are generated. Injected invoice
errors: totals mismatch, VAT mismatch, invalid VAT rate, missing VAT ID, missing service date,
invalid IBAN, duplicate invoice. The 70 / 30 split is frozen with its hash; the test split was used
once, for the final run. A [Kaggle notebook](notebooks/kaggle/belegpruefer_offline_eval.ipynb) runs
the offline profile with a 7B model on a free GPU.

## Tests

```bash
uv run pytest            # 97 tests: rules (100 % branch coverage, enforced in CI), grounding,
                         # pipeline, API, generators, offline guarantee with blocked network
uv run ruff check . && uv run mypy
```

## Repository

```text
belegpruefer/
  pipeline/    parsing, extraction (prompts, map-reduce, retry), grounding, rules, run
  evals/       generators, dataset, metrics, run, compare, results/ (all reports)
  app/         FastAPI, SQLite store, web UI
  prompts/     versioned prompts (their hash is stored in every report)
  config/      models.yaml: providers, models, prices, profiles
  budget.py    hard cost cap · llm.py: gateway wrapper · schemas.py · normalize.py
tests/         unit, pipeline, API, offline guarantee
infra/         Dockerfile, docker-compose.yml (cloud / offline)
notebooks/     Kaggle notebook for offline runs on a GPU
docs/          spec.md, phase-plan.md
```

## Status

Built along the [phase plan](docs/phase-plan.md): data and harness, baseline, grounding and rules,
experiments, API and UI are done; real invoices are in the eval set. Open: real contracts, OpenRouter chaos test
(needs a key), threshold sweep, public live demo.

## License

Apache License 2.0, see [LICENSE](LICENSE). Built by Gerry Walter as an open-source project.
