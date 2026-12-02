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
    r"amtsgericht|handelsregister|hrb|geschäftsführ|"
    r"vat reg|vat no|vat number|company (reg|no|number)|registered in|sort code|account (no|number)|routing|"
    r"tax id|ein:|bank details|payment details)",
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


POSTCODE_CITY = re.compile(
    r"^\s*(D-)?\d{4,5}\s+\S"  # DE: 69469 Weinheim
    r"|^[A-Za-z .'-]+\s[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\s*$"  # UK: Leeds LS1 4AP
    r"|^[A-Za-z .'-]+,\s*[A-Z]{2}\s+\d{5}(-\d{4})?\s*$"  # US: Austin, TX 78701
)


def recipient_address_from_layout(doc: ParsedDocument, recipient_name: str) -> tuple[str, list[int]] | None:
    """Window address (DIN 5008): street and 'postcode city' are the lines right under the recipient
    name, in the same column. Returns (address, block ids) or None."""
    markers = [b.id for b in doc.blocks if SELLER_MARKERS.search(b.text)]
    occ = [o for o in _occurrences(doc, recipient_name) if not any(abs(o - m) <= NEAR for m in markers)]
    for o in occ:
        name_block = doc.blocks[o]
        # Same column: left edges aligned, or right edges aligned (address block set flush right).
        # Two header columns interleave in reading order, so look a few more blocks ahead.
        below = [
            b
            for b in doc.blocks[o + 1 : o + 9]
            if b.page == name_block.page
            and (abs(b.bbox[0] - name_block.bbox[0]) < 25 or abs(b.bbox[2] - name_block.bbox[2]) < 25)
            and 0 < b.bbox[1] - name_block.bbox[1] < 60
        ]
        for i, b in enumerate(below[:3]):
            if POSTCODE_CITY.match(b.text) and i >= 1:
                street = below[i - 1]
                return f"{street.text}, {b.text}", [street.id, b.id]
    return None


def fix_recipient_address(doc: ParsedDocument, fields: list[ExtractedField]) -> bool:
    """Replace or fill the recipient address with the lines under the recipient name, when the model
    returned none or an address that does not sit there (typically the seller's address from the footer)."""
    from belegpruefer.schemas import Evidence, FieldStatus

    recipient = _field(fields, "recipient_name")
    if recipient is None or not recipient.value:
        return False
    found = recipient_address_from_layout(doc, recipient.value)
    if found is None:
        return False
    address, ids = found
    current = next((f for f in fields if f.name == "recipient_address"), None)
    if current is not None and current.shown and current.value:
        if fuzz.token_set_ratio(_plain_words(current.value), _plain_words(address)) >= 85:
            return False  # already the address under the recipient name
        issuer_addr = _field(fields, "issuer_address")
        is_seller_address = bool(
            issuer_addr is not None
            and issuer_addr.value
            and fuzz.token_set_ratio(_plain_words(current.value), _plain_words(issuer_addr.value)) >= 85
        )
        if not is_seller_address:
            return False  # a different plausible address (e.g. invoice vs. delivery address): keep it
    blocks = [doc.blocks[i] for i in ids]
    ev = Evidence(
        page=blocks[0].page,
        quote=" / ".join(b.text for b in blocks),
        bbox=(
            min(b.bbox[0] for b in blocks),
            min(b.bbox[1] for b in blocks),
            max(b.bbox[2] for b in blocks),
            max(b.bbox[3] for b in blocks),
        ),
    )
    new = ExtractedField(
        name="recipient_address",
        value=address,
        evidence=[ev],
        confidence=0.8,
        status=FieldStatus.VERIFIED,
        note="taken from the lines under the recipient name",
    )
    if current is not None:
        fields[fields.index(current)] = new
    else:
        fields.append(new)
    return True


def _plain_words(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in s if not unicodedata.combining(c)))
