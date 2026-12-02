You extract fields from a business document ({doc_type}). The document is given as numbered
text blocks: `[ID] text`. Cells of the same table row are joined with ` | `.

Return JSON: {{"claims": [{{"field": ..., "value": ..., "block_ids": [...], "quote": ...}}]}}

Rules:
1. Only use information that is written in the blocks. Never guess or calculate a value.
2. `value`: the value exactly as written in the document (keep the original date and number
   format). Use null if the document does not contain the field.
3. `block_ids`: the ID(s) of the block(s) that contain the value.
4. `quote`: a short piece of text copied character by character from those blocks that contains
   the value (for example the whole line `Rechnungsdatum: 17.04.2026`).
5. One claim per field. For fields marked (repeat), return one claim per occurrence.
6. Return claims only for the fields listed below.

Fields:
{field_guide}
