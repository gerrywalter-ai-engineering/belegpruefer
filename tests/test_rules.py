from __future__ import annotations

from datetime import date

import pytest

from belegpruefer.pipeline import rules
from belegpruefer.schemas import Evidence, ExtractedField, FieldStatus


def F(name: str, value: str | None, status: FieldStatus = FieldStatus.VERIFIED) -> ExtractedField:
    ev = [Evidence(page=1, bbox=(0, 0, 10, 10), quote=value or "")] if value else []
    return ExtractedField(
        name=name, value=value, status=status if value else FieldStatus.MISSING, confidence=0.95, evidence=ev
    )


VALID_IBAN = "DE89 3704 0044 0532 0130 00"


def good_invoice(**over: str | None) -> list[ExtractedField]:
    base: dict[str, str | None] = {
        "invoice_number": "RE-1",
        "invoice_date": "01.02.2026",
        "service_date": "31.01.2026",
        "issuer_name": "Muster GmbH",
        "issuer_address": "Weg 1, 12345 Ort",
        "issuer_vat_id": "DE123456789",
        "issuer_tax_number": None,
        "recipient_name": "Kunde AG",
        "recipient_address": "Str. 2, 54321 Stadt",
        "net_total": "100,00 €",
        "vat_rate": "19",
        "vat_amount": "19,00 €",
        "gross_total": "119,00 €",
        "iban": VALID_IBAN,
    }
    base.update(over)
    return [F(k, v) for k, v in base.items()] + [F("line_item_net", "60,00 €"), F("line_item_net", "40,00 €")]


def codes(findings: list[rules.RuleFinding]) -> set[str]:
    return {f.code for f in findings}


def test_clean_invoice_has_no_findings() -> None:
    assert rules.check_invoice(good_invoice()) == []


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"gross_total": "129,00 €"}, "totals_mismatch"),
        ({"vat_amount": "18,00 €", "gross_total": "118,00 €"}, "vat_mismatch"),
        ({"vat_rate": "17", "vat_amount": "17,00 €", "gross_total": "117,00 €"}, "invalid_vat_rate"),
        ({"issuer_vat_id": None}, "missing_vat_id"),
        ({"service_date": None}, "missing_service_date"),
        ({"invoice_number": None}, "missing_invoice_number"),
        ({"issuer_vat_id": "DE12345"}, "invalid_vat_id_format"),
        ({"iban": "DE00 3704 0044 0532 0130 00"}, "invalid_iban"),
        ({"net_total": "90,00 €", "vat_amount": "17,10 €", "gross_total": "107,10 €"}, "line_items_mismatch"),
    ],
)
def test_each_invoice_rule(over: dict[str, str | None], code: str) -> None:
    assert code in codes(rules.check_invoice(good_invoice(**over)))


def test_tax_number_satisfies_vat_id_requirement() -> None:
    assert "missing_vat_id" not in codes(
        rules.check_invoice(good_invoice(issuer_vat_id=None, issuer_tax_number="12/345/67890"))
    )


def test_unverified_and_rejected_fields_are_ignored() -> None:
    fields = good_invoice()
    for f in fields:
        if f.name == "gross_total":
            f.status = FieldStatus.REJECTED
    assert "missing_gross_total" in codes(rules.check_invoice(fields))


def test_duplicate_detection() -> None:
    reg = rules.DuplicateRegistry()
    assert "duplicate_invoice" not in codes(rules.check_invoice(good_invoice(), registry=reg, doc_id="a"))
    assert "duplicate_invoice" not in codes(
        rules.check_invoice(good_invoice(), registry=reg, doc_id="a")
    )  # same doc again
    assert "duplicate_invoice" in codes(rules.check_invoice(good_invoice(), registry=reg, doc_id="b"))
    assert "duplicate_invoice" not in codes(
        rules.check_invoice(good_invoice(invoice_number="RE-2"), registry=reg, doc_id="c")
    )


def test_partial_amounts_skip_math_checks() -> None:
    found = codes(rules.check_invoice(good_invoice(vat_amount=None)))
    assert "totals_mismatch" not in found and "vat_mismatch" not in found


@pytest.mark.parametrize(
    ("iban", "ok"),
    [
        (VALID_IBAN, True),
        ("GB82 WEST 1234 5698 7654 32", True),
        ("DE89 3704", False),
        ("XX", False),
        ("DE88 3704 0044 0532 0130 00", False),
    ],
)
def test_iban(iban: str, ok: bool) -> None:
    assert rules.iban_valid(iban) is ok


@pytest.mark.parametrize(
    ("vat", "ok"),
    [("DE123456789", True), ("ATU12345678", True), ("DE1234", False), ("X1", False), ("de 123.456.789", True)],
)
def test_vat_id(vat: str, ok: bool) -> None:
    assert rules.vat_id_valid(vat) is ok


def test_add_months_clamps_day() -> None:
    assert rules.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert rules.add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)


def contract(**over: str | None) -> list[ExtractedField]:
    base: dict[str, str | None] = {
        "contract_start": "January 1, 2025",
        "term": "12 months",
        "notice_period": "3 months",
        "auto_renewal": "yes",
        "renewal_period": "12 months",
        "price_adjustment_clause": "Fee changes require the agreement of both parties.",
        "liability_cap": "Liability is limited to EUR 250,000 per claim.",
        "dpa_present": "yes",
    }
    base.update(over)
    return [F(k, v) for k, v in base.items()]


def test_deadline_rolls_over_renewals() -> None:
    found = rules.check_contract(contract(), today=date(2026, 12, 1))
    assert found[0].code == "next_cancellation_deadline"
    assert "2027-10-01" in found[0].message and "2028-01-01" in found[0].message


def test_deadline_without_renewal_period_uses_term() -> None:
    found = rules.check_contract(contract(renewal_period=None), today=date(2026, 12, 1))
    assert found[0].code == "next_cancellation_deadline"


def test_contract_ended_without_renewal() -> None:
    found = rules.check_contract(contract(auto_renewal="no"), today=date(2026, 12, 1))
    assert found[0].code == "contract_ended"


def test_deadline_unknown() -> None:
    assert rules.check_contract(contract(term=None))[0].code == "deadline_unknown"


def test_contract_risks() -> None:
    risky = contract(
        renewal_period="24 months",
        price_adjustment_clause="The Provider may adjust the fees at any time by giving thirty days' notice.",
        liability_cap="The Provider's total liability is limited to the fees paid in the last twelve months.",
        dpa_present=None,
    )
    assert {r.code for r in rules.contract_risks(risky)} == {
        "auto_renewal_over_12_months",
        "unilateral_price_adjustment",
        "liability_capped_to_fees",
        "missing_dpa",
    }
    assert rules.contract_risks(contract()) == []


def test_price_adjustment_with_termination_right_is_fine() -> None:
    clause = "The Provider may adjust the fees once per year; the Customer may terminate within thirty days."
    assert rules.contract_risks(contract(price_adjustment_clause=clause)) == []


def test_missing_vat_rate_is_a_warning_when_vat_amount_present() -> None:
    found = {f.code: f.severity for f in rules.check_invoice(good_invoice(vat_rate=None))}
    assert found["missing_vat_rate"] == "warning"
    found = {f.code: f.severity for f in rules.check_invoice(good_invoice(vat_rate=None, vat_amount=None))}
    assert found["missing_vat_rate"] == "error"


def test_missing_service_date_is_a_warning() -> None:
    found = {f.code: f.severity for f in rules.check_invoice(good_invoice(service_date=None))}
    assert found["missing_service_date"] == "warning"


@pytest.mark.parametrize(
    ("vat", "ok"), [("GB123456789", True), ("CHE123456789MWST", True), ("NO123456789", True), ("N1", False)]
)
def test_more_vat_id_countries(vat: str, ok: bool) -> None:
    assert rules.vat_id_valid(vat) is ok
