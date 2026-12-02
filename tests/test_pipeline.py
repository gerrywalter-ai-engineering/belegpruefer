from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from belegpruefer.budget import Budget, BudgetExceeded
from belegpruefer.llm import ScriptedLLM, estimate_tokens
from belegpruefer.pipeline import extraction
from belegpruefer.pipeline.parsing import merge_rows, parse_pdf
from belegpruefer.pipeline.run import Options, process_parsed
from belegpruefer.schemas import FieldStatus, ParsedDocument


def oracle_claims(doc: ParsedDocument, gt: Any) -> dict[str, Any]:
    """Claims a perfect model would return: value, the block that holds it, and a real quote."""
    claims = []
    for g in gt.fields:
        if g.name == "line_item_net":
            amount = g.anchor.split("|", 1)[1].split(" ")[0]
            block = next(b for b in doc.blocks if amount in b.text and "|" in b.text)
            claims.append({"field": g.name, "value": amount, "block_ids": [block.id], "quote": amount})
            continue
        needle = g.anchor[:25]
        block = next((b for b in doc.blocks if needle in b.text), None) or next(
            b for b in doc.blocks if g.anchor.split()[0] in b.text
        )
        claims.append(
            {
                "field": g.name,
                "value": g.value
                if g.name not in {"invoice_date", "service_date"}
                else next(t for t in block.text.split() if t.count(".") == 2).rstrip("."),
                "block_ids": [block.id],
                "quote": block.text,
            }
        )
    return {"claims": claims}


def test_parse_generated_invoice(invoice_pdf: tuple[bytes, Any]) -> None:
    pdf, _gt = invoice_pdf
    doc = parse_pdf(pdf)
    assert doc.source == "text_layer" and len(doc.blocks) > 15
    assert [b.id for b in doc.blocks] == list(range(len(doc.blocks)))
    assert any(" | " in b.text for b in doc.blocks)  # table rows merged


def test_merge_rows_keeps_two_columns_apart() -> None:
    lines = [
        ((10, 10, 50, 20), "Left"),
        ((300, 10, 400, 20), "Right"),
        ((10, 40, 30, 50), "1"),
        ((40, 40, 100, 50), "Item"),
        ((200, 40, 260, 50), "9,00"),
    ]
    out = merge_rows(lines)
    assert [t for _, t in out] == ["Left", "Right", "1 | Item | 9,00"]


def test_pipeline_end_to_end_with_perfect_model(invoice_pdf: tuple[bytes, Any]) -> None:
    pdf, gt = invoice_pdf
    doc = parse_pdf(pdf)
    llm = ScriptedLLM({"extract": oracle_claims(doc, gt)})
    res = process_parsed(doc, llm, Options(classify="heuristic", today=date(2026, 12, 1)))
    assert res.doc_type == "invoice"
    shown = {f.name for f in res.fields if f.shown}
    assert {"invoice_number", "gross_total", "iban", "net_total"} <= shown
    assert all(f.evidence for f in res.fields if f.shown)
    assert set(gt.errors) <= {f.code for f in res.findings}


def test_invented_value_is_rejected_and_retried(invoice_pdf: tuple[bytes, Any]) -> None:
    pdf, gt = invoice_pdf
    doc = parse_pdf(pdf)
    good = oracle_claims(doc, gt)
    bad = {"claims": [dict(c) for c in good["claims"]]}
    for c in bad["claims"]:
        if c["field"] == "iban":
            c["value"] = "DE00 0000 0000 0000 0000 00"
            c["quote"] = "IBAN DE00 0000 0000 0000 0000 00"
    retry_answer = {"claims": [c for c in good["claims"] if c["field"] == "iban"]}
    llm = ScriptedLLM({"extract": [bad, retry_answer]})
    res = process_parsed(doc, llm, Options(classify="heuristic"))
    assert len(llm.calls) == 2  # one retry
    assert "verified" in llm.calls[1][1][-1]["content"]  # feedback names the problem
    iban = next(f for f in res.fields if f.name == "iban")
    assert iban.shown and "0000" not in (iban.value or "")


def test_without_verifier_the_invention_slips_through(invoice_pdf: tuple[bytes, Any]) -> None:
    pdf, gt = invoice_pdf
    doc = parse_pdf(pdf)
    bad = oracle_claims(doc, gt)
    for c in bad["claims"]:
        if c["field"] == "gross_total":
            c["value"] = "99.999,99 €"
    res = process_parsed(doc, ScriptedLLM({"extract": bad}), Options(classify="heuristic", verifier=False))
    assert next(f for f in res.fields if f.name == "gross_total").value == "99.999,99 €"
    res2 = process_parsed(doc, ScriptedLLM({"extract": [bad, {"claims": []}]}), Options(classify="heuristic"))
    assert next(f for f in res2.fields if f.name == "gross_total").status == FieldStatus.REJECTED


def test_contract_risks_from_model_need_proof(contract_pdf: tuple[bytes, Any]) -> None:
    pdf, _gt = contract_pdf
    doc = parse_pdf(pdf)
    llm = ScriptedLLM(
        {
            "extract": {"claims": []},
            "risk_flags": {
                "risks": [
                    {"code": "liability_capped_to_fees", "block_ids": [0], "quote": "this text is not in the contract"},
                    {"code": "not_a_code", "block_ids": [0], "quote": doc.blocks[0].text},
                ]
            },
        }
    )
    res = process_parsed(doc, llm, Options(classify="heuristic", today=date(2026, 12, 1)))
    assert res.doc_type == "contract"
    assert not [r for r in res.risk_flags if r.source == "model"]
    assert any(f.code == "deadline_unknown" for f in res.findings)


def test_classification_heuristic_and_llm(invoice_pdf: tuple[bytes, Any], contract_pdf: tuple[bytes, Any]) -> None:
    inv, con = parse_pdf(invoice_pdf[0]), parse_pdf(contract_pdf[0])
    assert extraction.classify_heuristic(inv)[0] == "invoice"
    assert extraction.classify_heuristic(con)[0] == "contract"
    llm = ScriptedLLM({"classify": {"doc_type": "contract"}})
    assert extraction.classify(inv, llm, "llm")[0] == "contract" and len(llm.calls) == 1


def test_map_reduce_on_small_context(contract_pdf: tuple[bytes, Any]) -> None:
    doc = parse_pdf(contract_pdf[0])
    llm = ScriptedLLM({"extract": lambda msgs: {"claims": []}}, window=4000)
    extraction.extract(doc, "contract", llm, retry=False)
    assert len(llm.calls) > 1
    assert len(extraction.chunk_blocks(doc.blocks, 500)) > 3


def test_budget_guard(tmp_path: Any) -> None:
    b = Budget(cap_usd=0.01, path=tmp_path / "l.json")
    b.check(0.005)
    b.record(0.008, "m", "extract")
    with pytest.raises(BudgetExceeded):
        b.check(0.005)
    assert b.spent == pytest.approx(0.008)
    assert estimate_tokens([{"content": "x" * 300}]) == 150


def test_prompt_hash_is_stable() -> None:
    assert extraction.prompt_hash() == extraction.prompt_hash()
    assert "{field_guide}" not in extraction.prompt("extract").format(doc_type="invoice", field_guide="x")


def test_seller_check_swaps_roles_back() -> None:
    from belegpruefer.pipeline.roles import fix_roles
    from belegpruefer.schemas import Block, ExtractedField

    blocks = [
        Block(id=0, page=1, bbox=(50, 50, 200, 60), text="Muster GmbH"),
        Block(id=1, page=1, bbox=(400, 50, 545, 60), text="Werner"),
        Block(id=2, page=1, bbox=(50, 62, 200, 72), text="Hauptstr. 1"),
        Block(id=3, page=1, bbox=(400, 62, 545, 72), text="Seeweg 2"),
        Block(id=4, page=1, bbox=(50, 780, 400, 790), text="Werner · Seeweg 2, 12345 Ort"),
        Block(id=5, page=1, bbox=(50, 792, 400, 802), text="USt-IdNr.: DE123456789"),
        Block(id=6, page=1, bbox=(50, 804, 400, 814), text="Bankverbindung: IBAN DE89 3704 0044 0532 0130 00"),
    ]
    doc = ParsedDocument(blocks=blocks, page_sizes=[(595, 842)], source="text_layer", sha256="x")

    def f(name: str, value: str) -> ExtractedField:
        return ExtractedField(name=name, value=value, status=FieldStatus.VERIFIED, confidence=0.95)

    fields = [
        f("issuer_name", "Muster GmbH"),
        f("issuer_address", "Hauptstr. 1"),
        f("recipient_name", "Werner"),
        f("recipient_address", "Seeweg 2"),
    ]
    assert fix_roles(doc, fields)
    got = {x.name: x.value for x in fields}
    assert got["issuer_name"] == "Werner" and got["recipient_name"] == "Muster GmbH"
    assert got["issuer_address"] == "Seeweg 2"
    assert not fix_roles(doc, fields)  # already right: no second swap
    assert not fix_roles(doc, [f("issuer_name", "Werner")])  # recipient missing
