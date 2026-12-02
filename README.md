# Belegprüfer: an AI agent that audits invoices and contracts with proof

**Belegprüfer is a document agent for small businesses, freelancers and tax offices.** You upload
invoices or contracts as PDFs; the agent extracts every relevant field, checks it, flags risks, and
shows for **every single claim the exact place in the PDF** it came from (page, highlighted text
box, verbatim quote). A claim without valid proof is rejected, not shown.

Generic "chat with your PDF" tools give plausible answers that nobody can verify. In accounting and
contract review, an answer without evidence is worthless. That is the gap this agent closes.

> Status: **planning phase.** The specification and phase plan are complete; implementation follows
> the same agent, gateway and eval foundation as
> [TicketPilot](https://github.com/gerrywalter-ai-engineering/ticketpilot-ai-support-agent).

## What the agent does

| You upload | Belegprüfer returns |
| --- | --- |
| 30 incoming invoices | Which ones miss mandatory details (§14 German VAT Act), where VAT or totals are wrong, which IBANs fail the checksum, which invoices are duplicates |
| A SaaS or service contract | Notice period, automatic renewal, next cancellation deadline, liability cap, price-adjustment clause, data-processing agreement: each with a click to the original sentence |
| A batch with unclear scans | Only the uncertain fields go to a review queue; one click confirms or corrects them |

## How it works

```text
PDF ─► parse (text layer or OCR, every block with page + bounding box)
    ─► classify (invoice | contract | unknown)
    ─► extract (structured output; the model cites numbered text blocks, never coordinates)
    ─► grounding verifier (the quote must really appear in the cited block, otherwise: rejected, one retry)
    ─► rule engine (deterministic: totals, VAT, mandatory fields, IBAN mod 97, duplicates, deadlines)
    ─► risk flags (e.g. renewal > 12 months, one-sided price changes; dropped if they have no evidence)
    ─► result + PDF viewer with highlights + review queue for uncertain fields
```

**Key design decision:** the language model returns *block IDs and quotes*, the parser owns the
coordinates. That makes every claim checkable by code, not by trust.

## What a result looks like

```json
{
  "notice_period": {
    "value": "3 months to the end of the contract year",
    "evidence": [{ "page": 4, "bbox": [72, 410, 523, 438], "quote": "with a notice period of three months to the end of the contract year" }],
    "confidence": 0.93,
    "status": "verified"
  }
}
```

Every field has one of four states: `verified`, `unverified` (goes to review), `missing` or
`rejected` (the model claimed something the document does not prove).

## Core points

- **Proof for every claim:** a grounding verifier discards anything that cannot be traced to the
  document.
- **Math and law in code:** totals, VAT, IBAN and duplicate checks are deterministic rules, not
  model opinions.
- **Humans review only what is uncertain:** a review queue for low-confidence fields; corrections
  can be added to the eval set with one click.
- **Quality you can measure:** an eval set of 200 documents (synthetic and real) with a held-out
  test split, and a cost-versus-accuracy comparison across models.
- **Documents can stay on the machine:** the agent also runs fully offline with local models.

## Documents

- [spec.md](spec.md): goals, schemas, architecture, eval plan, risks (German)
- [phasenplan.md](phasenplan.md): 6 weeks in 7 phases with gates (German)
