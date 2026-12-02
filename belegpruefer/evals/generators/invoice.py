"""Synthetic German invoices with known ground truth and deliberately injected errors.

Five layouts with different label wording, column order and placement of bank details.
Errors (each recorded as the rule-finding code the rule engine is expected to raise):

    totals_mismatch      gross total != net total + VAT
    vat_mismatch         VAT amount != net total x VAT rate
    invalid_vat_rate     VAT rate that does not exist in Germany (e.g. 17 %)
    missing_vat_id       neither VAT ID nor tax number printed (§14 (4) UStG)
    missing_service_date no date of supply / service period printed
    invalid_iban         IBAN with a broken checksum
    duplicate_invoice    same issuer, invoice number and amount as an earlier invoice
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from faker import Faker

from belegpruefer.evals.generators import GroundTruth, GTField, html_to_pdf, locate, make_iban

ERRORS = (
    "totals_mismatch",
    "vat_mismatch",
    "invalid_vat_rate",
    "missing_vat_id",
    "missing_service_date",
    "invalid_iban",
)

SERVICES = [
    ("Beratung Cloud-Migration (Stunden)", 12, 150), ("Wartungsvertrag Server (Monat)", 1, 480),
    ("Entwicklung Schnittstelle REST-API", 16, 95), ("Lizenz Projektmanagement-Software", 25, 12),
    ("Workshop Datenschutz", 1, 890), ("Reisekosten pauschal", 1, 145),
    ("Grafikdesign Logo und Briefpapier", 1, 650), ("Hosting Webseite (12 Monate)", 12, 19),
    ("Support-Stunden", 8, 85), ("Büromaterial", 40, 3.5), ("Druck Flyer A5 (1.000 Stück)", 1, 210),
    ("Übersetzung Vertrag DE-EN", 3200, 0.12), ("Schulung Mitarbeiter", 2, 720),
]  # fmt: skip

LAYOUTS: dict[str, dict[str, Any]] = {
    "classic": dict(number="Rechnungsnummer", date="Rechnungsdatum", service="Leistungsdatum",
                    net="Nettobetrag", vat="zzgl. {rate} % USt.", gross="Gesamtbetrag",
                    vat_id="USt-IdNr.", tax="Steuernummer", bank_in_footer=False, currency="€"),
    "compact": dict(number="Rechnung Nr.", date="Datum", service="Lieferdatum",
                    net="Summe netto", vat="Umsatzsteuer {rate} %", gross="Rechnungsbetrag",
                    vat_id="USt-ID", tax="St.-Nr.", bank_in_footer=True, currency="EUR"),
    "modern": dict(number="Beleg-Nr.", date="Ausgestellt am", service="Leistungszeitraum bis",
                   net="Zwischensumme (netto)", vat="MwSt. {rate} %", gross="Zu zahlen",
                   vat_id="Umsatzsteuer-ID", tax="Steuer-Nr.", bank_in_footer=False, currency="€"),
    "craft": dict(number="Rechnung", date="vom", service="Ausführungsdatum",
                  net="Netto", vat="+ {rate} % MwSt.", gross="Brutto",
                  vat_id="USt-IdNr", tax="Steuernummer", bank_in_footer=True, currency="€"),
    "agency": dict(number="Invoice / Rechnungs-Nr.", date="Rechnungsdatum", service="Leistungsdatum",
                   net="Gesamt netto", vat="Umsatzsteuer ({rate} %)", gross="Gesamt brutto",
                   vat_id="VAT ID", tax="Steuernummer", bank_in_footer=True, currency="EUR"),
}  # fmt: skip

CSS = """
body { font-family: sans-serif; font-size: 9.5pt; }
h1 { font-size: 18pt; margin: 0 0 8pt 0; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 3pt 4pt; border-bottom: 1px solid #bbb; text-align: left; }
th { background-color: #eeeeee; }
.small { font-size: 8pt; color: #444; }
.right { text-align: right; }
"""


def de_amount(value: Decimal, currency: str) -> str:
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {currency}"


@dataclass
class Party:
    name: str
    street: str
    city: str

    @property
    def address(self) -> str:
        return f"{self.street}, {self.city}"


def _party(fake: Faker) -> Party:
    return Party(fake.company(), fake.street_address(), f"{fake.postcode()} {fake.city()}")


def generate(
    idx: int, rng: random.Random, fake: Faker, *, errors: list[str] | None = None, duplicate_of: dict | None = None
) -> tuple[bytes, GroundTruth]:
    errors = list(errors or [])
    layout_name = rng.choice(sorted(LAYOUTS))
    L = LAYOUTS[layout_name]
    cur = L["currency"]
    issuer, recipient = _party(fake), _party(fake)
    inv_no = f"RE-{2026}-{rng.randint(1000, 9999)}"
    inv_date = date(2026, 1, 1) + timedelta(days=rng.randint(0, 330))
    service_date = inv_date - timedelta(days=rng.randint(0, 20))
    if duplicate_of:  # same issuer, number and items -> duplicate_invoice expected
        issuer = Party(**duplicate_of["issuer"])
        inv_no = duplicate_of["number"]
    vat_id = f"DE{rng.randint(100_000_000, 999_999_999)}"
    tax_no = f"{rng.randint(10, 99)}/{rng.randint(100, 999)}/{rng.randint(10000, 99999)}"
    show_vat_id = rng.random() < 0.7
    rate = rng.choice([19, 19, 19, 7])
    if duplicate_of:
        rate = duplicate_of["rate"]
    if "invalid_vat_rate" in errors:
        rate = rng.choice([16, 17, 20])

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
    iban = make_iban(rng, valid="invalid_iban" not in errors)
    payment = rng.choice(
        [
            "Zahlbar innerhalb von 14 Tagen ohne Abzug.",
            "Zahlungsziel: 30 Tage netto.",
            "Bitte überweisen Sie den Betrag bis zum " + (inv_date + timedelta(days=14)).strftime("%d.%m.%Y") + ".",
        ]
    )

    f: list[GTField] = []

    def add(name: str, value: str, anchor: str) -> None:
        f.append(GTField(name=name, value=value, anchor=anchor))

    # --- header -----------------------------------------------------------------------------
    issuer_block = f"<b>{issuer.name}</b><br/>{issuer.street}<br/>{issuer.city}"
    add("issuer_name", issuer.name, issuer.name)
    add("issuer_address", issuer.address, issuer.street)
    recipient_block = f"{recipient.name}<br/>{recipient.street}<br/>{recipient.city}"
    add("recipient_name", recipient.name, recipient.name)
    add("recipient_address", recipient.address, recipient.street)

    meta_rows = [f"{L['number']}: {inv_no}", f"{L['date']}: {inv_date:%d.%m.%Y}"]
    add("invoice_number", inv_no, meta_rows[0])
    add("invoice_date", inv_date.isoformat(), meta_rows[1])
    if "missing_service_date" not in errors:
        meta_rows.append(f"{L['service']}: {service_date:%d.%m.%Y}")
        add("service_date", service_date.isoformat(), meta_rows[-1])

    tax_rows = []
    if "missing_vat_id" not in errors:
        if show_vat_id:
            tax_rows.append(f"{L['vat_id']}: {vat_id}")
            add("issuer_vat_id", vat_id, tax_rows[-1])
        else:
            tax_rows.append(f"{L['tax']}: {tax_no}")
            add("issuer_tax_number", tax_no, tax_rows[-1])

    # --- items -------------------------------------------------------------------------------
    rows = "".join(
        f"<tr><td>{i}</td><td>{d}</td><td>{str(q).replace('.', ',')}</td>"
        f"<td>{de_amount(p, cur)}</td><td>{de_amount(n, cur)}</td></tr>"
        for i, (d, q, p, n) in enumerate(lines, start=1)
    )
    for _i, (d, _q, _p, n) in enumerate(lines, start=1):
        # anchor: description cell is unique per row; the amount sits on the same visual row
        add("line_item_net", str(n), f"ROW:{d}|{de_amount(n, cur)}")
    vat_label = L["vat"].format(rate=rate)
    totals = [
        (L["net"], de_amount(net, cur)),
        (vat_label, de_amount(vat, cur)),
        (L["gross"], de_amount(gross, cur)),
    ]
    add("net_total", str(net), f"{L['net']}: {totals[0][1]}")
    add("vat_rate", str(rate), vat_label)
    add("vat_amount", str(vat), f"{vat_label}: {totals[1][1]}")
    add("gross_total", str(gross), f"{L['gross']}: {totals[2][1]}")
    add("currency", "EUR", f"{L['gross']}: {totals[2][1]}")
    add("payment_terms", payment, payment)
    bank = f"Bankverbindung: IBAN {iban}"
    add("iban", iban.replace(" ", ""), f"IBAN {iban}")

    totals_html = "".join(f"<p class='right'>{k}: {v}</p>" for k, v in totals)
    tax_html = "<br/>".join(tax_rows)
    head_left, head_right = (
        (issuer_block, recipient_block) if layout_name in {"classic", "craft"} else (recipient_block, issuer_block)
    )
    html = f"""
<table><tr><td>{head_left}</td><td class='right'>{head_right}</td></tr></table>
<h1>Rechnung</h1>
<p>{"<br/>".join(meta_rows)}</p>
<table><tr><th>Pos.</th><th>Beschreibung</th><th>Menge</th><th>Einzelpreis</th><th>Netto</th></tr>{rows}</table>
{totals_html}
<p>{payment}</p>
{"" if L["bank_in_footer"] else f"<p>{bank}</p>"}
<p class='small'>{issuer.name} · {issuer.address}{"<br/>" + tax_html if tax_html else ""}
{("<br/>" + bank) if L["bank_in_footer"] else ""}</p>
"""
    expected = [e for e in errors if e in ERRORS]
    if duplicate_of:
        expected.append("duplicate_invoice")
    gt = GroundTruth(
        id=f"inv-{idx:04d}",
        doc_type="invoice",
        layout=layout_name,
        fields=f,
        errors=sorted(set(expected)),
        meta={
            "issuer": issuer.__dict__,
            "number": inv_no,
            "rate": rate,
            "items": [(d, str(q), str(p)) for d, q, p, _ in lines],
        },
    )
    pdf = html_to_pdf(html, CSS)
    locate(pdf, gt)
    return pdf, gt


def faker_de(seed: int) -> Faker:
    fake = Faker("de_DE")
    fake.seed_instance(seed)
    return fake
