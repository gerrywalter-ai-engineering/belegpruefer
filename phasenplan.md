# Phasenplan: Belegprüfer

> Gesamtdauer: **6 Wochen** bei ca. 15–20 h/Woche · Referenz: [spec.md](spec.md)
> Prinzip: **Eval zuerst.** Erst messen können, dann optimieren.
> Modelle: online nur OpenAI (eigener Key), Fallback über OpenRouter, offline Ollama und lizard-llm. Alles läuft über `llm_gateway`.
> **Reihenfolge:** Startet **nach TicketPilot**. `llm_gateway`, Eval-Harness-Grundgerüst, Langfuse-Setup und Repo-Template werden übernommen.

---

## Übersicht

| Phase | Woche | Ergebnis | Gate (muss erfüllt sein, bevor es weitergeht) |
|---|---|---|---|
| 0 – Setup & Gateway übernehmen | 0,5 | Repo, CI, Gerüst, `llm_gateway` mit Vision-Erweiterung | `docker compose up` und `--profile offline` laufen, Contract-Tests inkl. Vision grün |
| 1 – Daten & Eval-Harness | 1,5 | 200 annotierte Dokumente, Eval-Skript | Eval läuft gegen Dummy-Extractor und liefert Zahlen |
| 2 – Baseline-Pipeline | 1 | Parsing → Extraktion → JSON | erste Baseline-Zahlen in `results/` |
| 3 – Grounding & Regeln | 1 | Verifier, Regel-Engine, Confidence | Halluzinationsrate messbar gesunken |
| 4 – Experimente & Optimierung | 1 | Parser-/Modellvergleich, Ablationen | Zielwerte aus Spec §7.2 auf Dev erreicht |
| 5 – Produkt & Betrieb | 0,5 | UI, Review-Queue, Observability, Deploy | Live-Demo erreichbar |
| 6 – Abschluss | 0,5 | Held-out-Test, README, Blog, Video | Definition of Done erfüllt |

---

## Phase 0 – Setup (≈ 3 Tage)

**Aufgaben**
- Repo-Struktur anlegen:
  ```
  app/            FastAPI, Worker
  pipeline/       parsing/, extraction/, grounding/, rules/
  schemas/        Pydantic-Modelle (Rechnung, Vertrag, Field)
  evals/          harness, datasets/ (dev, test), results/
  prompts/        versionierte Prompts (.md + Hash)
  ui/             Frontend
  infra/          docker-compose, Dockerfiles
  ```
- Tooling: `uv`, `ruff`, `mypy`, `pytest`, `pre-commit`.
- GitHub Actions: Lint + Tests.
- Postgres + MinIO via Docker Compose.
- Pydantic-Schemas aus der Spec implementieren (inkl. `Field[T]` mit evidence/confidence/status).
- **`llm_gateway` aus TicketPilot einbinden** (als Paket-Abhängigkeit, nicht kopieren):
  - Rollen `classify`, `extract`, `vision_ocr`, `risk_flags` in `config/models.yaml` für die Profile `cloud`, `offline`, `hybrid`.
  - Vision-Eingaben (Seitenbilder) im Interface ergänzen, Capability-Flag `supports_vision`.
  - Contract-Tests um Vision und strukturierte Extraktion erweitern; laufen gegen OpenAI, OpenRouter, Ollama und lizard-llm.
  - Docker Compose: Profil `offline` mit Ollama inkl. lokalem Text- und Vision-Modell; lizard-llm über `LIZARD_BASE_URL`.
  - Offline-Test mit Netzwerk-Sperre über die ganze Pipeline.

**Deliverable:** leeres, aber lauffähiges Gerüst, CI grün, Gateway antwortet in beiden Profilen.

---

## Phase 1 – Daten & Eval-Harness (≈ 1,5 Wochen) ⭐ wichtigste Phase

**Aufgaben**
1. **Synthetischer Rechnungsgenerator** (`evals/generators/invoice.py`)
   - 5–8 HTML-Templates (verschiedene Layouts) → PDF (WeasyPrint).
   - Faker für Firmen, Adressen, Positionen.
   - Absichtliche Fehler mit Label: falsche Summe, fehlende USt-ID, falscher Steuersatz, Dublette, ungültige IBAN.
   - Scan-Augmentierung: Rauschen, Rotation ±3°, JPEG-Artefakte, Graustufen.
   - Ground Truth wird beim Generieren automatisch mitgeschrieben (inkl. Evidence-Positionen).
2. **Echte Dokumente** sammeln: 30–50 Rechnungen (eigene, anonymisiert, öffentliche Beispiele), 50 Verträge (Muster-AGB, SaaS-ToS, CUAD-Auszug).
3. **Annotation** der echten Dokumente (Label Studio): Werte + Evidence-Spans.
4. **Split** einfrieren: 70/30, Hash der Test-IDs ins Repo.
5. **Eval-Harness** (`evals/run.py`):
   - Input: Extractor-Funktion + Datensatz.
   - Normalisierung (Datum, Beträge, Whitespace).
   - Metriken: Field-F1, Evidence-Precision, Hallucination-Rate, Error-Detection-Recall, Kosten, Latenz.
   - Output: JSON + Markdown-Report in `evals/results/<timestamp>_<commit>.md`.
   - Läuft gegen einen **Dummy-Extractor** (gibt immer leer zurück) → Pipeline der Messung funktioniert.
6. CI: Eval auf 20-Dokumente-Subset bei jedem PR.

**Gate:** `python -m evals.run --extractor dummy` produziert einen Report.

**Typische Falle:** Hier zu sparen. Ohne guten Datensatz sind alle späteren Zahlen wertlos.

---

## Phase 2 – Baseline-Pipeline (≈ 1 Woche)

**Aufgaben**
- **Parsing:** PyMuPDF für digitale PDFs → Blöcke `{id, page, bbox, text}`. Erkennung „hat Text-Layer?“ → sonst OCR (docTR).
- **Klassifikation:** Rechnung/Vertrag/Unbekannt über Rolle `classify` (online OpenAI-Mini-Modell, offline kleines lokales Modell), Mini-Eval (Accuracy) in beiden Profilen.
- **Extraktion v0:** Prompt mit nummerierten Blöcken, Structured Output gegen Pydantic-Schema (online OpenAI Structured Outputs, offline Ollama `format` / JSON-Modus + Validierung). Modell gibt `value`, `block_ids`, `quote` zurück.
- **Map-Reduce** für lange Verträge, wenn das Kontextfenster des lokalen Modells nicht reicht.
- **Worker:** asynchrone Verarbeitung, Status in Postgres.
- **Langfuse** von Anfang an einbinden (Trace pro Dokument, Kosten pro Call).
- Erster vollständiger Eval-Lauf → **Baseline v0** für `cloud` und `offline` in `results/` festhalten.

**Gate:** Baseline-Report existiert; Fehler sind grob kategorisiert (Parsing vs. Extraktion vs. Normalisierung).

---

## Phase 3 – Grounding & Regeln (≈ 1 Woche)

**Aufgaben**
- **Grounding-Verifier:** Quote fuzzy (rapidfuzz, Schwelle 0,9) gegen referenzierte Blöcke prüfen → `verified`/`rejected`. Bboxes aus Parser übernehmen.
- **Retry-Logik:** bei `rejected` oder Schema-Fehler 1 Retry mit konkreter Fehlermeldung im Prompt.
- **Regel-Engine** (rein Python, 100 % testabgedeckt): Summenprüfung, Pflichtangaben, USt-ID-Regex, IBAN Mod 97, Dubletten, Kündigungsdeadline.
- **Risiko-Flags** für Verträge: LLM schlägt vor, Flag ohne verifizierte Evidence wird verworfen.
- **Confidence:** Kombination aus Grounding-Score, Regel-Konsistenz und (optional) Self-Consistency über 2 Samples bei kritischen Feldern.
- Eval-Lauf → Vergleich v0 vs. v1.

**Gate:** Hallucination-Rate messbar gesunken, Ablation „mit/ohne Verifier“ dokumentiert.

---

## Phase 4 – Experimente & Optimierung (≈ 1 Woche)

**Experimente** (je ein Report + Plot in `evals/results/experiments/`):
1. **Parser:** PyMuPDF vs. docTR vs. OpenAI-Vision vs. lokales Vision-Modell (Ollama) direkt auf Seitenbild (nur Scans).
2. **Provider-Matrix:** OpenAI groß / OpenAI Mini / OpenRouter-only / Ollama (2–3 Modelle) / lizard-llm / hybrid → **Pareto-Plot Kosten × F1**, Halluzinationsrate, Latenz.
3. **Ablationen:** Verifier an/aus (in `cloud` **und** `offline`), Retry an/aus, Self-Consistency an/aus.
4. **Schwelle τ:** Kurve Review-Anteil vs. Restfehlerrate → begründete Wahl von τ, getrennt pro Profil.
5. **Chaos-Test:** OpenAI per Fault-Injection abschalten → Fallback auf OpenRouter messen.
6. **Fehleranalyse:** 30 schlechteste Fälle manuell kategorisieren → Top-3-Ursachen beheben.

**Optimierung**
- Prompt-Caching (automatisches Caching bei OpenAI: Systemprompt + Schema an den Anfang stellen).
- Routing: OpenAI-Mini-Modell zuerst, großes nur bei niedriger Confidence (Kaskade) → Kostenersparnis messen. Im Profil `hybrid`: lokales Modell zuerst, OpenAI nur bei niedriger Confidence.

**Gate:** Zielwerte aus Spec §7.2 auf dem **Dev-Split** erreicht (oder begründet, warum nicht).

---

## Phase 5 – Produkt & Betrieb (≈ 3 Tage)

**Aufgaben**
- **UI:** Upload, Dokumentliste, Detailansicht mit PDF.js und Highlights pro Feld (Klick auf Feld → Sprung zur Stelle), Regelverstöße als Badges.
- **Review-Queue:** unsichere Felder, Korrigieren, „ins Eval-Set übernehmen“.
- **Metrics-Seite:** Kosten/Dokument, Latenz p50/p95, Durchsatz (aus Langfuse/DB), Anteil pro Provider, Fallback-Rate.
- **Profil-Anzeige:** aktives Profil sichtbar; Hinweis in der UI, wenn Dokumente im Profil `cloud` an OpenAI gehen.
- **Betrieb:** Health-Endpoint, Timeouts, Rate-Limits, Löschjob für alte Dokumente.
- **Deploy:** VPS oder Fly.io im Profil `cloud`, Demo-Modus mit vorgeladenen synthetischen Dokumenten (kein Upload echter Daten nötig).
- **Offline-Paket:** `docker compose --profile offline up` auf einem Rechner ohne Internet testen; Referenz-Hardware dokumentieren.

**Gate:** Live-URL funktioniert, ein Fremder kann die Demo ohne Erklärung bedienen.

---

## Phase 6 – Abschluss (≈ 3 Tage)

**Aufgaben**
- **Einmaliger Lauf auf Held-out-Test** → finale Zahlen (ehrlich berichten, auch wenn schlechter als Dev).
- **README:** Problem → Architektur → Ergebnis-Tabelle → Pareto-Plot → Ablationen → Fehleranalyse → „Was ich anders machen würde“ → Quickstart.
- **Blogpost** (Medium/LinkedIn/eigener Blog).
- **Demo-Video** (2 min): Upload → Highlights → Fehlererkennung → Review-Queue → Metrics → derselbe Vertrag mit WLAN aus im Profil `offline` (lizard-llm/Ollama).
- Repo aufräumen, Lizenz, Issues für „Future Work“.

**Gate:** alle Punkte der Definition of Done (Spec §11) abgehakt.

---

## Puffer & Priorisierung

Wenn die Zeit knapp wird, **in dieser Reihenfolge streichen**:
1. Vergleich mehrerer Ollama-Modelle (nur eines behalten)
2. Self-Consistency
3. Lokales Vision-Modell (offline nur docTR)
4. Profil `hybrid`
5. Vertrags-Risiko-Flags (Verträge nur Extraktion)

**Niemals streichen:** Eval-Harness, Grounding-Verifier, Held-out-Test, Fehleranalyse, Offline-Profil mit Netzwerk-Sperr-Test, OpenRouter-Fallback.
