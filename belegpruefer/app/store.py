"""SQLite store: documents (idempotent by content hash), results, corrections."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from belegpruefer.schemas import DocumentResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    sha256 TEXT UNIQUE NOT NULL,
    filename TEXT NOT NULL,
    status TEXT NOT NULL,            -- queued | processing | done | failed
    created_at TEXT NOT NULL,
    profile TEXT,
    doc_type TEXT,
    result TEXT,
    error TEXT,
    cost_usd REAL DEFAULT 0,
    latency_ms INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    field_index INTEGER NOT NULL,
    field_name TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    add_to_evalset INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: Path, files_dir: Path):
        self.db_path = db_path
        self.files = files_dir
        self.files.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def add(self, sha256: str, filename: str, data: bytes) -> tuple[str, bool]:
        """Returns (id, created). The same file uploaded twice is processed once."""
        with self._lock, self._conn() as c:
            row = c.execute("SELECT id FROM documents WHERE sha256 = ?", (sha256,)).fetchone()
            if row:
                return row["id"], False
            doc_id = uuid.uuid4().hex[:12]
            (self.files / f"{doc_id}.pdf").write_bytes(data)
            c.execute(
                "INSERT INTO documents (id, sha256, filename, status, created_at) VALUES (?,?,?,?,?)",
                (doc_id, sha256, filename, "queued", now()),
            )
            return doc_id, True

    def pdf_path(self, doc_id: str) -> Path:
        return self.files / f"{doc_id}.pdf"

    def set_status(self, doc_id: str, status: str, error: str | None = None) -> None:
        with self._conn() as c:
            c.execute("UPDATE documents SET status = ?, error = ? WHERE id = ?", (status, error, doc_id))

    def save_result(self, doc_id: str, res: DocumentResult) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE documents SET status='done', profile=?, doc_type=?, result=?, cost_usd=?, latency_ms=? "
                "WHERE id = ?",
                (res.profile, res.doc_type, res.model_dump_json(), res.cost_usd, res.latency_ms, doc_id),
            )

    def get(self, doc_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def result(self, doc_id: str) -> DocumentResult | None:
        row = self.get(doc_id)
        return DocumentResult.model_validate_json(row["result"]) if row and row["result"] else None

    def list_documents(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, filename, status, created_at, profile, doc_type, cost_usd, latency_ms, error "
                "FROM documents ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def done_results(self) -> list[tuple[str, DocumentResult]]:
        with self._conn() as c:
            rows = c.execute("SELECT id, result FROM documents WHERE status='done' ORDER BY created_at").fetchall()
        return [(r["id"], DocumentResult.model_validate_json(r["result"])) for r in rows]

    def correct(self, doc_id: str, index: int, new_value: str, add_to_evalset: bool) -> dict[str, Any]:
        res = self.result(doc_id)
        if res is None or not 0 <= index < len(res.fields):
            raise KeyError("field not found")
        f = res.fields[index]
        old = f.value
        f.value, f.confidence, f.note = new_value, 1.0, "corrected by a reviewer"
        f.status = "verified"  # type: ignore[assignment]
        with self._conn() as c:
            c.execute("UPDATE documents SET result = ? WHERE id = ?", (res.model_dump_json(), doc_id))
            c.execute(
                "INSERT INTO corrections (document_id, field_index, field_name, old_value, new_value, "
                "add_to_evalset, created_at) VALUES (?,?,?,?,?,?,?)",
                (doc_id, index, f.name, old, new_value, int(add_to_evalset), now()),
            )
        return {"field": f.name, "old": old, "new": new_value}

    def corrections(self, evalset_only: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM corrections" + (" WHERE add_to_evalset = 1" if evalset_only else "")
        with self._conn() as c:
            return [dict(r) for r in c.execute(q).fetchall()]

    def purge(self, older_than_days: int) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        with self._conn() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM documents WHERE created_at < ?", (cutoff,))]
            for doc_id in ids:
                self.pdf_path(doc_id).unlink(missing_ok=True)
                c.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
                c.execute("DELETE FROM corrections WHERE document_id = ?", (doc_id,))
        return len(ids)

    def export_evalset(self) -> str:
        return json.dumps(self.corrections(evalset_only=True), indent=1, ensure_ascii=False)
