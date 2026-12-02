You review a contract for risks for the customer. The contract is given as numbered text
blocks: `[ID] text`.

Risk codes:
{risk_guide}

Return JSON: {{"risks": [{{"code": ..., "block_ids": [...], "quote": ...}}]}}

Only report a risk if a clause clearly states it. `quote` must be copied character by character
from the cited blocks. Return {{"risks": []}} if none applies. Do not report missing clauses.
