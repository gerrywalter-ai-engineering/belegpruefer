"""The offline profiles must never reach the internet. Sockets are blocked here except localhost."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
import yaml
from pytest_socket import enable_socket, socket_allow_hosts

from belegpruefer.llm import CONFIG_PATH, ScriptedLLM
from belegpruefer.pipeline.parsing import parse_pdf
from belegpruefer.pipeline.run import Options, process_parsed


@pytest.fixture
def no_network() -> Any:
    socket_allow_hosts(["127.0.0.1", "::1"])  # every other host is refused
    yield
    enable_socket()


@pytest.mark.parametrize("profile", ["offline", "offline-small", "lizard", "kaggle"])
def test_offline_profiles_only_use_local_providers(profile: str) -> None:
    from llm_gateway import load_config

    load_config(CONFIG_PATH).check_offline(profile)


def test_cloud_provider_in_offline_profile_is_refused(tmp_path: Any) -> None:
    from llm_gateway import OfflineViolation, load_config

    raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    raw["profiles"]["offline"]["roles"]["extract"].insert(0, "gpt-4o-mini")
    bad = tmp_path / "models.yaml"
    bad.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(OfflineViolation):
        load_config(bad).check_offline("offline")


def test_whole_pipeline_runs_without_network(no_network: Any, invoice_pdf: tuple[bytes, Any]) -> None:
    import socket

    with pytest.raises(Exception):  # noqa: B017 - pytest-socket raises its own error type
        socket.create_connection(("api.openai.com", 443), timeout=1)
    pdf, _ = invoice_pdf
    doc = parse_pdf(pdf)
    res = process_parsed(
        doc, ScriptedLLM({"extract": {"claims": []}}), Options(classify="heuristic", today=date(2026, 12, 1))
    )
    assert res.doc_type == "invoice"
