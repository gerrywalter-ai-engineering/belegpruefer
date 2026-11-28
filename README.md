# Belegprüfer

Rechnungs- und Vertragsanalyse mit **belegbaren Aussagen**: Jedes extrahierte Feld zeigt auf eine verifizierte Stelle im PDF (Seite + Bounding Box). Feste Prüfregeln (Summen, Pflichtangaben nach §14 UStG, IBAN, doppelte Rechnungen) und ein eigenes Eval-Set machen die Qualität messbar.

**Modelle:** online OpenAI (eigener API-Key), Fallback über OpenRouter; komplett offline mit Ollama und lizard-llm, damit vertrauliche Dokumente den Rechner nicht verlassen. Nutzt das `llm_gateway` aus [TicketPilot](https://github.com/gerrywalter-ai-engineering/ticketpilot).

> Status: **Planungsphase.** Es gibt noch keinen Code.

## Dokumente
- [spec.md](spec.md): Ziele, Schemas, Architektur, LLM-Gateway, Eval-Plan, Risiken
- [phasenplan.md](phasenplan.md): 6 Wochen in 7 Phasen mit Gates

## Kernpunkte
- Grounding-Verifier: Aussagen ohne gültigen Beleg werden verworfen
- Eval-Set mit 200 Dokumenten (synthetisch + echt), Held-out-Test
- Provider-Matrix mit Pareto-Plot Kosten × Genauigkeit
- Review-Queue für unsichere Felder
