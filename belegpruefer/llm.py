"""Thin layer over the shared llm_gateway: package config, budget guard, call records."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from belegpruefer.budget import Budget
from belegpruefer.schemas import CallRecord

CONFIG_PATH = Path(__file__).resolve().parent / "config" / "models.yaml"
T = TypeVar("T", bound=BaseModel)


class LLMClient(Protocol):
    profile: str

    def structured(
        self, role: str, messages: list[dict[str, Any]], schema: type[T], max_tokens: int = 1500
    ) -> tuple[T, CallRecord]: ...

    def context_window(self, role: str) -> int: ...


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    chars = sum(len(str(m.get("content", ""))) for m in messages)
    return chars // 3 + 50  # conservative for German text and JSON


class GatewayLLM:
    """Calls go through llm_gateway (fallback chains, retries, circuit breaker, offline check)."""

    def __init__(self, profile: str | None = None, *, budget: Budget | None = None, config_path: Path | None = None):
        from llm_gateway import Gateway, load_config

        self.profile = profile or os.environ.get("LLM_PROFILE", "cloud")
        self.gateway = Gateway(load_config(config_path or CONFIG_PATH), self.profile)
        self.budget = budget or Budget.from_env()

    def _cloud_models(self, role: str) -> list[Any]:
        cfg = self.gateway.config
        return [m for m in self.gateway.chain(role) if cfg.providers[m.provider].network == "cloud"]

    def context_window(self, role: str) -> int:
        return min(m.context_window for m in self.gateway.chain(role))

    def structured(
        self, role: str, messages: list[dict[str, Any]], schema: type[T], max_tokens: int = 1500
    ) -> tuple[T, CallRecord]:
        cloud = self._cloud_models(role)
        if cloud:
            # Worst case: the most expensive cloud model in the chain, plus one repair round.
            n_in = estimate_tokens(messages)
            worst = max(m.cost(n_in, max_tokens) for m in cloud) * 2
            self.budget.check(worst)
        resp = self.gateway.chat(role, messages, response_schema=schema, max_tokens=max_tokens, temperature=0.0)
        provider_net = self.gateway.config.providers[resp.provider].network
        if provider_net == "cloud":
            self.budget.record(resp.cost_usd, resp.model, role)
        rec = CallRecord(
            role=role,
            provider=resp.provider,
            model=resp.model,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            cost_usd=resp.cost_usd if provider_net == "cloud" else 0.0,
            latency_ms=resp.latency_ms,
            fell_back=resp.fell_back,
        )
        assert resp.parsed is not None
        return resp.parsed, rec


class ScriptedLLM:
    """Test double: returns prepared responses per role (callable or list)."""

    profile = "test"

    def __init__(self, responses: dict[str, Any], window: int = 100_000):
        self.responses = responses
        self.window = window
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []

    def context_window(self, role: str) -> int:
        return self.window

    def structured(
        self, role: str, messages: list[dict[str, Any]], schema: type[T], max_tokens: int = 1500
    ) -> tuple[T, CallRecord]:
        self.calls.append((role, messages))
        r = self.responses[role]
        data = r(messages) if callable(r) else (r.pop(0) if isinstance(r, list) else r)
        parsed = data if isinstance(data, schema) else schema.model_validate(data)
        return parsed, CallRecord(
            role=role,
            provider="scripted",
            model="scripted",
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
            latency_ms=0,
        )
