from __future__ import annotations

import json
from pathlib import Path

import pytest

from belegpruefer.evals import dataset
from belegpruefer.evals.generators import iban_checksum_ok, make_iban
from belegpruefer.evals.metrics import aggregate
from belegpruefer.evals.run import run


def test_iban_generator() -> None:
    import random

    rng = random.Random(1)
    assert all(iban_checksum_ok(make_iban(rng)) for _ in range(50))
    assert not any(iban_checksum_ok(make_iban(rng, valid=False)) for _ in range(50))


def test_ground_truth_has_positions(small_dataset: Path) -> None:
    for j in small_dataset.glob("*.json"):
        gt = json.loads(j.read_text(encoding="utf-8"))
        assert all(f["bboxes"] for f in gt["fields"]), j.name


def test_dummy_scores_zero_and_oracle_scores_one(small_dataset: Path) -> None:
    items = dataset.load(small_dataset, "all")
    dummy, _ = run("dummy", items, progress=False)
    assert aggregate(dummy)["all"]["field_f1"] == 0.0
    oracle, _ = run("oracle", items, progress=False)
    agg = aggregate(oracle)
    assert agg["all"]["field_f1"] == 1.0
    assert agg["all"]["evidence_precision"] == 1.0
    assert agg["invoice"]["error_detection_recall"] == 1.0
    assert agg["contract"]["risk_recall"] == 1.0
    assert agg["invoice"]["error_false_alarms"] == 0


def test_split_is_frozen() -> None:
    frozen = json.loads(dataset.SPLIT_FILE.read_text(encoding="utf-8"))
    assert all(dataset.split_of(i) == "test" for i in frozen["test_ids"])
    import hashlib

    assert hashlib.sha256("\n".join(frozen["test_ids"]).encode()).hexdigest() == frozen["sha256"]


def test_scan_variant_is_image_only() -> None:
    import random

    import pymupdf

    from belegpruefer.evals.generators import invoice as gen

    pdf, _ = gen.generate(0, random.Random(3), gen.faker_de(3))
    scan = dataset.scan_augment(pdf, random.Random(3))
    assert pymupdf.open(stream=scan, filetype="pdf")[0].get_text().strip() == ""


@pytest.mark.skipif(
    not __import__("belegpruefer.pipeline.parsing", fromlist=["x"]).ocr_available(), reason="OCR extra not installed"
)
def test_ocr_reads_scanned_invoice() -> None:
    import random

    from belegpruefer.evals.generators import invoice as gen
    from belegpruefer.pipeline.parsing import parse_pdf

    pdf, gt = gen.generate(0, random.Random(3), gen.faker_de(3))
    doc = parse_pdf(dataset.scan_augment(pdf, random.Random(3)))
    assert doc.source == "ocr"
    number = next(f.value for f in gt.fields if f.name == "invoice_number")
    assert number in doc.text().replace(" ", "")
