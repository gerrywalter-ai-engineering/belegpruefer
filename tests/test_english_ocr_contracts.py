"""English invoices (UK/US rules), Mistral OCR block mapping and the CUAD helpers."""

from __future__ import annotations

import json
import random
from datetime import date

import pymupdf
import pytest

from belegpruefer.evals.generators import invoice_en
from belegpruefer.evals.real_contracts import party_names, us_date
from belegpruefer.normalize import canonical, parse_date, parse_days, parse_rate, values_match
from belegpruefer.pipeline import parsing, rules
from belegpruefer.schemas import ExtractedField, FieldStatus


def F(name: str, value: str) -> ExtractedField:
    return ExtractedField(name=name, value=value, confidence=0.95, status=FieldStatus.VERIFIED)


UK_OK = [
    F("invoice_number", "INV-10001"), F("invoice_date", "26 July 2026"), F("service_date", "20 July 2026"),
    F("issuer_name", "Palmer Group"), F("issuer_address", "Flat 7, Gemma Common, Teresastad L1A 4DJ"),
    F("issuer_vat_id", "GB 458 9356 26"), F("recipient_name", "Duncan Ltd"),
    F("recipient_address", "55 Vanessa Grove, Leeds LS1 4AP"), F("net_total", "£3,120.00"),
    F("vat_rate", "20"), F("vat_amount", "£624.00"), F("gross_total", "£3,744.00"), F("currency", "£"),
]  # fmt: skip
US_OK = [
    F("invoice_number", "US-55555"), F("invoice_date", "11/15/2026"), F("issuer_name", "Acme LLC"),
    F("issuer_address", "1 Main St, Austin, TX 78701"), F("recipient_name", "Globex Inc"),
    F("recipient_address", "9 Elm Rd, Denver, CO 80202"), F("net_total", "$1,000.00"),
    F("vat_rate", "8.875"), F("vat_amount", "$88.75"), F("gross_total", "$1,088.75"), F("currency", "USD"),
]  # fmt: skip


def codes(findings) -> set[str]:
    return {f.code for f in findings}


def test_region_detection() -> None:
    assert rules.detect_region(UK_OK) == "UK"
    assert rules.detect_region(US_OK) == "US"
    assert rules.detect_region([F("currency", "EUR")]) == "DE"
    assert rules.detect_region([F("currency", "GBP")]) == "UK"
    assert rules.detect_region([F("issuer_vat_id", "ATU12345678")]) == "DE"
    assert rules.detect_region([F("recipient_address", "9 Elm Rd, Denver, CO 80202")]) == "US"
    assert rules.detect_region([F("issuer_address", "1 High St, Leeds LS1 4AP")]) == "UK"


def test_clean_uk_and_us_invoices_raise_no_errors() -> None:
    assert not [f for f in rules.check_invoice(UK_OK) if f.severity == "error"]
    assert not [f for f in rules.check_invoice(US_OK) if f.severity == "error"]


def test_uk_rules() -> None:
    bad = [f for f in UK_OK if f.name not in ("issuer_vat_id", "service_date", "vat_rate")] + [F("vat_rate", "17.5")]
    found = rules.check_invoice(bad, region="UK")
    assert {"missing_vat_id", "missing_service_date", "invalid_vat_rate"} <= codes(found)
    assert "HMRC" in next(f for f in found if f.code == "missing_service_date").message


def test_us_rules() -> None:
    # No VAT ID, no tax point, no tax amount needed; an impossible sales tax rate is an error.
    minimal = [f for f in US_OK if f.name not in ("vat_rate", "vat_amount", "net_total", "recipient_address")]
    assert not [f for f in rules.check_invoice(minimal) if f.severity == "error"]
    found = rules.check_invoice([*US_OK[:-4], F("vat_rate", "15"), F("currency", "USD")], region="US")
    assert "invalid_vat_rate" in codes(found)
    mismatch = [f if f.name != "vat_amount" else F("vat_amount", "$90.00") for f in US_OK]
    assert "vat_mismatch" in codes(rules.check_invoice(mismatch))
    assert "sales tax" in next(f for f in rules.check_invoice(mismatch) if f.code == "vat_mismatch").message


def test_english_normalisation() -> None:
    assert parse_date("11/15/2026") == date(2026, 11, 15)  # US order detected (15 > 12)
    assert parse_date("03/04/2026", dayfirst=False) == date(2026, 3, 4)
    assert values_match("invoice_date", "03/04/2026", "2026-03-04")
    assert parse_rate("8.875 %") == parse_rate("8.875") and str(parse_rate("VAT @ 20%")) == "20"
    assert parse_days("sixty (60) days") == 60 and parse_days("90 calendar days") == 90
    assert canonical("notice_period", "ninety (90) days") == "90d"
    assert canonical("currency", "£") == "gbp" and canonical("currency", "US$") == "usd"


def test_notice_in_days_and_gdpr_scope() -> None:
    fields = [
        F("contract_start", "January 1, 2025"), F("term", "2 years"), F("notice_period", "ninety (90) days"),
        F("auto_renewal", "yes"), F("renewal_period", "1 year"), F("jurisdiction", "the State of New York"),
    ]  # fmt: skip
    found = rules.check_contract(fields, today=date(2026, 12, 1))
    deadline = next(f for f in found if f.code == "next_cancellation_deadline")
    # first term ends 2027-01-01, its 90-day deadline (2026-10-03) has passed -> renewed to 2028-01-01
    assert "2027-10-03" in deadline.message and "2028-01-01" in deadline.message
    assert "missing_dpa" not in codes(rules.contract_risks(fields))
    eu = [*fields[:-1], F("jurisdiction", "Germany")]
    assert "missing_dpa" in codes(rules.contract_risks(eu))
    us_cap = [F("liability_cap", "In no event shall liability exceed the total fees paid by Customer hereunder.")]
    assert "liability_capped_to_fees" in codes(rules.contract_risks(us_cap))


def test_english_generator_ground_truth_is_consistent() -> None:
    rng = random.Random(7)
    fakers = invoice_en.fakers_en(7)
    for layout_seed in range(6):
        pdf, gt = invoice_en.generate(layout_seed, rng, fakers, errors=["totals_mismatch"])
        assert gt.errors == ["totals_mismatch"] and all(f.bboxes for f in gt.fields)
        assert pymupdf.open(stream=pdf, filetype="pdf").page_count == 1
        region = gt.meta["region"]
        names = {f.name for f in gt.fields}
        assert ("issuer_vat_id" in names) == (region == "UK")
    iban, sort_code, account = invoice_en.make_gb_iban(random.Random(1))
    assert rules.iban_valid(iban) and len(account) == 8 and sort_code.count("-") == 2
    assert not rules.iban_valid(invoice_en.make_gb_iban(random.Random(1), valid=False)[0])


MISTRAL_PAGE = {
    "index": 0,
    "dimensions": {"dpi": 150, "width": 1240, "height": 1754},
    "blocks": [
        {"type": "title", "content": "# VAT INVOICE", "top_left_x": 100, "top_left_y": 100,
         "bottom_right_x": 500, "bottom_right_y": 140},
        {"type": "text", "content": "Invoice No.: INV-1\nInvoice Date: 1 May 2026", "top_left_x": 100,
         "top_left_y": 200, "bottom_right_x": 600, "bottom_right_y": 260},
        {"type": "table", "content": "| # | Description | Amount |\n|---|---|---|\n| 1 | Support | £80.00 |",
         "top_left_x": 100, "top_left_y": 300, "bottom_right_x": 1100, "bottom_right_y": 390},
        {"type": "image", "content": "", "top_left_x": 0, "top_left_y": 0, "bottom_right_x": 10, "bottom_right_y": 10},
    ],
}  # fmt: skip


def test_mistral_blocks_become_lines_in_pdf_points() -> None:
    lines = parsing.lines_from_mistral_page(MISTRAL_PAGE, 595.0, 842.0)
    texts = [t for _, t in lines]
    assert texts == ["VAT INVOICE", "Invoice No.: INV-1", "Invoice Date: 1 May 2026", "# | Description | Amount",
                     "1 | Support | £80.00"]  # fmt: skip
    (x0, y0, _x1, y1), _ = lines[1]
    assert x0 == pytest.approx(100 * 595 / 1240, abs=0.1) and y1 - y0 == pytest.approx(30 * 842 / 1754, abs=0.2)
    html = {"type": "table", "content": "<table><tr><td>Net</td><td>£80.00</td></tr></table>"}
    assert parsing._block_lines(html["content"]) == ["Net | £80.00"]
    normalized = {"blocks": [{"type": "text", "content": "Total", "top_left_x": 0.5, "top_left_y": 0.5,
                              "bottom_right_x": 0.6, "bottom_right_y": 0.52}]}  # fmt: skip
    ((box, _),) = parsing.lines_from_mistral_page(normalized, 600.0, 800.0)
    assert box[0] == pytest.approx(300.0) and box[1] == pytest.approx(400.0)


def test_mistral_engine_uses_cache_and_budget(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("BELEGPRUEFER_OCR", "mistral")
    monkeypatch.setenv("BELEGPRUEFER_OCR_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("BELEGPRUEFER_OCR_BUDGET_FILE", str(tmp_path / "ledger.json"))
    calls = []

    def fake_request(png: bytes) -> dict:
        calls.append(len(png))
        return {"model": "mistral-ocr-test", "pages": [MISTRAL_PAGE]}

    monkeypatch.setattr(parsing, "_mistral_request", fake_request)
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)  # an empty page = a scan without text layer
    pdf = doc.tobytes()
    first = parsing.parse_pdf(pdf)
    second = parsing.parse_pdf(pdf)
    assert first.source == "ocr" and first.ocr_engine == "mistral" and len(first.blocks) == 5
    assert second.blocks == first.blocks and len(calls) == 1  # second parse came from the cache
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    assert ledger["calls"] == 1 and ledger["spent_usd"] == pytest.approx(parsing.MISTRAL_COST_PER_PAGE)


def test_mistral_engine_respects_budget(tmp_path, monkeypatch) -> None:
    from belegpruefer.budget import BudgetExceeded

    monkeypatch.setenv("BELEGPRUEFER_OCR", "mistral")
    monkeypatch.setenv("BELEGPRUEFER_OCR_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("BELEGPRUEFER_OCR_BUDGET_FILE", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("BELEGPRUEFER_OCR_BUDGET_USD", "0.001")
    monkeypatch.setattr(parsing, "_mistral_request", lambda png: pytest.fail("must not be called"))
    doc = pymupdf.open()
    doc.new_page()
    with pytest.raises(BudgetExceeded):
        parsing.parse_pdf(doc.tobytes())


def test_cuad_helpers() -> None:
    assert us_date("2/10/14") == date(2014, 2, 10) and us_date("12/31/1999") == date(1999, 12, 31)
    assert us_date("Perpetual") is None
    assert party_names('PSiTech Corporation ("Licensor"); Empirical Ventures, Inc ("Licensee")') == [
        "PSiTech Corporation",
        "Empirical Ventures, Inc",
    ]


def test_region_from_amounts_tax_id_and_document_text() -> None:
    # a scan where the model found no currency field: symbols, EIN and wording still decide
    assert rules.detect_region([F("gross_total", "$1,088.75")]) == "US"
    assert rules.detect_region([F("gross_total", "£3,744.00")]) == "UK"
    assert rules.detect_region([F("issuer_tax_number", "12-3456789")]) == "US"
    assert rules.detect_region([], "INVOICE Bill To: Globex Sales Tax (8.25%) ACH routing") == "US"
    assert rules.detect_region([], "VAT INVOICE VAT Reg No. sort code 20-00-00") == "UK"
    assert rules.detect_region([], "Rechnung zzgl. 19 % USt. Steuernummer, Bill to") == "DE"
    assert rules.detect_region([], "") == "DE"


def test_recipient_address_in_a_right_aligned_block() -> None:
    from belegpruefer.pipeline import roles
    from belegpruefer.schemas import Block, ParsedDocument

    blocks = [
        Block(id=0, page=1, bbox=(50, 50, 200, 60), text="Acme Supplies Ltd"),
        Block(id=1, page=1, bbox=(420, 50, 545, 60), text="Globex Trading"),  # flush right, different widths
        Block(id=2, page=1, bbox=(50, 62, 180, 72), text="1 Mill Lane"),
        Block(id=3, page=1, bbox=(400, 62, 545, 72), text="22 Harbour Road"),
        Block(id=4, page=1, bbox=(50, 74, 170, 84), text="Leeds LS1 4AP"),
        Block(id=5, page=1, bbox=(430, 74, 545, 84), text="Bristol BS1 5TR"),
        Block(id=6, page=1, bbox=(50, 700, 545, 710), text="Acme Supplies Ltd · VAT Reg No. GB 123 4567 89"),
    ]
    doc = ParsedDocument(blocks=blocks, page_sizes=[(595, 842)], source="text_layer", sha256="x")
    fields = [F("issuer_name", "Acme Supplies Ltd"), F("recipient_name", "Globex Trading"),
              F("issuer_address", "1 Mill Lane, Leeds LS1 4AP"), F("recipient_address", "1 Mill Lane, Leeds LS1 4AP")]  # fmt: skip
    assert roles.fix_recipient_address(doc, fields)
    addr = next(f for f in fields if f.name == "recipient_address")
    assert addr.value == "22 Harbour Road, Bristol BS1 5TR"


def test_verifier_understands_english_contract_wording() -> None:
    from belegpruefer.normalize import durations
    from belegpruefer.pipeline.grounding import value_supported

    assert durations("renews for successive one (1) year terms unless notice is given ninety (90) days prior") == {
        "12m",
        "90d",
    }
    assert value_supported("notice_period", "60 days", "at least sixty (60) days prior to the end of the term")
    assert value_supported("renewal_period", "one (1) calendar year", "for one (1) additional calendar year")
    assert not value_supported("notice_period", "60 days", "within thirty (30) days")
    assert value_supported("contract_start", "September 7, 1999", "made as of this 7th day of September, 1999")
    assert value_supported("vat_rate", "8.875", "Sales Tax (8.875%)") and value_supported(
        "currency", "GBP", "£3,744.00"
    )


def test_model_risk_must_be_backed_by_its_quote() -> None:
    from belegpruefer.pipeline.run import risk_plausible
    from belegpruefer.schemas import Evidence, RiskFlag

    def flag(code: str, quote: str) -> RiskFlag:
        return RiskFlag(
            code=code, message="", source="model", evidence=[Evidence(page=1, bbox=(0, 0, 1, 1), quote=quote)]
        )

    assert not risk_plausible(
        flag("auto_renewal_over_12_months", "renews automatically for successive one (1) year terms")
    )
    assert risk_plausible(
        flag("auto_renewal_over_12_months", "renews automatically for additional two (2) year periods")
    )
    assert not risk_plausible(flag("liability_capped_to_fees", "neither party is liable for consequential damages"))
    assert risk_plausible(flag("liability_capped_to_fees", "liability shall not exceed the fees paid"))
    assert not risk_plausible(flag("unilateral_price_adjustment", "this agreement may be amended in writing"))
    assert risk_plausible(flag("missing_dpa", "anything"))


def test_two_digit_us_years_and_contract_sections() -> None:
    from belegpruefer.pipeline.extraction import CONTRACT_CHUNK_CHARS, chunk_blocks
    from belegpruefer.schemas import Block

    assert parse_date("7/1/98", dayfirst=False) == date(1998, 7, 1)
    assert parse_date("04-01-06", dayfirst=False) == date(2006, 4, 1)
    assert parse_date("sort code 20-00-00") is None
    blocks = [Block(id=i, page=1, bbox=(0, 0, 1, 1), text="x" * 500) for i in range(60)]
    assert len(chunk_blocks(blocks, CONTRACT_CHUNK_CHARS)) == 3
