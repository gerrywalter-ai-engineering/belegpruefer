# Spec: Belegprüfer – Vertrags- & Rechnungsanalyse mit belegbaren Aussagen

> Arbeitstitel: **Belegprüfer** (engl. Repo-Name z. B. `grounded-doc-auditor`)
> Status: Draft v2 (OpenAI + OpenRouter-Fallback + Offline mit Ollama/lizard-llm) · Autor: <dein Name> · Stand: 2026-11-28
> **Reihenfolge:** Projekt 2 von 2, nach TicketPilot. `llm_gateway`, Eval-Harness und Repo-Template werden von dort übernommen.

---

## 1. Problem

Kleine Unternehmen, Freelancer und Steuerkanzleien prüfen Rechnungen und Verträge manuell:

- Eingangsrechnungen: Pflichtangaben nach §14 UStG fehlen, USt falsch berechnet, Doppelrechnungen.
- Lieferanten-/SaaS-Verträge: Kündigungsfristen, automatische Verlängerungen, Haftungsgrenzen, Preisanpassungsklauseln werden übersehen.

Generische „Chat with PDF“-Tools liefern plausible, aber **nicht überprüfbare** Antworten. Für Buchhaltung und Recht ist eine Aussage ohne Beleg wertlos.

## 2. Ziel & Nicht-Ziele

**Ziel:** Ein System, das aus PDFs strukturierte Felder und Risikohinweise extrahiert, wobei **jede Aussage auf eine verifizierte Textstelle (Seite + Bounding Box) zeigt**, und dessen Qualität mit einem eigenen Eval-Set messbar ist.

**Modell-Vorgabe:** Online laufen **ausschließlich OpenAI-Modelle** über den eigenen API-Key, mit **OpenRouter als Fallback**. Zusätzlich gibt es einen **vollständigen Offline-Betrieb** über **Ollama** und **lizard-llm** (eigenes Programm). Gerade bei Rechnungen und Verträgen ist das ein starkes Argument: Dokumente müssen den Rechner nicht verlassen. Details stehen in §6.1.

**Nicht-Ziele (v1):**
- Keine Rechtsberatung, keine automatische Buchung in DATEV/Lexoffice.
- Keine Mehrsprachigkeit über DE/EN hinaus.
- Kein Multi-Tenant-SaaS mit Billing.

## 3. Zielnutzer & Kern-User-Stories

| Persona | Story |
|---|---|
| Buchhalterin in KMU | Ich lade 30 Rechnungen hoch und sehe sofort, welche Pflichtangaben fehlen oder rechnerisch falsch sind. |
| Gründer | Ich lade einen SaaS-Vertrag hoch und sehe Kündigungsfrist, Auto-Renewal und nächste Deadline – mit Klick auf die Originalstelle. |
| Reviewer | Ich bekomme nur die unsicheren Felder zur Prüfung und korrigiere sie mit einem Klick. |

## 4. Funktionsumfang

### 4.1 Dokumenttypen (v1)
1. **Rechnung** (DE, digital + gescannt)
2. **Dienstleistungs-/SaaS-Vertrag** (DE/EN)

### 4.2 Extraktionsschemas

**Rechnung** (Pflichtangaben angelehnt an §14 Abs. 4 UStG):
`rechnungsnummer, rechnungsdatum, leistungsdatum, aussteller{name, anschrift, ust_id|steuernummer}, empfaenger{name, anschrift}, positionen[{beschreibung, menge, einzelpreis, netto}], netto_summe, ust_satz[], ust_betrag, brutto_summe, waehrung, zahlungsziel, iban`

**Vertrag:**
`parteien[], vertragsbeginn, laufzeit, mindestlaufzeit, kuendigungsfrist, auto_verlaengerung{ja/nein, dauer}, preis{betrag, intervall}, preisanpassungsklausel, haftungsbegrenzung, gerichtsstand, datenschutz_avv{vorhanden}`

Jedes Feld hat die Form:
```json
{
  "value": "...",
  "evidence": [{"page": 2, "bbox": [x0,y0,x1,y1], "quote": "exakter Textauszug"}],
  "confidence": 0.0-1.0,
  "status": "verified | unverified | missing | rejected"
}
```

### 4.3 Prüfregeln (deterministisch, kein LLM)
- Rechnerische Prüfung: Σ Positionen = Netto; Netto × USt = USt-Betrag; Netto + USt = Brutto (Toleranz 0,01 €).
- Pflichtangaben vollständig?
- USt-ID-Format valide (Regex pro Land).
- IBAN-Prüfsumme (Mod 97).
- Dublettenerkennung (Aussteller + Rechnungsnummer + Betrag).
- Vertrag: nächste Kündigungsdeadline berechnen.

### 4.4 Risiko-Flags (LLM + Regeln)
z. B. „Auto-Verlängerung > 12 Monate“, „Haftung auf Auftragswert begrenzt“, „einseitige Preisanpassung ohne Sonderkündigungsrecht“. Jedes Flag braucht Evidence, sonst wird es verworfen.

### 4.5 Review-Queue
Felder mit `confidence < τ` oder `status = unverified` landen in einer Queue. Korrekturen werden gespeichert und können per Klick ins Eval-Set übernommen werden.

## 5. Architektur

```
            ┌────────────┐
 Upload ──► │ Ingestion  │  PDF → Seitenbilder + Text-Layer
            └─────┬──────┘
                  ▼
            ┌────────────┐  digital: pdfplumber/PyMuPDF
            │  Parsing   │  gescannt: OCR (Tesseract / docTR), Vision-Modell als Vergleich
            └─────┬──────┘  Output: Blöcke mit Text + bbox + Seite
                  ▼
            ┌────────────┐
            │ Classifier │  Rechnung | Vertrag | Unbekannt (Rolle classify über llm_gateway)
            └─────┬──────┘
                  ▼
            ┌────────────┐  LLM mit Structured Output (Pydantic)
            │ Extraktion │  Prompt enthält nummerierte Blöcke → Modell referenziert Block-IDs (Rolle extract)
            └─────┬──────┘
                  ▼
            ┌────────────┐  Quote muss (fuzzy ≥ 0.9) im referenzierten Block vorkommen
            │ Grounding- │  sonst status = rejected → 1 Retry mit Fehlerhinweis
            │ Verifier   │
            └─────┬──────┘
                  ▼
            ┌────────────┐
            │ Regel-     │  Rechenprüfung, Pflichtangaben, IBAN, Dubletten
            │ Engine     │
            └─────┬──────┘
                  ▼
            ┌────────────┐
            │ API + UI   │  Ergebnis, PDF-Viewer mit Highlights, Review-Queue
            └────────────┘
```

**Entscheidender Design-Punkt:** Das LLM gibt **Block-IDs + Quote** zurück, keine Koordinaten. Bboxes stammen immer aus dem Parser. Dadurch ist Grounding deterministisch prüfbar.

## 6. Tech-Stack

| Schicht | Wahl | Begründung |
|---|---|---|
| Backend | Python 3.12, FastAPI | Standard im AI-Engineering |
| Parsing | PyMuPDF, pdfplumber, docTR | offen, lokal, läuft auch offline; OpenAI-Vision-Modell (online) bzw. lokales Vision-Modell über Ollama (offline) als Vergleich für Scans |
| LLM-Gateway | `llm_gateway` aus TicketPilot (§6.1), erweitert um Vision-Eingaben | ein Interface für alle Anbieter |
| LLM online | OpenAI: großes Modell (Extraktion, Risiko-Flags), Mini-Modell (Klassifikation). Fallback über OpenRouter. Modell-IDs nur in `config/models.yaml` | Kosten/Qualitäts-Tabelle |
| LLM offline | Ollama (lokale Text- und Vision-Modelle) und lizard-llm | Datenschutz, keine laufenden Kosten |
| Schemas | Pydantic v2 | Validierung + JSON-Schema für Structured Output |
| Queue | Postgres + einfacher Worker (oder Celery/RQ) | asynchrone Verarbeitung |
| Storage | Postgres (Metadaten, Ergebnisse), S3/MinIO (PDFs) | |
| Frontend | Next.js oder schlank: HTMX + PDF.js | PDF-Highlights |
| Observability | Langfuse (Traces, Kosten), strukturierte Logs | |
| Eval | eigenes Harness (pytest-basiert) | in CI |
| Deploy | Docker Compose, 1 VPS oder Fly.io | |

## 6.1 LLM-Gateway: OpenAI · OpenRouter · Ollama · lizard-llm

Der Belegprüfer übernimmt das Paket `llm_gateway` aus TicketPilot (Interface, vier Adapter, Profile, Fallback-Kette, Circuit Breaker, Contract-Tests, Offline-Garantie). Die vollständige Beschreibung steht in der TicketPilot-Spec §6.1. Hier stehen nur die projektspezifischen Ergänzungen.

### Rollen
| Rolle | Profil `cloud` | Profil `offline` |
|---|---|---|
| `classify` | OpenAI-Mini-Modell → OpenRouter (OpenAI) | kleines lokales Modell (Ollama) → lizard-llm |
| `extract` | großes OpenAI-Modell → OpenRouter (OpenAI) | lizard-llm → bestes lokales Modell (Ollama) |
| `vision_ocr` | OpenAI-Vision-Modell → OpenRouter (OpenAI) | lokales Vision-Modell über Ollama (z. B. Qwen-VL- oder Llama-Vision-Familie) |
| `risk_flags` | großes OpenAI-Modell | wie `extract` |

Zusätzliches Profil `hybrid`: Parsing und OCR lokal, nur der extrahierte Text (optional mit PII-Maskierung) geht an OpenAI.

### Erweiterungen am Gateway
- **Vision-Eingaben:** `chat()` akzeptiert Seitenbilder. Adapter ohne Vision (Capability-Flag `supports_vision = false`) werden für `vision_ocr` übersprungen.
- **Strukturierte Ausgabe:** online über OpenAI Structured Outputs (JSON-Schema aus Pydantic); offline über Ollama `format` bzw. JSON-Modus von lizard-llm, danach immer Pydantic-Validierung und ein Reparatur-Retry.
- **Kleine Kontextfenster:** Bei lokalen Modellen werden lange Verträge in Abschnitte geteilt (Map-Reduce: Felder pro Abschnitt extrahieren, dann zusammenführen). Das ist für die Grounding-Prüfung unkritisch, weil Block-IDs global eindeutig bleiben.
- **Kosten:** online aus den Usage-Daten von OpenAI bzw. OpenRouter berechnet, offline 0 $, dafür Sekunden pro Seite auf der Referenz-Hardware.

### Offline-Garantie
Im Profil `offline` verlassen weder PDFs noch Text den Rechner. CI-Test mit Netzwerk-Sperre (nur `localhost`) über die komplette Pipeline von Upload bis Ergebnis.

## 7. Daten & Eval

### 7.1 Datensatz
- **Rechnungen:** 150 Stück. Quellen: eigene/anonymisierte Rechnungen, öffentliche Beispielrechnungen, **synthetisch generierte** Rechnungen (Template + Faker, inkl. absichtlicher Fehler) und gescannte/abfotografierte Varianten (Rauschen, Schräglage).
- **Verträge:** 50 Stück. Quellen: öffentliche AGB/Muster-SaaS-Verträge, CUAD-Datensatz (EN) als Ergänzung.
- **Split:** 70 % Dev / 30 % Held-out-Test (Test wird erst am Ende angefasst).
- Annotation in Label Studio oder einfachem eigenem Tool; Ground Truth inkl. Evidence-Spans.

### 7.2 Metriken
| Metrik | Definition | Zielwert v1 |
|---|---|---|
| Field-F1 | pro Feld, exakter/normalisierter Match | ≥ 0,90 (Rechnung), ≥ 0,80 (Vertrag) |
| Evidence-Precision | Anteil Felder, deren Evidence die Ground-Truth-Stelle überlappt | ≥ 0,95 |
| Hallucination-Rate | Felder mit Wert, aber ohne gültige Evidence, die durchrutschen | ≤ 1 % |
| Error-Detection-Recall | eingebaute Rechnungsfehler erkannt | ≥ 0,95 |
| Kalibrierung | ECE der Confidence | dokumentiert |
| Kosten/Dokument | $ pro Dokument (Profil `cloud`) | < $0,02 (Rechnung) |
| Latenz p95 | Upload → Ergebnis (Profil `cloud`) | < 15 s |
| Field-F1 offline | Profil `offline` | ≥ 0,85 (Rechnung), ≥ 0,70 (Vertrag), Abstand zu `cloud` dokumentiert |
| Hallucination-Rate offline | Profil `offline` | ≤ 1 % (der Grounding-Verifier gilt unabhängig vom Modell) |
| Latenz p95 offline | auf dokumentierter Referenz-Hardware | < 60 s pro Rechnung |
| Fallback-Erfolgsquote | Dokumente, die nach Ausfall von OpenAI über OpenRouter korrekt verarbeitet werden | ≥ 0,99 |

### 7.3 Experimente (für die README)
1. Parser-Vergleich: PyMuPDF vs. docTR vs. OpenAI-Vision vs. lokales Vision-Modell (Ollama) auf Scans.
2. **Provider-Matrix:** OpenAI groß / OpenAI Mini / OpenRouter-only / Ollama / lizard-llm / hybrid → Pareto-Plot Kosten × F1 und Tabelle mit Halluzinationsrate und Latenz. Kernaussage: Der Grounding-Verifier hält die Halluzinationsrate auch bei schwächeren lokalen Modellen niedrig.
3. Ablation: ohne Grounding-Verifier vs. mit → Halluzinationsrate.
4. Ablation: Retry mit Fehlerfeedback ja/nein.
5. Confidence-Schwelle τ vs. Review-Aufwand (Anteil Felder in Queue) vs. Restfehler, getrennt für `cloud` und `offline` (offline braucht vermutlich ein anderes τ).
6. Chaos-Test: OpenAI per Fault-Injection abschalten → Umschalten auf OpenRouter.
7. Map-Reduce vs. ganzer Vertrag im Kontext (lokale Modelle mit kleinem Kontextfenster).

## 8. API (v1)

```
POST   /documents              → upload, returns {id, status}
GET    /documents/{id}         → status + Ergebnis
GET    /documents/{id}/pdf     → Originaldatei
GET    /review-queue           → offene Felder
POST   /fields/{id}/correction → Korrektur speichern (optional: add_to_evalset=true)
GET    /metrics                → Kosten, Latenz, Durchsatz
```

## 9. Nicht-funktionale Anforderungen

- **Datenschutz:** PII-Hinweis, Profil `offline` (Ollama/lizard-llm) für vertrauliche Dokumente, Profil `hybrid` mit PII-Maskierung, Löschung nach X Tagen, keine Logs mit Dokumentinhalt im Klartext außerhalb Langfuse-Self-Hosted. OpenRouter nur mit OpenAI-Modellen und Data Collection = deny.
- **Portabilität & Secrets:** `docker compose --profile offline up` läuft ohne Internet und ohne API-Key. `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `LIZARD_BASE_URL`, `OLLAMA_BASE_URL` nur über Env.
- **Robustheit:** Timeouts, Retries mit Backoff, idempotente Verarbeitung pro Dokument-Hash.
- **Reproduzierbarkeit:** Prompts versioniert im Repo; jeder Eval-Lauf speichert Modell-ID, Prompt-Hash, Commit.
- **Tests:** Unit-Tests für Regel-Engine (100 % Branches), Contract-Tests für Schemas, Eval-Suite in CI (Subset auf PR, Full nightly).

## 10. Risiken

| Risiko | Gegenmaßnahme |
|---|---|
| lizard-llm ohne native Vision- oder JSON-Schema-Unterstützung | lizard-llm ist OpenAI-kompatibel (`http://127.0.0.1:8013/v1`); fehlende Fähigkeiten zeigen die Contract-Tests, Vision läuft dann offline über Ollama |
| Zu wenig echte Daten | synthetischer Generator mit realistischen Layouts + Scan-Augmentierung |
| OCR-Qualität bei Fotos | Vergleich mehrerer Parser, Fallback auf Vision-Modell für Seitenbild |
| Scope-Creep (zu viele Dokumenttypen) | strikt 2 Typen in v1 |
| Eval-Leakage | Test-Split eingefroren, Hash im Repo |
| Lokale Modelle bei Extraktion deutlich schwächer | Grounding-Verifier + Regel-Engine fangen Fehler ab, mehr Felder in die Review-Queue, eigenes τ für `offline` |
| Lokale Vision-Modelle langsam auf CPU | docTR als Standard-OCR offline, Vision-Modell nur bei schlechter OCR-Qualität |
| lizard-llm-API noch unbekannt | Adapter und Contract-Tests aus TicketPilot, Ollama als gleichwertiger Offline-Fallback |

## 11. Definition of Done (Portfolio)

- [ ] Live-Demo mit Beispieldokumenten (keine echten Kundendaten)
- [ ] README mit Architekturdiagramm, Ergebnis-Tabellen, Pareto-Plot, Fehleranalyse
- [ ] Eval-Suite läuft in GitHub Actions
- [ ] `docker compose up` startet alles lokal
- [ ] `docker compose --profile offline up` verarbeitet Dokumente ohne Internet und ohne API-Key
- [ ] Provider-Matrix (OpenAI / OpenRouter / Ollama / lizard-llm / hybrid) mit Pareto-Plot im README
- [ ] Blogpost: „Warum ‚Chat with PDF‘ für Buchhaltung nicht reicht – Grounding messbar machen“
- [ ] 2-Minuten-Demo-Video
