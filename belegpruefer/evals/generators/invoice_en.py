"""Synthetic English invoices (UK and US) with known ground truth and injected errors.

UK invoices follow HMRC's VAT invoice rules: VAT registration number, tax point, VAT rate per
invoice (0, 5 or 20 %), amounts in GBP, bank details with sort code and IBAN. US invoices have
no VAT: sales tax set by state and city (or none), a Bill To block, ACH details and an EIN.

Errors (rule-finding codes the rule engine is expected to raise):

    UK and US   totals_mismatch, vat_mismatch (VAT or sales tax amount), invalid_vat_rate
    UK only     missing_vat_id, missing_service_date (tax point), invalid_iban
    both        duplicate_invoice (same issuer, number and amount as an earlier invoice)
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from faker import Faker

from belegpruefer.evals.generators import GroundTruth, GTField, html_to_pdf, locate

ERRORS_UK = (
    "totals_mismatch",
    "vat_mismatch",
    "invalid_vat_rate",
    "missing_vat_id",
    "missing_service_date",
    "invalid_iban",
)
ERRORS_US = ("totals_mismatch", "vat_mismatch", "invalid_vat_rate")

SERVICES = [
    ("Cloud migration consulting (hours)", 12, 140), ("Server maintenance (monthly)", 1, 450),
    ("REST API integration development", 16, 90), ("Project management software licence", 25, 11),
    ("Data protection workshop", 1, 820), ("Travel expenses (flat rate)", 1, 130),
    ("Logo and stationery design", 1, 600), ("Website hosting (12 months)", 12, 18),
    ("Support hours", 8, 80), ("Office supplies", 40, 3.2), ("Flyer printing A5 (1,000 pcs)", 1, 190),
    ("Contract translation EN-DE (words)", 3200, 0.11), ("Staff training day", 2, 680),
    ("Penetration test (fixed fee)", 1, 2400), ("Bookkeeping services (monthly)", 1, 350),
]  # fmt: skip

LAYOUTS: dict[str, dict[str, Any]] = {
    "uk_classic": dict(region="UK", title="VAT INVOICE", number="Invoice No.", date="Invoice Date",
                       service="Tax Point", net="Subtotal", vat="VAT @ {rate}%", gross="Total Due",
                       bill_to="Invoice to", date_style="long", bank_in_footer=True),
    "uk_modern": dict(region="UK", title="Invoice", number="Invoice #", date="Date of issue",
                      service="Date of supply", net="Net amount", vat="VAT ({rate}%)", gross="Amount due (GBP)",
                      bill_to="Billed to", date_style="slash", bank_in_footer=False),
    "uk_trade": dict(region="UK", title="Tax Invoice", number="Invoice number", date="Invoice date",
                     service="Supply date", net="Total excl. VAT", vat="VAT {rate}%", gross="Total incl. VAT",
                     bill_to="Customer", date_style="long", bank_in_footer=True),
    "us_standard": dict(region="US", title="INVOICE", number="Invoice #", date="Invoice Date",
                        service="Service Date", net="Subtotal", vat="Sales Tax ({rate}%)", gross="Total Due",
                        bill_to="Bill To", date_style="us_slash", bank_in_footer=True),
    "us_service": dict(region="US", title="Invoice", number="Invoice No.", date="Date",
                       service="Service period ending", net="Subtotal", vat="Tax {rate}%", gross="Balance Due",
                       bill_to="Billed To", date_style="us_long", bank_in_footer=False),
}  # fmt: skip

UK_RATES = [20, 20, 20, 5]
UK_BAD_RATES = [17.5, 15, 19]
US_RATES = [6, 6.25, 7, 8.25, 8.875, 9.5]
US_BAD_RATES = [14, 15, 18]

CSS = """
body { font-family: sans-serif; font-size: 9.5pt; }
h1 { font-size: 18pt; margin: 0 0 8pt 0; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 3pt 4pt; border-bottom: 1px solid #bbb; text-align: left; }
th { background-color: #eeeeee; }
.small { font-size: 8pt; color: #444; }
.right { text-align: right; }
"""


def en_amount(value: Decimal, symbol: str) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}{symbol}{abs(value):,.2f}"


def fmt_date(d: date, style: str) -> str:
    if style == "long":
        return f"{d.day} {d:%B %Y}"
    if style == "slash":
        return f"{d:%d/%m/%Y}"
    if style == "us_slash":
        return f"{d:%m/%d/%Y}"
    return f"{d:%B} {d.day}, {d.year}"


def fmt_rate(rate: Decimal) -> str:
    s = f"{rate:f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


@dataclass
class Party:
    name: str
    street: str
    city: str

    @property
    def address(self) -> str:
        return f"{self.street}, {self.city}"


def _party(fake: Faker, region: str) -> Party:
    street = fake.street_address().replace("\n", ", ")
    if region == "UK":
        city = f"{fake.city()} {fake.postcode()}"
    else:
        city = f"{fake.city()}, {fake.state_abbr(include_territories=False)} {fake.zipcode()}"
    return Party(fake.company().replace("\n", " "), street, city)


def make_gb_iban(rng: random.Random, valid: bool = True) -> tuple[str, str, str]:
    """(IBAN in groups of four, sort code, account number) for a UK account."""
    bank = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(4))
    sort = "".join(str(rng.randint(0, 9)) for _ in range(6))
    account = "".join(str(rng.randint(0, 9)) for _ in range(8))
    bban = bank + sort + account
    numeric = "".join(str(int(c, 36)) for c in bban + "GB00")
    check = 98 - int(numeric) % 97
    if not valid:
        check = (check + rng.randint(1, 50)) % 97 or 7
    raw = f"GB{check:02d}{bban}"
    return " ".join(raw[i : i + 4] for i in range(0, len(raw), 4)), f"{sort[:2]}-{sort[2:4]}-{sort[4:]}", account


def generate(
    idx: int,
    rng: random.Random,
    fakers: dict[str, Faker],
    *,
    errors: list[str] | None = None,
    duplicate_of: dict | None = None,
    prefix: str = "en-inv",
) -> tuple[bytes, GroundTruth]:
    errors = list(errors or [])
    layout_name = duplicate_of["layout"] if duplicate_of else rng.choice(sorted(LAYOUTS))
    L = LAYOUTS[layout_name]
    region = L["region"]
    errors = [e for e in errors if e in (ERRORS_UK if region == "UK" else ERRORS_US)]
    fake = fakers[region]
    sym, cur = ("£", "GBP") if region == "UK" else ("$", "USD")
    issuer, recipient = _party(fake, region), _party(fake, region)
    inv_no = f"{'INV' if region == 'UK' else 'US'}-{rng.randint(10000, 99999)}"
    inv_date = date(2026, 1, 1) + timedelta(days=rng.randint(0, 330))
    service_date = inv_date - timedelta(days=rng.randint(0, 20))
    if duplicate_of:
        issuer = Party(**duplicate_of["issuer"])
        inv_no = duplicate_of["number"]
    rates = UK_RATES if region == "UK" else US_RATES
    rate = Decimal(str(duplicate_of["rate"])) if duplicate_of else Decimal(str(rng.choice(rates)))
    if "invalid_vat_rate" in errors:
        rate = Decimal(str(rng.choice(UK_BAD_RATES if region == "UK" else US_BAD_RATES)))

    if duplicate_of:
        items = [(d, Decimal(q), Decimal(p)) for d, q, p in duplicate_of["items"]]
    else:
        chosen = rng.sample(SERVICES, rng.randint(1, 4))
        items = [(d, Decimal(q if q > 1 else rng.choice([1, 1, 2, 3])), Decimal(str(p))) for d, q, p in chosen]
    lines = [(d, q, p, (q * p).quantize(Decimal("0.01"))) for d, q, p in items]
    net = sum((n for *_, n in lines), Decimal("0"))
    vat = (net * rate / 100).quantize(Decimal("0.01"))
    if "vat_mismatch" in errors:
        vat = vat + Decimal(rng.choice(["1.00", "10.00", "-5.00", "0.50"]))
    gross = net + vat
    if "totals_mismatch" in errors:
        gross = gross + Decimal(rng.choice(["10.00", "100.00", "-20.00", "0.90"]))
    ds = L["date_style"]
    due = inv_date + timedelta(days=30)
    payment = rng.choice(
        [
            "Payment terms: Net 30.",
            "Payment is due within 14 days of the invoice date.",
            f"Please pay by {fmt_date(due, ds)}.",
        ]
    )

    f: list[GTField] = []

    def add(name: str, value: str, anchor: str) -> None:
        f.append(GTField(name=name, value=value, anchor=anchor))

    issuer_block = f"<b>{issuer.name}</b><br/>{issuer.street}<br/>{issuer.city}"
    add("issuer_name", issuer.name, issuer.name)
    add("issuer_address", issuer.address, issuer.street)
    recipient_block = f"{L['bill_to']}:<br/>{recipient.name}<br/>{recipient.street}<br/>{recipient.city}"
    add("recipient_name", recipient.name, recipient.name)
    add("recipient_address", recipient.address, recipient.street)

    meta_rows = [f"{L['number']}: {inv_no}", f"{L['date']}: {fmt_date(inv_date, ds)}"]
    add("invoice_number", inv_no, meta_rows[0])
    add("invoice_date", inv_date.isoformat(), meta_rows[1])
    show_service = region == "UK" and "missing_service_date" not in errors
    if region == "US" and rng.random() < 0.5:
        show_service = True  # optional on US invoices
    if show_service:
        meta_rows.append(f"{L['service']}: {fmt_date(service_date, ds)}")
        add("service_date", service_date.isoformat(), meta_rows[-1])

    footer_rows: list[str] = []
    if region == "UK":
        if "missing_vat_id" not in errors:
            digits = f"{rng.randint(100_000_000, 999_999_999)}"
            vat_id = f"GB{digits}"
            shown = f"GB {digits[:3]} {digits[3:7]} {digits[7:]}"
            footer_rows.append(f"VAT Reg No. {shown}")
            add("issuer_vat_id", vat_id, footer_rows[-1])
        footer_rows.append(f"Registered in England and Wales, Company No. {rng.randint(1_000_000, 9_999_999):08d}")
        iban, sort_code, account = make_gb_iban(rng, valid="invalid_iban" not in errors)
        bank = f"Bank details: Sort code {sort_code} · Account no. {account} · IBAN {iban}"
        add("iban", iban.replace(" ", ""), f"IBAN {iban}")
    else:
        ein = f"{rng.randint(10, 99)}-{rng.randint(1_000_000, 9_999_999)}"
        footer_rows.append(f"EIN: {ein}")
        add("issuer_tax_number", ein, footer_rows[-1])
        bank = (
            f"Payment details: ACH routing no. {rng.randint(10_000_000, 99_999_999)}{rng.randint(0, 9)} · "
            f"Account no. {rng.randint(10**9, 10**10 - 1)}"
        )

    rows = "".join(
        f"<tr><td>{i}</td><td>{d}</td><td>{q}</td><td>{en_amount(p, sym)}</td><td>{en_amount(n, sym)}</td></tr>"
        for i, (d, q, p, n) in enumerate(lines, start=1)
    )
    for d, _q, _p, n in lines:
        add("line_item_net", str(n), f"ROW:{d}|{en_amount(n, sym)}")
    vat_label = L["vat"].format(rate=fmt_rate(rate))
    totals = [(L["net"], en_amount(net, sym)), (vat_label, en_amount(vat, sym)), (L["gross"], en_amount(gross, sym))]
    add("net_total", str(net), f"{L['net']}: {totals[0][1]}")
    add("vat_rate", fmt_rate(rate), vat_label)
    add("vat_amount", str(vat), f"{vat_label}: {totals[1][1]}")
    add("gross_total", str(gross), f"{L['gross']}: {totals[2][1]}")
    add("currency", cur, f"{L['gross']}: {totals[2][1]}")
    add("payment_terms", payment, payment)

    totals_html = "".join(f"<p class='right'>{k}: {v}</p>" for k, v in totals)
    head_left, head_right = (
        (issuer_block, recipient_block)
        if layout_name in {"uk_classic", "us_standard"}
        else (recipient_block, issuer_block)
    )
    footer = "<br/>".join(footer_rows)
    html = f"""
<table><tr><td>{head_left}</td><td class='right'>{head_right}</td></tr></table>
<h1>{L["title"]}</h1>
<p>{"<br/>".join(meta_rows)}</p>
<table><tr><th>#</th><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr>{rows}</table>
{totals_html}
<p>{payment}</p>
{"" if L["bank_in_footer"] else f"<p>{bank}</p>"}
<p class='small'>{issuer.name} · {issuer.address}<br/>{footer}
{("<br/>" + bank) if L["bank_in_footer"] else ""}</p>
"""
    expected = sorted(set(errors) | ({"duplicate_invoice"} if duplicate_of else set()))
    gt = GroundTruth(
        id=f"{prefix}-{idx:04d}",
        doc_type="invoice",
        layout=layout_name,
        fields=f,
        errors=expected,
        meta={
            "region": region,
            "layout": layout_name,
            "issuer": issuer.__dict__,
            "number": inv_no,
            "rate": str(rate),
            "items": [(d, str(q), str(p)) for d, q, p, _ in lines],
        },
    )
    pdf = html_to_pdf(html, CSS)
    locate(pdf, gt)
    return pdf, gt


def fakers_en(seed: int) -> dict[str, Faker]:
    uk, us = Faker("en_GB"), Faker("en_US")
    uk.seed_instance(seed)
    us.seed_instance(seed + 1)
    return {"UK": uk, "US": us}
