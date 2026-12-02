"""Deterministic seller/recipient check for invoices.

Models sometimes swap seller and recipient, especially when the seller has a short name and the
recipient is a "GmbH". Those are real values from the wrong place, so the grounding verifier cannot
catch them. The document itself settles the question: the seller is the company whose name appears
next to the VAT ID, the tax number or the bank details (footer, letterhead), and usually more often
than the recipient.
"""

from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

from belegpruefer.schemas import ExtractedField, ParsedDocument

SELLER_MARKERS = re.compile(
    r"\b(ust-?id|ust\.?-?idnr|umsatzsteuer-?id|vat id|steuer-?nr|steuernummer|st\.-nr|iban|bic|bankverbindung|"
    r"amtsgericht|handelsregister|hrb|geschäftsführ)",
    re.IGNORECASE,
)
NEAR = 3  # blocks


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)))


def _occurrences(doc: ParsedDocument, name: str) -> list[int]:
    n = name.lower().strip()
    if len(n) < 3:
        return []
    if len(n) < 8:  # short names must appear as a whole word ("Ring" is not "Kranichring")
        rx = re.compile(rf"(?<!\w){re.escape(n)}(?!\w)")
        return [b.id for b in doc.blocks if rx.search(b.text.lower())]
    p = _plain(n)  # OCR drops spaces and diacritics ("HoffmannGmbH", "Tubingen")
    return [
        b.id
        for b in doc.blocks
        if fuzz.partial_ratio(n, b.text.lower()) >= 92 or fuzz.partial_ratio(p, _plain(b.text)) >= 92
    ]


def _near(doc: ParsedDocument, occ: list[int]) -> int:
    markers = [b.id for b in doc.blocks if SELLER_MARKERS.search(b.text)]
    return sum(1 for o in occ if any(abs(o - m) <= NEAR for m in markers))


def seller_score(doc: ParsedDocument, name: str) -> float:
    occ = _occurrences(doc, name)
    return len(occ) + 2.0 * _near(doc, occ)


def _field(fields: list[ExtractedField], name: str) -> ExtractedField | None:
    return next((f for f in fields if f.name == name and f.shown), None)


def fix_roles(doc: ParsedDocument, fields: list[ExtractedField]) -> bool:
    """Swap issuer and recipient (name and address) if the document clearly says the recipient is
    the seller. Returns True if a swap was made."""
    issuer, recipient = _field(fields, "issuer_name"), _field(fields, "recipient_name")
    if issuer is None or recipient is None or not issuer.value or not recipient.value:
        return False
    if fuzz.ratio(issuer.value.lower(), recipient.value.lower()) >= 90:
        return False
    s_issuer, s_recipient = seller_score(doc, issuer.value), seller_score(doc, recipient.value)
    # Only swap on positive evidence: the recipient's name must sit next to the seller details.
    if s_recipient <= s_issuer or _near(doc, _occurrences(doc, recipient.value)) == 0:
        return False
    pairs = (("issuer_name", "recipient_name"), ("issuer_address", "recipient_address"))
    by_name = {f.name: f for f in fields if f.shown}
    for a, b in pairs:
        fa, fb = by_name.get(a), by_name.get(b)
        if fa is not None:
            fa.name = b
        if fb is not None:
            fb.name = a
        for f in (fa, fb):
            if f is not None:
                f.note = (f.note + "; " if f.note else "") + "seller/recipient corrected by the seller check"
    return True
