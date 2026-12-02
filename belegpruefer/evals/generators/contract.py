"""Synthetic SaaS agreements (English) with known terms and deliberately placed risks.

Expected risk-flag codes:
    auto_renewal_over_12_months   renews automatically for more than 12 months at a time
    unilateral_price_adjustment   provider may change prices without a termination right
    liability_capped_to_fees      provider liability limited to the fees of the last 12 months
    missing_dpa                   no data processing agreement is part of the contract
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from faker import Faker

from belegpruefer.evals.generators import GroundTruth, GTField, html_to_pdf, locate

WORDS = {1: "one", 3: "three", 6: "six", 12: "twelve", 18: "eighteen", 24: "twenty-four", 36: "thirty-six"}

CSS = """
body { font-family: serif; font-size: 10pt; }
h1 { font-size: 15pt; text-align: center; }
h2 { font-size: 11pt; margin: 10pt 0 3pt 0; }
p { margin: 0 0 5pt 0; text-align: justify; }
"""

FILLER = [
    ("Services", "The Provider makes the software platform described in Annex 1 available to the Customer via the internet. The Provider operates the platform in data centres within the European Union and maintains backups at least once per day. The Customer receives the right to use the platform for its internal business purposes for the duration of this Agreement."),
    ("Availability and Support", "The Provider targets an availability of 99.5 % per calendar month, excluding announced maintenance windows. Support requests can be submitted by e-mail on business days between 9:00 and 17:00 CET. Critical incidents are acknowledged within four business hours."),
    ("Customer Obligations", "The Customer keeps its access credentials confidential and informs the Provider without delay of any unauthorised use. The Customer is responsible for the content it uploads and ensures that it has the necessary rights to that content."),
    ("Confidentiality", "Each party keeps confidential all information of the other party that is marked as confidential or that should reasonably be understood to be confidential. This obligation survives the end of this Agreement for three years."),
    ("Intellectual Property", "All rights in the platform remain with the Provider. The Customer retains all rights in its data. The Provider may use anonymised and aggregated usage statistics to improve the platform."),
    ("Warranties", "The Provider warrants that the platform substantially conforms to the documentation. In the case of defects, the Provider will remedy the defect within a reasonable period. Further warranty claims are governed by statutory law."),
    ("Termination for Cause", "Either party may terminate this Agreement for good cause without notice. Good cause exists in particular if the other party materially breaches this Agreement and does not remedy the breach within thirty days of written notice."),
    ("Miscellaneous", "Amendments to this Agreement must be made in writing. Should any provision of this Agreement be invalid, the validity of the remaining provisions remains unaffected. The parties will replace the invalid provision with a valid provision that comes as close as possible to its economic purpose."),
]  # fmt: skip

LAWS = [
    ("Germany", "Frankfurt am Main"),
    ("Germany", "Munich"),
    ("Austria", "Vienna"),
    ("the Netherlands", "Amsterdam"),
    ("England and Wales", "London"),
]


def _months(n: int, rng: random.Random) -> str:
    return f"{WORDS[n]} ({n}) months" if n in WORDS and rng.random() < 0.5 else f"{n} months"


def generate(idx: int, rng: random.Random, fake: Faker) -> tuple[bytes, GroundTruth]:
    provider = fake.company()
    customer = fake.company()
    while customer == provider:
        customer = fake.company()
    p_addr, c_addr = fake.city(), fake.city()
    start = date(2025, 1, 1) + timedelta(days=rng.randint(0, 700))
    term = rng.choice([12, 12, 24, 36])
    minimum = rng.choice([term, 12, 6]) if term > 12 else term
    auto = rng.random() < 0.7
    renewal = rng.choice([12, 12, 24, 36]) if auto else None
    notice = rng.choice([1, 3, 3, 6])
    fee = rng.choice([49, 99, 149, 299, 490, 1200, 2400, 4800])
    interval = rng.choice(["month", "year"])
    unilateral = rng.random() < 0.4
    capped_to_fees = rng.random() < 0.5
    dpa = rng.random() < 0.65
    law, court = rng.choice(LAWS)

    f: list[GTField] = []
    risks: list[str] = []

    def add(name: str, value: str, anchor: str) -> None:
        f.append(GTField(name=name, value=value, anchor=anchor))

    intro = (
        f"This Software as a Service Agreement is entered into between {provider}, {p_addr} "
        f'(the "Provider") and {customer}, {c_addr} (the "Customer").'
    )
    add("party", provider, provider)
    add("party", customer, customer)

    eff = f'This Agreement takes effect on {start:%B} {start.day}, {start.year} (the "Effective Date").'
    add("contract_start", start.isoformat(), f"takes effect on {start:%B} {start.day}, {start.year}")
    term_s = f"The initial term of this Agreement is {_months(term, rng)} from the Effective Date."
    add("term", f"{term} months", term_s)
    min_s = f"The minimum term is {_months(minimum, rng)}."
    add("minimum_term", f"{minimum} months", min_s)
    if auto:
        assert renewal is not None
        ren_s = (
            f"After the initial term, this Agreement renews automatically for successive periods of "
            f"{_months(renewal, rng)} unless it is terminated in accordance with this section."
        )
        add("auto_renewal", "yes", ren_s)
        add("renewal_period", f"{renewal} months", ren_s)
        if renewal > 12:
            risks.append("auto_renewal_over_12_months")
    else:
        ren_s = "This Agreement ends at the end of the initial term and does not renew automatically."
        add("auto_renewal", "no", ren_s)
    notice_s = (
        f"Either party may terminate this Agreement with {_months(notice, rng)}' notice to the end of the current term."
    )
    add("notice_period", f"{notice} months", notice_s)

    fee_s = f"The Customer pays a fee of EUR {fee:,}.00 per {interval}, plus statutory VAT."
    add("price_amount", f"{fee}.00", fee_s)
    add("price_interval", interval, fee_s)
    if unilateral:
        adj = "The Provider may adjust the fees at any time by giving thirty days' written notice."
        risks.append("unilateral_price_adjustment")
    else:
        adj = (
            "The Provider may adjust the fees once per contract year by up to 3 %; in that case the "
            "Customer may terminate this Agreement within thirty days of receiving the notice."
        )
    add("price_adjustment_clause", adj, adj)

    if capped_to_fees:
        liab = (
            "The Provider's total liability under this Agreement is limited to the fees paid by the "
            "Customer in the twelve months preceding the claim."
        )
        risks.append("liability_capped_to_fees")
    else:
        liab = (
            "The Provider is liable without limitation for intent and gross negligence; in all other cases "
            "the Provider's liability is limited to EUR 250,000 per claim."
        )
    add("liability_cap", liab, liab)
    law_s = f"This Agreement is governed by the laws of {law}. The courts of {court} have exclusive jurisdiction."
    add("jurisdiction", law, law_s)
    if dpa:
        dpa_s = "Annex 2 (Data Processing Agreement pursuant to Art. 28 GDPR) forms part of this Agreement."
        add("dpa_present", "yes", dpa_s)
    else:
        dpa_s = ""
        risks.append("missing_dpa")

    sections = [
        ("Term and Termination", f"<p>{eff}</p><p>{term_s} {min_s}</p><p>{ren_s}</p><p>{notice_s}</p>"),
        ("Fees", f"<p>{fee_s} Invoices are due within fourteen days.</p><p>{adj}</p>"),
        ("Liability", f"<p>{liab}</p><p>Liability under mandatory product liability law remains unaffected.</p>"),
        ("Governing Law", f"<p>{law_s}</p>"),
    ]
    filler = rng.sample(FILLER, rng.randint(5, len(FILLER)))
    body = [(t, f"<p>{x}</p>") for t, x in filler] + sections
    rng.shuffle(body)
    if dpa_s:
        body.append(("Annexes", f"<p>Annex 1 (Service Description) forms part of this Agreement. {dpa_s}</p>"))
    else:
        body.append(("Annexes", "<p>Annex 1 (Service Description) forms part of this Agreement.</p>"))
    html = f"<h1>Software as a Service Agreement</h1><p>{intro}</p>" + "".join(
        f"<h2>§ {i} {t}</h2>{x}" for i, (t, x) in enumerate(body, start=1)
    )
    html += (
        f"<p>{p_addr}, {start - timedelta(days=rng.randint(3, 20)):%d.%m.%Y}</p>"
        f"<p>For the Provider: ______________________ &nbsp;&nbsp; For the Customer: ______________________</p>"
    )
    gt = GroundTruth(
        id=f"con-{idx:04d}",
        doc_type="contract",
        layout="saas",
        fields=f,
        risks=sorted(risks),
        meta={"start": start.isoformat(), "term": term, "auto": auto, "renewal": renewal, "notice": notice},
    )
    pdf = html_to_pdf(html, CSS)
    locate(pdf, gt)
    return pdf, gt


def faker_en(seed: int) -> Faker:
    fake = Faker("en_GB")
    fake.seed_instance(seed)
    return fake
