from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from belegpruefer.normalize import (
    canonical,
    norm_bool,
    parse_amount,
    parse_date,
    parse_months,
    values_match,
)
from belegpruefer.pipeline.grounding import collapse, quote_score, value_supported, verify_claim
from belegpruefer.schemas import Block, Claim, ExtractedField, FieldStatus, ParsedDocument


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1.234,56 €", "1234.56"),
        ("1,234.56", "1234.56"),
        ("EUR 2,400.00", "2400.00"),
        ("19 %", "19.00"),
        ("99", "99.00"),
        ("1.200", "1200.00"),
        ("0,5", "0.50"),
        ("abc", None),
        (None, None),
    ],
)
def test_parse_amount(raw: str | None, expected: str | None) -> None:
    got = parse_amount(raw)
    assert (str(got) if got is not None else None) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("17.04.2026", date(2026, 4, 17)),
        ("2026-04-17", date(2026, 4, 17)),
        ("April 17, 2026", date(2026, 4, 17)),
        ("17 April 2026", date(2026, 4, 17)),
        ("17. Mai 2026", date(2026, 5, 17)),
        ("31.02.2026", None),
        ("soon", None),
        ("", None),
    ],
)
def test_parse_date(raw: str, expected: date | None) -> None:
    assert parse_date(raw) == expected


@pytest.mark.parametrize(
    ("raw", "months"),
    [
        ("3 months", 3),
        ("twenty-four (24) months", 24),
        ("1 year", 12),
        ("2 Jahre", 24),
        ("12 Monate", 12),
        ("six months", 6),
        ("4 weeks", 1),
        ("none", None),
    ],
)
def test_parse_months(raw: str, months: int | None) -> None:
    assert parse_months(raw) == months


def test_bool_and_canonical() -> None:
    assert norm_bool("Yes") is True and norm_bool("nein") is False and norm_bool("maybe") is None
    assert canonical("currency", "€") == "eur"
    assert canonical("iban", "de89 3704 0044") == "DE8937040044"
    assert values_match("issuer_address", "Weg 1, 12345 Ort", "Weg 1 12345 Ort")
    assert not values_match("net_total", "100,00", "101,00")
    assert values_match("net_total", None, None) and not values_match("net_total", "1", None)
    assert parse_amount("1.234,56") == Decimal("1234.56")


def doc() -> ParsedDocument:
    blocks = [
        Block(id=0, page=1, bbox=(50, 50, 200, 60), text="Rechnungsnummer: RE-2026-0412"),
        Block(id=1, page=1, bbox=(50, 62, 200, 72), text="Rechnungsdatum: 17.04.2026"),
        Block(id=2, page=1, bbox=(50, 80, 500, 90), text="1 | Beratung | 2 | 150,00 € | 300,00 €"),
        Block(id=3, page=1, bbox=(300, 100, 500, 110), text="Gesamtbetrag: 357,00 €"),
    ]
    return ParsedDocument(blocks=blocks, page_sizes=[(595, 842)], source="text_layer", sha256="x")


def test_verified_claim_takes_bbox_from_parser() -> None:
    v = verify_claim(
        Claim(field="invoice_date", value="17.04.2026", block_ids=[1], quote="Rechnungsdatum: 17.04.2026"), doc()
    )
    assert v.field.status == FieldStatus.VERIFIED
    assert v.field.evidence[0].bbox == (50, 62, 200, 72)


def test_wrong_block_is_relocated_with_lower_confidence() -> None:
    v = verify_claim(Claim(field="gross_total", value="357,00 €", block_ids=[0], quote="Gesamtbetrag: 357,00 €"), doc())
    assert v.field.status == FieldStatus.VERIFIED and v.field.confidence < 0.95 and v.field.note
    strict = verify_claim(
        Claim(field="gross_total", value="357,00 €", block_ids=[0], quote="Gesamtbetrag: 357,00 €"),
        doc(),
        relocate=False,
    )
    assert strict.field.status == FieldStatus.REJECTED


def test_invented_value_is_rejected() -> None:
    v = verify_claim(Claim(field="gross_total", value="999,00 €", block_ids=[3], quote="Gesamtbetrag: 999,00 €"), doc())
    assert v.field.status == FieldStatus.REJECTED and v.reason


def test_quote_must_support_value() -> None:
    v = verify_claim(Claim(field="gross_total", value="300,00 €", block_ids=[3], quote="Gesamtbetrag: 357,00 €"), doc())
    assert v.field.status == FieldStatus.REJECTED and "support" in v.reason


def test_missing_and_bad_blocks() -> None:
    assert verify_claim(Claim(field="iban", value=None), doc()).field.status == FieldStatus.MISSING
    v = verify_claim(Claim(field="iban", value="DE89", block_ids=[42], quote="IBAN DE89"), doc())
    assert v.field.status == FieldStatus.REJECTED


def test_value_supported_variants() -> None:
    assert value_supported("currency", "EUR", "Gesamtbetrag: 357,00 €")
    assert value_supported("price_interval", "year", "EUR 99.00 per year")
    assert value_supported("auto_renewal", "yes", "renews automatically")
    assert value_supported("term", "24 months", "initial term is twenty-four (24) months")
    assert not value_supported("invoice_date", "18.04.2026", "Rechnungsdatum: 17.04.2026")
    assert value_supported("issuer_vat_id", "DE123456789", "USt-IdNr.: DE 123 456 789")
    assert quote_score("", "x") == 0.0


def test_collapse_keeps_best_and_marks_missing() -> None:
    fields = [
        ExtractedField(name="net_total", value="1", status=FieldStatus.REJECTED),
        ExtractedField(name="net_total", value="2", status=FieldStatus.VERIFIED, confidence=0.9),
        ExtractedField(name="line_item_net", value="5", status=FieldStatus.VERIFIED, confidence=0.9),
        ExtractedField(name="line_item_net", value="5,00", status=FieldStatus.VERIFIED, confidence=0.9),
    ]
    out = collapse(fields, ("net_total", "line_item_net", "iban"))
    assert [f.value for f in out if f.name == "net_total"] == ["2"]
    assert len([f for f in out if f.name == "line_item_net" and f.shown]) == 2
    assert next(f for f in out if f.name == "iban").status == FieldStatus.MISSING
