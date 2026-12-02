"""Data model shared by the pipeline, the API and the eval harness."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

DocType = Literal["invoice", "contract", "unknown"]


class FieldStatus(StrEnum):
    VERIFIED = "verified"  # quote found in the cited blocks, value supported by the quote
    UNVERIFIED = "unverified"  # grounded, but low confidence -> review queue
    MISSING = "missing"  # the model found nothing
    REJECTED = "rejected"  # the model claimed something the document does not prove


# Fields per document type. Repeatable fields may appear several times.
INVOICE_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "invoice_date",
    "service_date",
    "issuer_name",
    "issuer_address",
    "issuer_vat_id",
    "issuer_tax_number",
    "recipient_name",
    "recipient_address",
    "line_item_net",  # repeatable: net amount of each line item
    "net_total",
    "vat_rate",
    "vat_amount",
    "gross_total",
    "currency",
    "payment_terms",
    "iban",
)
CONTRACT_FIELDS: tuple[str, ...] = (
    "party",  # repeatable
    "contract_start",
    "term",
    "minimum_term",
    "notice_period",
    "auto_renewal",
    "renewal_period",
    "price_amount",
    "price_interval",
    "price_adjustment_clause",
    "liability_cap",
    "jurisdiction",
    "dpa_present",
)
REPEATABLE_FIELDS = frozenset({"line_item_net", "party"})


def fields_for(doc_type: DocType) -> tuple[str, ...]:
    if doc_type == "invoice":
        return INVOICE_FIELDS
    if doc_type == "contract":
        return CONTRACT_FIELDS
    return ()


class Block(BaseModel):
    """One line of text with its position. Block IDs are unique per document."""

    id: int
    page: int  # 1-based
    bbox: tuple[float, float, float, float]
    text: str


class ParsedDocument(BaseModel):
    blocks: list[Block]
    page_sizes: list[tuple[float, float]]
    source: Literal["text_layer", "ocr", "empty"]
    sha256: str
    ocr_engine: str = ""  # rapidocr (local) or mistral (cloud API) when source == "ocr"

    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks)

    def block(self, block_id: int) -> Block | None:
        if 0 <= block_id < len(self.blocks) and self.blocks[block_id].id == block_id:
            return self.blocks[block_id]
        return next((b for b in self.blocks if b.id == block_id), None)


class Evidence(BaseModel):
    page: int
    bbox: tuple[float, float, float, float]
    quote: str


class ExtractedField(BaseModel):
    name: str
    value: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float = 0.0
    status: FieldStatus = FieldStatus.MISSING
    note: str = ""

    @property
    def shown(self) -> bool:
        """True if the field would be shown to a user as a result."""
        return self.status in (FieldStatus.VERIFIED, FieldStatus.UNVERIFIED) and self.value is not None


class RuleFinding(BaseModel):
    code: str  # e.g. totals_mismatch, missing_vat_id, invalid_iban
    severity: Literal["error", "warning", "info"]
    message: str
    fields: list[str] = Field(default_factory=list)


class RiskFlag(BaseModel):
    code: str
    message: str
    evidence: list[Evidence] = Field(default_factory=list)
    source: Literal["rule", "model"] = "rule"


class CallRecord(BaseModel):
    role: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int
    fell_back: bool = False


class DocumentResult(BaseModel):
    doc_type: DocType
    fields: list[ExtractedField]
    findings: list[RuleFinding] = Field(default_factory=list)
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    calls: list[CallRecord] = Field(default_factory=list)
    latency_ms: int = 0
    profile: str = ""
    parse_source: str = ""
    region: str = ""  # invoice rules applied: DE, UK or US

    @property
    def cost_usd(self) -> float:
        return sum(c.cost_usd for c in self.calls)

    def get(self, name: str) -> ExtractedField | None:
        return next((f for f in self.fields if f.name == name and f.shown), None)

    def values(self, name: str) -> list[str]:
        return [f.value for f in self.fields if f.name == name and f.shown and f.value is not None]


# --- What the model returns (kept flat and small, so small local models can follow it) -----


class Claim(BaseModel):
    field: str = Field(description="Field name from the list in the instructions.")
    value: str | None = Field(description="Value as written in the document, or null if absent.")
    block_ids: list[int] = Field(
        default_factory=list, description="IDs of the numbered text blocks that contain the value."
    )
    quote: str | None = Field(
        default=None, description="Exact text copied from the cited blocks that proves the value."
    )


class ExtractionOutput(BaseModel):
    claims: list[Claim]


class Classification(BaseModel):
    doc_type: Literal["invoice", "contract", "unknown"]


class RiskClaim(BaseModel):
    code: str = Field(description="Risk code from the list in the instructions.")
    block_ids: list[int] = Field(default_factory=list)
    quote: str | None = None


class RiskOutput(BaseModel):
    risks: list[RiskClaim]
