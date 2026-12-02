"""HTTP API (spec §8) and the web UI.

    uvicorn belegpruefer.app.api:app --port 8820

Environment:
    LLM_PROFILE                 cloud | offline | offline-small | lizard | kaggle (default offline-small)
    BELEGPRUEFER_DATA_DIR       where the database and uploaded PDFs live (default ./var)
    BELEGPRUEFER_RETENTION_DAYS uploaded documents are deleted after this many days (default 30)
"""

from __future__ import annotations

import hashlib
import os
import queue
import statistics
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from belegpruefer import __version__
from belegpruefer.app import ui
from belegpruefer.app.store import Store
from belegpruefer.llm import LLMClient
from belegpruefer.normalize import norm_text, parse_amount
from belegpruefer.pipeline import rules
from belegpruefer.pipeline.run import Options, process_pdf

MAX_BYTES = 10 * 1024 * 1024
UPLOADS_PER_HOUR = 30


class Worker:
    """One background thread processes documents in order (keeps cost and memory predictable)."""

    def __init__(self, store: Store, llm_factory: Any):
        self.store = store
        self.llm_factory = llm_factory
        self._llm: LLMClient | None = None
        self.q: queue.Queue[str] = queue.Queue()
        self.registry = rules.DuplicateRegistry()
        for doc_id, res in store.done_results():  # duplicates are detected across restarts
            if res.doc_type == "invoice":
                v = {f.name: f.value for f in res.fields if f.shown}
                gross = parse_amount(v.get("gross_total"))
                if v.get("issuer_name") and v.get("invoice_number") and gross is not None:
                    self.registry.check_and_add(
                        (norm_text(v["issuer_name"]), norm_text(v["invoice_number"]), str(gross)), doc_id
                    )
        threading.Thread(target=self._loop, daemon=True).start()

    @property
    def llm(self) -> LLMClient:
        if self._llm is None:
            self._llm = self.llm_factory()
        return self._llm

    def submit(self, doc_id: str) -> None:
        self.q.put(doc_id)

    def process_now(self, doc_id: str) -> None:
        self.store.set_status(doc_id, "processing")
        try:
            res = process_pdf(self.store.pdf_path(doc_id), self.llm, Options(), registry=self.registry, doc_id=doc_id)
            self.store.save_result(doc_id, res)
        except Exception as e:
            self.store.set_status(doc_id, "failed", f"{type(e).__name__}: {e}")

    def _loop(self) -> None:
        while True:
            self.process_now(self.q.get())


def create_app(data_dir: Path | None = None, llm_factory: Any = None, *, synchronous: bool = False) -> FastAPI:
    data_dir = data_dir or Path(os.environ.get("BELEGPRUEFER_DATA_DIR", "var"))
    data_dir.mkdir(parents=True, exist_ok=True)
    profile = os.environ.get("LLM_PROFILE", "offline-small")
    store = Store(data_dir / "belegpruefer.db", data_dir / "uploads")
    store.purge(int(os.environ.get("BELEGPRUEFER_RETENTION_DAYS", "30")))

    def default_factory() -> LLMClient:
        from belegpruefer.llm import GatewayLLM

        return GatewayLLM(profile)

    worker = Worker(store, llm_factory or default_factory)
    uploads: dict[str, deque[float]] = defaultdict(deque)
    app = FastAPI(title="Belegpruefer", version=__version__)
    app.state.store, app.state.worker, app.state.profile = store, worker, profile
    cloud = profile.startswith(("cloud", "openrouter"))

    # --- API ------------------------------------------------------------------------------

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "profile": profile, "queue": worker.q.qsize()}

    @app.post("/documents")
    async def upload(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
        ip = request.client.host if request.client else "?"
        hits = uploads[ip]
        while hits and hits[0] < time.time() - 3600:
            hits.popleft()
        if len(hits) >= UPLOADS_PER_HOUR:
            raise HTTPException(429, "upload limit reached, try again later")
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "file larger than 10 MB")
        if not data.startswith(b"%PDF"):
            raise HTTPException(415, "only PDF files are accepted")
        hits.append(time.time())
        doc_id, created = store.add(hashlib.sha256(data).hexdigest(), file.filename or "document.pdf", data)
        if created:
            (worker.process_now if synchronous else worker.submit)(doc_id)
        row = store.get(doc_id)
        assert row is not None
        return {"id": doc_id, "status": row["status"], "duplicate_upload": not created}

    @app.get("/documents")
    def documents() -> list[dict[str, Any]]:
        return store.list_documents()

    @app.get("/documents/{doc_id}")
    def document(doc_id: str) -> dict[str, Any]:
        row = store.get(doc_id)
        if not row:
            raise HTTPException(404, "document not found")
        res = store.result(doc_id)
        return {
            "id": doc_id,
            "filename": row["filename"],
            "status": row["status"],
            "error": row["error"],
            "result": res.model_dump(mode="json") if res else None,
        }

    @app.get("/documents/{doc_id}/pdf")
    def pdf(doc_id: str) -> FileResponse:
        path = store.pdf_path(doc_id)
        if not path.exists():
            raise HTTPException(404, "document not found")
        return FileResponse(path, media_type="application/pdf")

    @app.get("/documents/{doc_id}/pages/{page}.png")
    def page_png(doc_id: str, page: int) -> Response:
        path = store.pdf_path(doc_id)
        if not path.exists():
            raise HTTPException(404, "document not found")
        with pymupdf.open(path) as d:
            if not 1 <= page <= d.page_count:
                raise HTTPException(404, "page not found")
            png = d[page - 1].get_pixmap(dpi=110).tobytes("png")
        return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @app.get("/review-queue")
    def review_queue() -> list[dict[str, Any]]:
        out = []
        for doc_id, res in store.done_results():
            for i, f in enumerate(res.fields):
                if f.status in ("unverified", "rejected"):
                    out.append(
                        {
                            "field_id": f"{doc_id}:{i}",
                            "document_id": doc_id,
                            "field": f.name,
                            "value": f.value,
                            "status": f.status,
                            "confidence": f.confidence,
                            "note": f.note,
                        }
                    )
        return out

    @app.post("/fields/{field_id}/correction")
    def correction(field_id: str, value: str = Form(...), add_to_evalset: bool = Form(False)) -> dict[str, Any]:
        doc_id, _, idx = field_id.partition(":")
        try:
            return store.correct(doc_id, int(idx), value, add_to_evalset)
        except (KeyError, ValueError) as e:
            raise HTTPException(404, "field not found") from e

    @app.get("/metrics")
    def metrics() -> dict[str, Any]:
        rows = store.list_documents(10_000)
        done = [r for r in rows if r["status"] == "done"]
        lat = sorted(r["latency_ms"] for r in done) or [0]
        providers: dict[str, int] = defaultdict(int)
        fallbacks = calls = 0
        for _, res in store.done_results():
            for c in res.calls:
                providers[c.provider] += 1
                calls += 1
                fallbacks += c.fell_back
        return {
            "documents": len(rows),
            "done": len(done),
            "failed": sum(r["status"] == "failed" for r in rows),
            "cost_usd_total": round(sum(r["cost_usd"] or 0 for r in done), 5),
            "cost_usd_per_document": round(statistics.mean([r["cost_usd"] or 0 for r in done]), 6) if done else 0,
            "latency_ms_p50": lat[len(lat) // 2],
            "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))],
            "calls_per_provider": dict(providers),
            "fallback_rate": round(fallbacks / calls, 4) if calls else 0,
            "corrections": len(store.corrections()),
            "profile": profile,
        }

    # --- UI -------------------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return ui.home(store.list_documents(), profile, cloud)

    @app.post("/ui/upload")
    async def ui_upload(request: Request, file: UploadFile = File(...)) -> RedirectResponse:
        out = await upload(request, file)
        return RedirectResponse(f"/ui/documents/{out['id']}", status_code=303)

    @app.get("/ui/documents/{doc_id}", response_class=HTMLResponse)
    def ui_document(doc_id: str) -> str:
        row = store.get(doc_id)
        if not row:
            raise HTTPException(404, "document not found")
        with pymupdf.open(store.pdf_path(doc_id)) as d:
            sizes = [(p.rect.width, p.rect.height) for p in d]
        return ui.document(row, store.result(doc_id), sizes, profile)

    @app.get("/ui/review", response_class=HTMLResponse)
    def ui_review() -> str:
        return ui.review(review_queue(), profile)

    @app.post("/ui/fields/{field_id}/correction")
    def ui_correction(field_id: str, value: str = Form(...), add_to_evalset: bool = Form(False)) -> RedirectResponse:
        correction(field_id, value, add_to_evalset)
        return RedirectResponse("/ui/review", status_code=303)

    @app.get("/ui/metrics", response_class=HTMLResponse)
    def ui_metrics() -> str:
        return ui.metrics_page(metrics(), profile)

    return app


app = create_app() if os.environ.get("BELEGPRUEFER_NO_APP") != "1" else None
