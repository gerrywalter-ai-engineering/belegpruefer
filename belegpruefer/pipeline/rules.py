"""Deterministic checks. No language model is involved here: totals, VAT, mandatory invoice
details (§14 (4) German VAT Act), VAT ID format, IBAN checksum, duplicates, cancellation
deadlines and rule-based contract risks.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from belegpruefer.normalize import norm_bool, norm_text, parse_amount, parse_date, parse_months
from belegpruefer.schemas import ExtractedField, RiskFlag, RuleFinding

TOLERANCE = Decimal("0.01")
VAT_TOLERANCE = Decimal("0.02")  # rounding per line vs. on the total
GERMAN_VAT_RATES = {Decimal("0"), Decimal("7"), Decimal("19")}

MANDATORY_INVOICE = (
    "invoice_number", "invoice_date", "issuer_name", "issuer_address", "recipient_name",
    "recipient_address", "net_total", "vat_amount", "gross_total",
)  # fmt: skip

VAT_ID_PATTERNS = {
    "DE": r"DE\d{9}", "AT": r"ATU\d{8}", "NL": r"NL\d{9}B\d{2}", "FR": r"FR[0-9A-Z]{2}\d{9}",
    "IT": r"IT\d{11}", "ES": r"ES[0-9A-Z]\d{7}[0-9A-Z]", "BE": r"BE0?\d{9,10}", "PL": r"PL\d{10}",
    "GB": r"GB(\d{9}|\d{12}|GD\d{3}|HA\d{3})", "CH": r"CHE\d{9}(MWST|TVA|IVA)?", "LU": r"LU\d{8}",
    "DK": r"DK\d{8}", "SE": r"SE\d{12}", "CZ": r"CZ\d{8,10}",
}  # fmt: skip


def iban_valid(iban: str) -> bool:
    s = re.sub(r"\s+", "", iban).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return False
    digits = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    return int(digits) % 97 == 1


def vat_id_valid(vat_id: str) -> bool:
    s = re.sub(r"[\s.\-]", "", vat_id).upper()
    pattern = VAT_ID_PATTERNS.get(s[:2])
    if pattern is None:
        return bool(re.fullmatch(r"[A-Z]{2}[0-9A-Z]{2,13}", s))  # unknown country: only the basic shape
    return bool(re.fullmatch(pattern, s))


@dataclass
class DuplicateRegistry:
    """Remembers invoices seen so far (issuer + number + gross total)."""

    seen: dict[tuple[str, str, str], str] = field(default_factory=dict)

    def check_and_add(self, key: tuple[str, str, str], doc_id: str) -> str | None:
        if key in self.seen and self.seen[key] != doc_id:
            return self.seen[key]
        self.seen.setdefault(key, doc_id)
        return None


def _value(fields: list[ExtractedField], name: str) -> str | None:
    for f in fields:
        if f.name == name and f.shown:
            return f.value
    return None


def _values(fields: list[ExtractedField], name: str) -> list[str]:
    return [f.value for f in fields if f.name == name and f.shown and f.value is not None]


def check_invoice(
    fields: list[ExtractedField], *, registry: DuplicateRegistry | None = None, doc_id: str = ""
) -> list[RuleFinding]:
    out: list[RuleFinding] = []
    v = {
        name: _value(fields, name)
        for name in (*MANDATORY_INVOICE, "vat_rate", "service_date", "issuer_vat_id", "issuer_tax_number", "iban")
    }
    for name in MANDATORY_INVOICE:
        if not v[name]:
            out.append(
                RuleFinding(
                    code=f"missing_{name}",
                    severity="error",
                    message=f"Mandatory detail missing: {name.replace('_', ' ')}.",
                    fields=[name],
                )
            )
    if not v["service_date"]:
        # Often omitted in practice when it equals the invoice date; worth a check, not an alarm.
        out.append(
            RuleFinding(
                code="missing_service_date",
                severity="warning",
                message="No date of supply or service period (§14 (4) no. 6 UStG); "
                "check whether the invoice states that it equals the invoice date.",
                fields=["service_date"],
            )
        )
    if not v["vat_rate"]:
        # Invoices with several VAT rates state them per line; a missing single rate is a hint only.
        out.append(
            RuleFinding(
                code="missing_vat_rate",
                severity="warning" if v["vat_amount"] else "error",
                message="No single VAT rate found (§14 (4) no. 8 UStG); check the rates per line item.",
                fields=["vat_rate"],
            )
        )
    if not v["issuer_vat_id"] and not v["issuer_tax_number"]:
        out.append(
            RuleFinding(
                code="missing_vat_id",
                severity="error",
                message="Neither VAT ID nor tax number of the issuer (§14 (4) no. 2 UStG).",
                fields=["issuer_vat_id", "issuer_tax_number"],
            )
        )
    if v["issuer_vat_id"] and not vat_id_valid(v["issuer_vat_id"]):
        out.append(
            RuleFinding(
                code="invalid_vat_id_format",
                severity="error",
                message=f"VAT ID has an invalid format: {v['issuer_vat_id']}.",
                fields=["issuer_vat_id"],
            )
        )

    net, vat, gross = (parse_amount(v[k]) for k in ("net_total", "vat_amount", "gross_total"))
    rate = parse_amount(v["vat_rate"])
    if net is not None and vat is not None and gross is not None and abs(net + vat - gross) > TOLERANCE:
        out.append(
            RuleFinding(
                code="totals_mismatch",
                severity="error",
                message=f"Net {net} + VAT {vat} = {net + vat}, but the gross total is {gross}.",
                fields=["net_total", "vat_amount", "gross_total"],
            )
        )
    if rate is not None and rate not in GERMAN_VAT_RATES:
        out.append(
            RuleFinding(
                code="invalid_vat_rate",
                severity="error",
                message=f"VAT rate {rate} % does not exist in Germany (0, 7 or 19 %).",
                fields=["vat_rate"],
            )
        )
    elif net is not None and vat is not None and rate is not None:
        expected = (net * rate / 100).quantize(Decimal("0.01"))
        if abs(expected - vat) > VAT_TOLERANCE:
            out.append(
                RuleFinding(
                    code="vat_mismatch",
                    severity="error",
                    message=f"{rate} % of {net} is {expected}, but the VAT amount is {vat}.",
                    fields=["vat_amount", "vat_rate", "net_total"],
                )
            )
    items = [a for a in (parse_amount(x) for x in _values(fields, "line_item_net")) if a is not None]
    if items and net is not None and abs(sum(items, Decimal("0")) - net) > TOLERANCE:
        out.append(
            RuleFinding(
                code="line_items_mismatch",
                severity="warning",
                message=f"Line items add up to {sum(items, Decimal('0'))}, the net total is {net}.",
                fields=["line_item_net", "net_total"],
            )
        )
    if v["iban"] and not iban_valid(v["iban"]):
        out.append(
            RuleFinding(
                code="invalid_iban",
                severity="error",
                message="The IBAN fails the checksum test (mod 97).",
                fields=["iban"],
            )
        )
    if registry is not None and v["issuer_name"] and v["invoice_number"] and gross is not None:
        key = (norm_text(v["issuer_name"]), norm_text(v["invoice_number"]), str(gross))
        first = registry.check_and_add(key, doc_id)
        if first:
            out.append(
                RuleFinding(
                    code="duplicate_invoice",
                    severity="error",
                    message=f"Same issuer, invoice number and amount as document {first}.",
                    fields=["issuer_name", "invoice_number", "gross_total"],
                )
            )
    return out


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, monthrange(year, month)[1]))


def next_cancellation_deadline(
    start: date, term_months: int, notice_months: int, renewal_months: int | None, today: date
) -> tuple[date, date] | None:
    """Returns (end of the current term, last day to give notice) as seen from `today`.
    None if the contract has already ended without renewal."""
    end = add_months(start, term_months)
    while add_months(end, -notice_months) < today:
        if not renewal_months:
            return None
        end = add_months(end, renewal_months)
    return end, add_months(end, -notice_months)


def check_contract(fields: list[ExtractedField], *, today: date | None = None) -> list[RuleFinding]:
    out: list[RuleFinding] = []
    start = parse_date(_value(fields, "contract_start"))
    term = parse_months(_value(fields, "term"))
    notice = parse_months(_value(fields, "notice_period"))
    auto = norm_bool(_value(fields, "auto_renewal"))
    renewal = parse_months(_value(fields, "renewal_period")) if auto else None
    if auto and renewal is None:
        renewal = term
    if start and term and notice is not None:
        res = next_cancellation_deadline(start, term, notice, renewal, today or date.today())
        if res is None:
            out.append(
                RuleFinding(
                    code="contract_ended",
                    severity="info",
                    message=f"The contract ended on {add_months(start, term).isoformat()}.",
                    fields=["contract_start", "term"],
                )
            )
        else:
            end, deadline = res
            out.append(
                RuleFinding(
                    code="next_cancellation_deadline",
                    severity="info",
                    message=f"Give notice by {deadline.isoformat()} to end the contract on {end.isoformat()}.",
                    fields=["contract_start", "term", "notice_period", "renewal_period"],
                )
            )
    else:
        out.append(
            RuleFinding(
                code="deadline_unknown",
                severity="warning",
                message="Start date, term or notice period missing; no deadline calculated.",
                fields=["contract_start", "term", "notice_period"],
            )
        )
    return out


def _evidence(fields: list[ExtractedField], name: str):
    f = next((f for f in fields if f.name == name and f.shown), None)
    return list(f.evidence) if f else []


def contract_risks(fields: list[ExtractedField]) -> list[RiskFlag]:
    """Risks that follow directly from the extracted (and verified) clause texts."""
    out: list[RiskFlag] = []
    auto = norm_bool(_value(fields, "auto_renewal"))
    renewal = parse_months(_value(fields, "renewal_period"))
    if auto and renewal is not None and renewal > 12:
        out.append(
            RiskFlag(
                code="auto_renewal_over_12_months",
                message=f"Renews automatically for {renewal} months at a time.",
                evidence=_evidence(fields, "renewal_period") or _evidence(fields, "auto_renewal"),
            )
        )
    adj = norm_text(_value(fields, "price_adjustment_clause"))
    if (
        adj
        and re.search(r"\b(may|can|is entitled to)\b.*\b(adjust|change|increase)", adj)
        and not re.search(r"terminat|cancel|kündig|agreement of both|mutual", adj)
    ):
        out.append(
            RiskFlag(
                code="unilateral_price_adjustment",
                message="The provider may change prices without giving the customer a termination right.",
                evidence=_evidence(fields, "price_adjustment_clause"),
            )
        )
    liab = norm_text(_value(fields, "liability_cap"))
    if liab and re.search(r"limited to the (fees|amounts?|charges)", liab):
        out.append(
            RiskFlag(
                code="liability_capped_to_fees",
                message="Provider liability is capped at the fees paid.",
                evidence=_evidence(fields, "liability_cap"),
            )
        )
    if norm_bool(_value(fields, "dpa_present")) is not True:
        out.append(RiskFlag(code="missing_dpa", message="No data processing agreement (Art. 28 GDPR) found."))
    return out
