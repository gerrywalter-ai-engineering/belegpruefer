from __future__ import annotations

import random
from pathlib import Path

import pytest

from belegpruefer.evals.generators import contract as contract_gen
from belegpruefer.evals.generators import invoice as invoice_gen


@pytest.fixture(autouse=True)
def _budget_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Never touch the real ledger from tests.
    monkeypatch.setenv("BELEGPRUEFER_BUDGET_FILE", str(tmp_path / "ledger.json"))


@pytest.fixture(scope="session")
def invoice_pdf() -> tuple[bytes, object]:
    return invoice_gen.generate(1, random.Random(7), invoice_gen.faker_de(7))


@pytest.fixture(scope="session")
def contract_pdf() -> tuple[bytes, object]:
    return contract_gen.generate(1, random.Random(7), contract_gen.faker_en(7))


@pytest.fixture(scope="session")
def small_dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from belegpruefer.evals.dataset import build

    out = tmp_path_factory.mktemp("data")
    build(out, n_invoices=20, n_contracts=6, scan_share=0.0)
    return out
