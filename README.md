# Belegprüfer

Invoice and contract analysis with **verifiable claims**: every extracted field points to a verified location in the PDF (page + bounding box). Fixed validation rules (totals, mandatory invoice details under §14 of the German VAT Act, IBAN, duplicate invoices) and a dedicated eval set make quality measurable.

**Models:** online via OpenAI (your own API key) with OpenRouter as fallback; fully offline with Ollama and lizard-llm, so confidential documents never leave the machine. Uses the `llm_gateway` from [TicketPilot](https://github.com/gerrywalter-ai-engineering/ticketpilot).

> Status: **planning phase.** There is no code yet.

## Documents
- [spec.md](spec.md): goals, schemas, architecture, LLM gateway, eval plan, risks (German)
- [phasenplan.md](phasenplan.md): 6 weeks in 7 phases with gates (German)

## Key points
- Grounding verifier: claims without valid evidence are discarded
- Eval set of 200 documents (synthetic + real), held-out test split
- Provider matrix with a Pareto plot of cost × accuracy
- Review queue for uncertain fields
