"""Hard spending cap for cloud calls.

Every cloud call is checked *before* it is sent: the worst case (all input tokens plus the
maximum output) must still fit under the cap, otherwise BudgetExceeded is raised and nothing
is spent. Actual costs are appended to a small JSON ledger after each call, so the cap holds
across processes and runs.

    BELEGPRUEFER_BUDGET_USD    default 0.90 (about 0.85 EUR)
    BELEGPRUEFER_BUDGET_FILE   default ./budget-ledger.json
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    cap_usd: float
    path: Path

    _lock = threading.Lock()

    @classmethod
    def from_env(cls) -> Budget:
        return cls(
            cap_usd=float(os.environ.get("BELEGPRUEFER_BUDGET_USD", "0.90")),
            path=Path(os.environ.get("BELEGPRUEFER_BUDGET_FILE", "budget-ledger.json")),
        )

    def _read(self) -> dict:
        if not self.path.exists():
            return {"spent_usd": 0.0, "calls": 0, "entries": []}
        return json.loads(self.path.read_text(encoding="utf-8"))

    @property
    def spent(self) -> float:
        return float(self._read()["spent_usd"])

    def check(self, worst_case_usd: float) -> None:
        spent = self.spent
        if spent + worst_case_usd > self.cap_usd:
            raise BudgetExceeded(
                f"cloud budget: {spent:.4f} USD spent, next call may cost up to {worst_case_usd:.4f} USD, "
                f"cap is {self.cap_usd:.2f} USD"
            )

    def record(self, cost_usd: float, model: str, role: str) -> None:
        with self._lock:
            data = self._read()
            data["spent_usd"] = round(float(data["spent_usd"]) + cost_usd, 6)
            data["calls"] = int(data["calls"]) + 1
            data["entries"] = [
                *data["entries"][-499:],
                {
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "model": model,
                    "role": role,
                    "cost_usd": round(cost_usd, 6),
                },
            ]
            self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")
