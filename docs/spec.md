# Spec: Belegprüfer – invoice and contract analysis with verifiable claims

> Status: v1 implemented (see [phase-plan.md](phase-plan.md) for what was built and what is open).
> Second project after [TicketPilot](https://github.com/gerrywalter-ai-engineering/ticketpilot-ai-support-agent);
> the LLM gateway, the eval approach and the repository layout come from there.

## 1. Problem

Small businesses, freelancers and tax offices check invoices and contracts by hand:

- Incoming invoices: mandatory details under §14 of the German VAT Act are missing, VAT is calculated
  wrongly, the same invoice arrives twice.
- Supplier and SaaS contracts: notice periods, automatic renewals, liability caps and price-adjustment
  clauses are overlooked.

Generic "chat with your PDF" tools give plausible but **unverifiable** answers. In accounting and
contract review, a statement without evidence is worthless.

## 2. Goal and non-goals

**Goal:** a system that extracts structured fields and risk flags from PDFs, where **every statement
points to a verified place in the document (page + bounding box)**, and whose quality is measurable
with its own eval set.

**Models:** online only OpenAI models with your own API key, OpenRouter (OpenAI upstream only) as
fallback. Fully offline with Ollama and lizard-llm, so confidential documents never leave the machine.

**Non-goals (v1):** no legal advice, no automatic booking into accounting software, no languages
beyond German and English, no multi-tenant SaaS with billing.

## 3. Users and core stories

| Persona | Story |
|---|---|
| Bookkeeper at an SME | I upload 30 invoices and immediately see which ones miss mandatory details or are arithmetically wrong. |
| Founder | I upload a SaaS contract and see the notice period, auto-renewal and next deadline, with a click to the original clause. |
| Reviewer | I only get the uncertain fields to check and correct them with one click. |

## 4. Scope

### 4.1 Document types (v1)
1. **Invoice** (German, digital and scanned)
2. **Service / SaaS contract** (English in the synthetic set; German works with the same pipeline)

### 4.2 Extraction schemas

**Invoice** (mandatory details following §14 (4) UStG): `invoice_number, invoice_date, service_date,
issuer_name, issuer_address, issuer_vat_id | issuer_tax_number, recipient_name, recipient_address,
line_item_net (repeatable), net_total, vat_rate, vat_amount, gross_total, currency, payment_terms, iban`

**Contract:** `party (repeatable), contract_start, term, minimum_term, notice_period, auto_renewal,
renewal_period, price_amount, price_interval, price_adjustment_clause, liability_cap, jurisdiction,
dpa_present`

Every field has the form:
```json
{"name": "...", "value": "...", "evidence": [{"page": 2, "bbox": [x0, y0, x1, y1], "quote": "exact text"}],
 "confidence": 0.0, "status": "verified | unverified | missing | rejected"}
```

### 4.3 Deterministic checks (no LLM)
- Arithmetic: Σ line items = net; net × VAT rate = VAT amount; net + VAT = gross (tolerance 0.01 / 0.02).
- Mandatory details complete; VAT rate one of 0 / 7 / 19 %.
- VAT ID format (regex per country), IBAN checksum (mod 97).
- Duplicates (issuer + invoice number + gross total), also across restarts.
- Contract: next cancellation deadline, including automatic renewals.

### 4.4 Risk flags (rules + LLM)
`auto_renewal_over_12_months`, `unilateral_price_adjustment`, `liability_capped_to_fees`, `missing_dpa`.
Every model-proposed flag needs a verified quote, otherwise it is dropped.

### 4.5 Review queue
Fields with `confidence < τ` or `status ∈ {unverified, rejected}` land in a queue. Corrections are
stored and can be marked for the eval set.

## 5. Architecture

```
upload ─► parse         PDF → blocks {id, page, bbox, text}; text layer (PyMuPDF), OCR fallback (RapidOCR)
       ─► classify      keyword heuristic, model (role classify) when unsure
       ─► extract       structured output; the model cites block IDs + quote, never coordinates
                        (role extract; map-reduce for small context windows)
       ─► verify        quote must occur (fuzzy ≥ 90) in the cited blocks and support the value;
                        otherwise rejected → one retry with concrete feedback
       ─► rules         arithmetic, mandatory details, VAT ID, IBAN, duplicates, deadlines
       ─► risks         rule-based from verified clauses + model proposals with verified quotes
       ─► confidence    grounding score, rule consistency, threshold τ → review queue
       ─► API + UI      result, page images with highlights, review queue, metrics
```

**Key design decision:** the LLM returns **block IDs + quote**, never coordinates. Boxes always come
from the parser, which makes grounding deterministically checkable.

## 6. Tech stack

| Layer | Choice (v1) | Note |
|---|---|---|
| Backend | Python 3.11, FastAPI | |
| Parsing | PyMuPDF (text layer), RapidOCR (scans, optional extra) | docTR was planned; RapidOCR is lighter and runs on CPU |
| LLM gateway | `llm_gateway` from TicketPilot (dependency, not a copy) | roles, profiles, fallback chains, offline guarantee |
| LLM online | OpenAI `gpt-4o-mini` (default), `gpt-4.1-mini` (comparison), OpenRouter fallback | model IDs only in `belegpruefer/config/models.yaml` |
| LLM offline | Ollama (`qwen2.5:1.5b`, `qwen2.5:3b`, `qwen2.5:7b` on Kaggle), lizard-llm | |
| Schemas | Pydantic v2 | JSON schema for structured output |
| Storage | SQLite + file system | Postgres / MinIO were planned; SQLite is enough for one instance |
| Frontend | server-rendered HTML, page images with highlight boxes | no build step |
| Observability | call records per document (model, tokens, cost, latency, fallback), `/metrics` | Langfuse via the gateway's OTel spans is possible but not required |
| Cost control | hard budget guard (worst case checked before every cloud call) | default cap 0.90 USD |
| Eval | own harness, reports in `belegpruefer/evals/results/` | CI: harness gate + offline agent |
| Deploy | Docker Compose (`cloud` and `offline` profiles) | |

### 6.1 Roles per profile

| Role | `cloud` | `offline` | `kaggle` |
|---|---|---|---|
| `classify` | gpt-4o-mini → OpenRouter | qwen2.5:1.5b → lizard-llm | vLLM Qwen2.5-7B |
| `extract` | gpt-4o-mini → OpenRouter | qwen2.5:3b → qwen2.5:1.5b → lizard-llm | vLLM Qwen2.5-7B |
| `risk_flags` | gpt-4o-mini → OpenRouter | qwen2.5:3b → qwen2.5:1.5b | vLLM Qwen2.5-7B |

Offline guarantee: an offline profile refuses to start if any cloud provider is in a chain; a test
runs the whole pipeline with all non-loopback connections blocked.

## 7. Data and eval

### 7.1 Dataset
- **Synthetic and deterministic** (seed 42): 150 German invoices in five layouts (21 as noisy,
  rotated, image-only scans), 50 English SaaS contracts with shuffled clauses.
- Ground truth (values, evidence boxes, injected errors, placed risks) is written while the documents
  are generated, so no manual annotation is needed.
- Injected invoice errors: totals mismatch, VAT mismatch, invalid VAT rate, missing VAT ID, missing
  service date, invalid IBAN, duplicate invoice.
- Split 70 / 30 by document ID; the test IDs are frozen in `belegpruefer/evals/datasets/split.json`
  with their sha256.
- Real documents (public sample invoices, CUAD contracts) are future work.

### 7.2 Metrics

| Metric | Definition | Target v1 |
|---|---|---|
| Field-F1 | per field, normalised match | ≥ 0.90 invoices, ≥ 0.80 contracts |
| Evidence precision | correct fields whose evidence overlaps the ground-truth location | ≥ 0.95 |
| Hallucination rate | shown fields the document does not support | ≤ 1 % |
| Error-detection recall | injected invoice errors found | ≥ 0.95 |
| Risk recall | placed contract risks flagged | – |
| Calibration | ECE of the confidence | reported |
| Cost per document | USD, profile `cloud` | < 0.02 USD per invoice |
| Latency p95 | upload → result, profile `cloud` | < 15 s |

### 7.3 Experiments
1. Verifier ablation (with / without) → hallucination rate.
2. Retry ablation.
3. Provider comparison: gpt-4o-mini / gpt-4.1-mini / local Ollama models / Kaggle GPU.
4. Digital vs. scanned invoices (text layer vs. OCR).

## 8. API (v1)

```
POST   /documents                   upload, returns {id, status}; same file twice → same id
GET    /documents                   list
GET    /documents/{id}              status + result
GET    /documents/{id}/pdf          original file
GET    /documents/{id}/pages/{n}.png page image for the UI
GET    /review-queue                open fields
POST   /fields/{doc_id}:{index}/correction   save a correction (optional add_to_evalset=true)
GET    /metrics                     cost, latency, provider share, fallback rate
GET    /health
```

## 9. Non-functional requirements

- **Privacy:** profile `offline` for confidential documents; the UI warns when the cloud profile is
  active; uploaded documents are deleted after `BELEGPRUEFER_RETENTION_DAYS` (default 30).
- **Secrets:** `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `OLLAMA_BASE_URL`, `LIZARD_BASE_URL` only via env.
- **Robustness:** timeouts, retries with backoff and circuit breaker (gateway), idempotent processing
  per document hash, upload size and rate limits.
- **Reproducibility:** prompts versioned in `belegpruefer/prompts/`; every eval report stores the
  commit, the prompt hash and the options.
- **Tests:** rule engine at 100 % branch coverage (enforced in CI), grounding, pipeline, API, offline
  guarantee with blocked network.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Small local models extract much worse | the grounding verifier and the rule engine catch invented values; more fields go to review |
| Synthetic data is easier than real documents | five layouts, scans with noise and rotation; real documents are the next step |
| Scope creep | strictly two document types in v1 |
| Eval leakage | test split frozen with its hash, only used once for the final run |
| Cloud cost | worst-case budget guard before every call, cheap models, short prompts |
