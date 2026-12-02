"""Deterministic checks. No language model is involved here: totals, VAT or sales tax,
mandatory invoice details per jurisdiction, VAT ID format, IBAN checksum, duplicates,
cancellation deadlines and rule-based contract risks.

Jurisdictions (detected from the extracted fields, see `detect_region`):

    DE  German VAT Act, §14 (4) UStG: rates 0/7/19 %, VAT ID or tax number required
    UK  HMRC VAT invoice rules (VAT Notice 700/21): rates 0/5/20 %, VAT registration number
        required, time of supply (tax point) expected
    US  no VAT; sales tax set by state and city (combined rates up to about 11.5 %), no tax ID
        required on the invoice, tax amount optional (many services are not taxed)
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from belegpruefer.normalize import (
    CURRENCIES,
    norm_bool,
    norm_text,
    parse_amount,
    parse_date,
    parse_days,
    parse_months,
    parse_rate,
)
from belegpruefer.schemas import ExtractedField, RiskFlag, RuleFinding

TOLERANCE = Decimal("0.01")
VAT_TOLERANCE = Decimal("0.02")  # rounding per line vs. on the total
GERMAN_VAT_RATES = {Decimal("0"), Decimal("7"), Decimal("19")}
UK_VAT_RATES = {Decimal("0"), Decimal("5"), Decimal("20")}
US_MAX_SALES_TAX = Decimal("11.5")

Region = Literal["DE", "UK", "US"]

MANDATORY_INVOICE = (
    "invoice_number", "invoice_date", "issuer_name", "issuer_address", "recipient_name",
    "recipient_address", "net_total", "vat_amount", "gross_total",
)  # fmt: skip
MANDATORY_BY_REGION: dict[str, tuple[str, ...]] = {
    "DE": MANDATORY_INVOICE,
    "UK": MANDATORY_INVOICE,
    "US": ("invoice_number", "invoice_date", "issuer_name", "issuer_address", "recipient_name", "gross_total"),
}
LAW = {
    "DE": {"service": "§14 (4) no. 6 UStG", "rate": "§14 (4) no. 8 UStG", "vat_id": "§14 (4) no. 2 UStG"},
    "UK": {"service": "HMRC VAT Notice 700/21", "rate": "HMRC VAT Notice 700/21", "vat_id": "HMRC VAT Notice 700/21"},
    "US": {"service": "", "rate": "", "vat_id": ""},
}

UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\b")
US_STATE_ZIP = re.compile(r",\s*[A-Z]{2}\s+\d{5}(-\d{4})?\b")
DE_POSTCODE = re.compile(r"(^|,\s*|\bD-)\d{5}\s+[A-ZÄÖÜ][a-zäöüß]")


UK_TEXT = re.compile(r"£|\bGBP\b|\bVAT Reg|\bsort code\b|registered in england|\bcompanies house\b", re.IGNORECASE)
US_TEXT = re.compile(r"\$|\bUSD\b|\bsales tax\b|\bEIN\b|\brouting\b|\bACH\b|\bbill to\b", re.IGNORECASE)
DE_TEXT = re.compile(r"€|\bEUR\b|\bUSt|\bMwSt|\bRechnung|\bSteuernummer|\bIBAN DE", re.IGNORECASE)


def detect_region(fields: list[ExtractedField], text: str = "") -> Region:
    """Which invoice rules apply. VAT ID prefix first, then currency (field or symbol in the
    amounts), then address formats, then the wording of the whole document (`text`), which still
    works when a scan lost the currency field. Germany is the default."""
    vat_id = re.sub(r"[\s.\-]", "", _value(fields, "issuer_vat_id") or "").upper()
    if vat_id.startswith(("GB", "XI")):
        return "UK"
    if vat_id[:2].isalpha() and vat_id[:2] != "GB":
        return "DE"  # an EU VAT ID: EU rules (German profile)
    amounts = " ".join(filter(None, (_value(fields, k) for k in ("gross_total", "net_total", "vat_amount"))))
    currency = CURRENCIES.get(norm_text(_value(fields, "currency")), "")
    if currency == "gbp" or (not currency and "£" in amounts):
        return "UK"
    if currency == "usd" or (not currency and "$" in amounts):
        return "US"
    if re.fullmatch(r"\d{2}-\d{7}", (_value(fields, "issuer_tax_number") or "").strip()):
        return "US"  # EIN
    addresses = " ".join(filter(None, (_value(fields, "issuer_address"), _value(fields, "recipient_address"))))
    if UK_POSTCODE.search(addresses):
        return "UK"
    if US_STATE_ZIP.search(addresses):
        return "US"
    if text:
        votes = {"UK": len(UK_TEXT.findall(text)), "US": len(US_TEXT.findall(text)), "DE": len(DE_TEXT.findall(text))}
        best = max(votes, key=lambda k: votes[k])
        if votes[best] > 0 and best != "DE" and votes[best] > votes["DE"]:
            return best  # type: ignore[return-value]
    return "DE"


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
    fields: list[ExtractedField],
    *,
    registry: DuplicateRegistry | None = None,
    doc_id: str = "",
    region: Region | None = None,
) -> list[RuleFinding]:
    region = region or detect_region(fields)
    law = LAW[region]
    tax_word = "sales tax" if region == "US" else "VAT"
    out: list[RuleFinding] = []
    v = {
        name: _value(fields, name)
        for name in (*MANDATORY_INVOICE, "vat_rate", "service_date", "issuer_vat_id", "issuer_tax_number", "iban")
    }
    for name in MANDATORY_BY_REGION[region]:
        if not v[name]:
            out.append(
                RuleFinding(
                    code=f"missing_{name}",
                    severity="error",
                    message=f"Mandatory detail missing: {name.replace('_', ' ')}.",
                    fields=[name],
                )
            )
    if not v["service_date"] and region != "US":
        # Often omitted in practice when it equals the invoice date; worth a check, not an alarm.
        what = "time of supply (tax point)" if region == "UK" else "date of supply or service period"
        out.append(
            RuleFinding(
                code="missing_service_date",
                severity="warning",
                message=f"No {what} ({law['service']}); check whether the invoice states that it equals "
                "the invoice date.",
                fields=["service_date"],
            )
        )
    if not v["vat_rate"] and region != "US":
        # Invoices with several VAT rates state them per line; a missing single rate is a hint only.
        out.append(
            RuleFinding(
                code="missing_vat_rate",
                severity="warning" if v["vat_amount"] else "error",
                message=f"No single VAT rate found ({law['rate']}); check the rates per line item.",
                fields=["vat_rate"],
            )
        )
    if region == "DE" and not v["issuer_vat_id"] and not v["issuer_tax_number"]:
        out.append(
            RuleFinding(
                code="missing_vat_id",
                severity="error",
                message=f"Neither VAT ID nor tax number of the issuer ({law['vat_id']}).",
                fields=["issuer_vat_id", "issuer_tax_number"],
            )
        )
    if region == "UK" and not v["issuer_vat_id"]:
        out.append(
            RuleFinding(
                code="missing_vat_id",
                severity="error",
                message=f"No VAT registration number of the supplier ({law['vat_id']}).",
                fields=["issuer_vat_id"],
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
    rate = parse_rate(v["vat_rate"])
    if net is not None and vat is not None and gross is not None and abs(net + vat - gross) > TOLERANCE:
        out.append(
            RuleFinding(
                code="totals_mismatch",
                severity="error",
                message=f"Net {net} + {tax_word} {vat} = {net + vat}, but the gross total is {gross}.",
                fields=["net_total", "vat_amount", "gross_total"],
            )
        )
    bad_rate = None
    if rate is not None:
        if region == "DE" and rate not in GERMAN_VAT_RATES:
            bad_rate = f"VAT rate {rate} % does not exist in Germany (0, 7 or 19 %)."
        elif region == "UK" and rate not in UK_VAT_RATES:
            bad_rate = f"VAT rate {rate} % does not exist in the UK (0, 5 or 20 %)."
        elif region == "US" and not (Decimal("0") <= rate <= US_MAX_SALES_TAX):
            bad_rate = f"Sales tax rate {rate} % is above any combined US state and local rate (about 11.5 %)."
    if bad_rate:
        out.append(RuleFinding(code="invalid_vat_rate", severity="error", message=bad_rate, fields=["vat_rate"]))
    elif net is not None and vat is not None and rate is not None:
        expected = (net * rate / 100).quantize(Decimal("0.01"))
        if abs(expected - vat) > VAT_TOLERANCE:
            out.append(
                RuleFinding(
                    code="vat_mismatch",
                    severity="error",
                    message=f"{rate} % of {net} is {expected}, but the {tax_word} amount is {vat}.",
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
    start: date,
    term_months: int,
    notice_months: int,
    renewal_months: int | None,
    today: date,
    *,
    notice_days: int | None = None,
) -> tuple[date, date] | None:
    """Returns (end of the current term, last day to give notice) as seen from `today`.
    None if the contract has already ended without renewal. US contracts often give the notice
    period in days (`notice_days`), which then replaces `notice_months`."""

    def notice_deadline(end: date) -> date:
        return end - timedelta(days=notice_days) if notice_days is not None else add_months(end, -notice_months)

    end = add_months(start, term_months)
    while notice_deadline(end) < today:
        if not renewal_months:
            return None
        end = add_months(end, renewal_months)
    return end, notice_deadline(end)


def check_contract(fields: list[ExtractedField], *, today: date | None = None) -> list[RuleFinding]:
    out: list[RuleFinding] = []
    start = parse_date(_value(fields, "contract_start"))
    term = parse_months(_value(fields, "term"))
    notice_text = _value(fields, "notice_period")
    notice = parse_months(notice_text)
    notice_days = parse_days(notice_text) if notice is None else None
    auto = norm_bool(_value(fields, "auto_renewal"))
    renewal = parse_months(_value(fields, "renewal_period")) if auto else None
    if auto and renewal is None:
        renewal = term
    if start and term and (notice is not None or notice_days is not None):
        res = next_cancellation_deadline(
            start, term, notice or 0, renewal, today or date.today(), notice_days=notice_days
        )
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
    if liab and (
        re.search(r"limited to the (total )?(fees|amounts?|charges)", liab)
        or (
            # US style: "in no event shall ... exceed the total fees paid", "shall not exceed the amounts payable"
            re.search(r"\b(not|never|no event)\b", liab)
            and re.search(r"\bexceed\b.{0,160}\b(fees|amounts?|charges|sums?)\b.{0,80}\b(paid|payable)", liab)
        )
    ):
        out.append(
            RiskFlag(
                code="liability_capped_to_fees",
                message="Provider liability is capped at the fees paid.",
                evidence=_evidence(fields, "liability_cap"),
            )
        )
    if norm_bool(_value(fields, "dpa_present")) is not True and gdpr_applies(_value(fields, "jurisdiction")):
        out.append(RiskFlag(code="missing_dpa", message="No data processing agreement (Art. 28 GDPR) found."))
    return out


US_STATES = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware",
    "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky",
    "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri",
    "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont", "virginia", "washington",
    "west virginia", "wisconsin", "wyoming", "district of columbia",
)  # fmt: skip
OTHER_NON_GDPR = (
    "united states", "u.s.", "usa", "canada", "ontario", "british columbia", "quebec", "hong kong",
    "singapore", "china", "japan", "india", "australia", "israel", "cayman islands", "bermuda",
)  # fmt: skip
NON_GDPR = re.compile(
    r"(?<!\w)("
    + "|".join(re.escape(w) for w in sorted(US_STATES + OTHER_NON_GDPR, key=len, reverse=True))
    + r")(?!\w)",
    re.IGNORECASE,
)


def gdpr_applies(jurisdiction: str | None) -> bool:
    """A missing DPA is only a risk where GDPR or UK GDPR is the frame. Contracts governed by a US
    state's (or another non-EU) law are not flagged; an unknown jurisdiction is."""
    return not (jurisdiction and NON_GDPR.search(jurisdiction))
