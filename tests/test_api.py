from __future__ import annotations

import os
from pathlib import Path
from typing import Any

os.environ["BELEGPRUEFER_NO_APP"] = "1"

from fastapi.testclient import TestClient

from belegpruefer.app.api import create_app
from belegpruefer.llm import ScriptedLLM
from belegpruefer.pipeline.parsing import parse_pdf
from tests.test_pipeline import oracle_claims


def client(tmp_path: Path, pdf: bytes, gt: Any) -> TestClient:
    doc = parse_pdf(pdf)
    claims = oracle_claims(doc, gt)
    for c in claims["claims"]:
        if c["field"] == "iban":  # one unprovable claim -> lands in the review queue
            c["value"], c["quote"] = "DE00 1111", "IBAN DE00 1111"
    llm = ScriptedLLM({"extract": lambda msgs: claims, "classify": {"doc_type": "invoice"}})
    return TestClient(create_app(tmp_path, lambda: llm, synchronous=True))


def test_upload_result_review_and_metrics(tmp_path: Path, invoice_pdf: tuple[bytes, Any]) -> None:
    pdf, gt = invoice_pdf
    c = client(tmp_path, pdf, gt)
    assert c.get("/health").json()["status"] == "ok"
    r = c.post("/documents", files={"file": ("inv.pdf", pdf, "application/pdf")})
    assert r.status_code == 200
    doc_id = r.json()["id"]
    again = c.post("/documents", files={"file": ("copy.pdf", pdf, "application/pdf")}).json()
    assert again["id"] == doc_id and again["duplicate_upload"] is True

    body = c.get(f"/documents/{doc_id}").json()
    assert body["status"] == "done" and body["result"]["doc_type"] == "invoice"
    assert c.get(f"/documents/{doc_id}/pdf").content.startswith(b"%PDF")
    assert c.get(f"/documents/{doc_id}/pages/1.png").headers["content-type"] == "image/png"
    assert c.get(f"/documents/{doc_id}/pages/9.png").status_code == 404

    queue = c.get("/review-queue").json()
    item = next(q for q in queue if q["field"] == "iban")
    fixed = c.post(f"/fields/{item['field_id']}/correction", data={"value": "DE89 3704", "add_to_evalset": "true"})
    assert fixed.json()["new"] == "DE89 3704"
    assert not [q for q in c.get("/review-queue").json() if q["field_id"] == item["field_id"]]

    m = c.get("/metrics").json()
    assert m["done"] == 1 and m["corrections"] == 1

    for path in ("/", f"/ui/documents/{doc_id}", "/ui/review", "/ui/metrics"):
        assert c.get(path).status_code == 200
    assert "class='hl'" in c.get(f"/ui/documents/{doc_id}").text


def test_rejects_non_pdf_and_unknown_ids(tmp_path: Path, invoice_pdf: tuple[bytes, Any]) -> None:
    pdf, gt = invoice_pdf
    c = client(tmp_path, pdf, gt)
    assert c.post("/documents", files={"file": ("x.txt", b"hello", "text/plain")}).status_code == 415
    assert c.get("/documents/nope").status_code == 404
    assert c.post("/fields/nope:1/correction", data={"value": "x"}).status_code == 404
