"""Normalisation of extracted values so that equal facts compare equal.

German and English documents write dates and amounts differently
("1.234,56 EUR", "1,234.56", "31.12.2026", "December 31, 2026"). All comparisons in the
rule engine and the eval harness go through these functions.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

_MONTHS = {
    "january": 1, "jan": 1, "januar": 1, "jänner": 1,
    "february": 2, "feb": 2, "februar": 2,
    "march": 3, "mar": 3, "märz": 3, "maerz": 3,
    "april": 4, "apr": 4,
    "may": 5, "mai": 5,
    "june": 6, "jun": 6, "juni": 6,
    "july": 7, "jul": 7, "juli": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "oktober": 10, "okt": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12, "dezember": 12, "dez": 12,
}  # fmt: skip

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "eighteen": 18, "twenty-four": 24,
    "thirty-six": 36, "ein": 1, "einen": 1, "eine": 1, "zwei": 2, "drei": 3, "sechs": 6,
    "zwölf": 12, "vierundzwanzig": 24,
}  # fmt: skip


def norm_text(value: str | None) -> str:
    if value is None:
        return ""
    v = value.lower().strip()
    v = re.sub(r"[\s ]+", " ", v)
    return v.strip(" .,;:")


def parse_amount(value: str | None) -> Decimal | None:
    """Parse '1.234,56 €', '1,234.56', 'EUR 99', '19 %' into a Decimal."""
    if value is None:
        return None
    v = re.sub(r"[^\d,.\-]", "", value.replace(" ", " "))
    if not re.search(r"\d", v):
        return None
    if "," in v and "." in v:
        # The last separator is the decimal separator.
        v = v.replace(".", "").replace(",", ".") if v.rfind(",") > v.rfind(".") else v.replace(",", "")
    elif "," in v:
        head, _, tail = v.rpartition(",")
        v = (head.replace(",", "") + "." + tail) if len(tail) != 3 else v.replace(",", "")
    elif v.count(".") > 1 or (v.count(".") == 1 and len(v.rpartition(".")[2]) == 3):
        v = v.replace(".", "")
    try:
        return Decimal(v).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    v = value.strip().lower()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", v)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.search(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", v) or re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", v)
        if m:
            d, mo, y = (int(x) for x in m.groups())
        else:
            m = re.search(r"(\d{1,2})\.?\s+([a-zäö]+)\.?\s+(\d{4})", v)
            if m and m.group(2) in _MONTHS:
                d, mo, y = int(m.group(1)), _MONTHS[m.group(2)], int(m.group(3))
            else:
                m = re.search(r"([a-zäö]+)\.?\s+(\d{1,2}),?\s+(\d{4})", v)
                if not (m and m.group(1) in _MONTHS):
                    return None
                mo, d, y = _MONTHS[m.group(1)], int(m.group(2)), int(m.group(3))
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def parse_months(value: str | None) -> int | None:
    """'3 months', 'three (3) months', '12 Monate', '1 year', '2 Jahre' -> months."""
    if not value:
        return None
    v = value.lower()
    m = re.search(r"(\d+)\s*\)?\s*(months?|monate?n?|years?|jahre?n?|weeks?|wochen)", v)
    n: int | None = int(m.group(1)) if m else None
    unit = m.group(2) if m else ""
    if n is None:
        for word, num in _NUMBER_WORDS.items():
            m2 = re.search(rf"\b{word}\b\s*(months?|monate?n?|years?|jahre?n?|weeks?|wochen)", v)
            if m2:
                n, unit = num, m2.group(1)
                break
    if n is None:
        return None
    if unit.startswith(("year", "jahr")):
        return n * 12
    if unit.startswith(("week", "woche")):
        return max(1, round(n / 4.345))
    return n


def norm_bool(value: str | None) -> bool | None:
    v = norm_text(value)
    if not v:
        return None
    if v in {"yes", "true", "ja", "y", "present", "vorhanden"} or v.startswith(("yes", "ja")):
        return True
    if v in {"no", "false", "nein", "n", "absent", "none", "not present"} or v.startswith(("no", "nein")):
        return False
    return None


def norm_iban(value: str | None) -> str:
    return re.sub(r"\s+", "", value or "").upper()


def norm_vat_id(value: str | None) -> str:
    return re.sub(r"[\s.\-]", "", value or "").upper()


AMOUNT_FIELDS = frozenset({"line_item_net", "net_total", "vat_amount", "gross_total", "price_amount", "vat_rate"})
DATE_FIELDS = frozenset({"invoice_date", "service_date", "contract_start"})
MONTH_FIELDS = frozenset({"term", "minimum_term", "notice_period", "renewal_period"})
BOOL_FIELDS = frozenset({"auto_renewal", "dpa_present"})


def canonical(field: str, value: str | None) -> str:
    """One comparable string per field value, used by the eval harness."""
    if value is None:
        return ""
    if field in AMOUNT_FIELDS:
        a = parse_amount(value)
        return str(a) if a is not None else norm_text(value)
    if field in DATE_FIELDS:
        d = parse_date(value)
        return d.isoformat() if d else norm_text(value)
    if field in MONTH_FIELDS:
        n = parse_months(value)
        return f"{n}m" if n is not None else norm_text(value)
    if field in BOOL_FIELDS:
        b = norm_bool(value)
        return str(b).lower() if b is not None else norm_text(value)
    if field == "iban":
        return norm_iban(value)
    if field in {"issuer_vat_id", "issuer_tax_number"}:
        return norm_vat_id(value)
    if field == "currency":
        v = norm_text(value)
        return "eur" if v in {"€", "eur", "euro"} else v
    return norm_text(value)


def values_match(field: str, predicted: str | None, expected: str | None) -> bool:
    if predicted is None or expected is None:
        return predicted is None and expected is None
    p, e = canonical(field, predicted), canonical(field, expected)
    if p == e:
        return True
    # Names and addresses: tolerate small layout differences (line breaks, commas).
    if field in {
        "issuer_name",
        "recipient_name",
        "issuer_address",
        "recipient_address",
        "party",
        "jurisdiction",
        "payment_terms",
        "price_adjustment_clause",
        "liability_cap",
    }:
        from rapidfuzz import fuzz

        if fuzz.token_set_ratio(_plain(p), _plain(e)) >= 90:
            return True
        # OCR often drops spaces and diacritics ("HoffmannGmbH", "Tubingen"); compare without them.
        return fuzz.ratio(_plain(p).replace(" ", ""), _plain(e).replace(" ", "")) >= 92
    return False


def _plain(s: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()
