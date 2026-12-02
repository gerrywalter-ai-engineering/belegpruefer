"""Server-rendered HTML for the web UI (no build step, no external assets)."""

from __future__ import annotations

from html import escape
from typing import Any

from belegpruefer.schemas import DocumentResult

CSS = """
:root{--ink:#16202a;--mute:#5d6b78;--line:#d9dee3;--bg:#f5f6f7;--ok:#1f7a4d;--warn:#a86400;--bad:#b42318;--acc:#1d4ed8}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,Segoe UI,sans-serif;color:var(--ink);background:var(--bg)}
header{background:#fff;border-bottom:1px solid var(--line);padding:12px 24px;display:flex;gap:24px;align-items:center;flex-wrap:wrap}
header b{font-size:17px}header a{color:var(--ink);text-decoration:none}header a:hover{color:var(--acc)}
main{max-width:1280px;margin:0 auto;padding:20px 24px}.card{background:#fff;border:1px solid var(--line);border-radius:6px;padding:16px;margin-bottom:16px}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:13px;color:var(--mute);font-weight:600}.pill{display:inline-block;font-size:12px;font-weight:600;padding:1px 8px;border-radius:10px;border:1px solid currentColor;white-space:nowrap}
.verified{color:var(--ok)}.unverified{color:var(--warn)}.rejected{color:var(--bad)}.missing{color:var(--mute)}
.error{color:var(--bad)}.warning{color:var(--warn)}.info{color:var(--acc)}
.cloud{background:#fff4e5;border:1px solid #f0c27b;padding:8px 12px;border-radius:6px;font-size:14px}
.grid{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:16px}@media(max-width:900px){.grid{grid-template-columns:1fr}}
.page{position:relative;margin-bottom:12px;border:1px solid var(--line);background:#fff}.page img{display:block;width:100%}
.hl{position:absolute;border:2px solid var(--acc);background:rgba(29,78,216,.10);border-radius:2px;transition:background .15s}
.hl.on{background:rgba(29,78,216,.35);outline:3px solid rgba(29,78,216,.4)}
tr.field{cursor:pointer}tr.field:hover{background:#eef2ff}.mute{color:var(--mute);font-size:13px}
input[type=text]{padding:6px;border:1px solid var(--line);border-radius:4px;width:100%;font:inherit}button{padding:6px 14px;border:1px solid var(--acc);background:var(--acc);color:#fff;border-radius:4px;font:inherit;cursor:pointer}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}.kpi b{display:block;font-size:24px}
"""


def page(title: str, body: str, profile: str) -> str:
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
        f"content='width=device-width,initial-scale=1'><title>{escape(title)} · Belegpruefer</title>"
        f"<style>{CSS}</style></head><body><header><b>Belegprüfer</b><a href='/'>Documents</a>"
        f"<a href='/ui/review'>Review queue</a><a href='/ui/metrics'>Metrics</a>"
        f"<span class='mute'>profile: {escape(profile)}</span></header><main>{body}</main></body></html>"
    )


def pill(status: str) -> str:
    return f"<span class='pill {escape(status)}'>{escape(status)}</span>"


def home(rows: list[dict[str, Any]], profile: str, cloud: bool) -> str:
    warn = (
        (
            "<p class='cloud'>Profile <b>cloud</b>: uploaded documents are sent to OpenAI for extraction. "
            "Use the <b>offline</b> profile for confidential documents.</p>"
        )
        if cloud
        else ""
    )
    items = "".join(
        f"<tr><td><a href='/ui/documents/{r['id']}'>{escape(r['filename'])}</a></td><td>{escape(r['doc_type'] or '-')}</td>"
        f"<td>{pill(r['status'])}</td><td>{r['latency_ms'] / 1000:.1f} s</td><td>${(r['cost_usd'] or 0):.4f}</td>"
        f"<td class='mute'>{escape(r['created_at'])}</td></tr>"
        for r in rows
    )
    body = (
        f"<div class='card'><h2>Upload an invoice or contract (PDF)</h2>{warn}"
        "<form action='/ui/upload' method='post' enctype='multipart/form-data'>"
        "<input type='file' name='file' accept='application/pdf' required> <button>Check document</button></form>"
        "<p class='mute'>Every extracted field links to the exact place in the PDF. Claims without proof are rejected.</p></div>"
        f"<div class='card'><h2>Documents</h2><table><tr><th>File</th><th>Type</th><th>Status</th><th>Time</th>"
        f"<th>Cost</th><th>Uploaded</th></tr>{items or '<tr><td colspan=6 class=mute>No documents yet.</td></tr>'}</table></div>"
    )
    return page("Documents", body, profile)


def document(row: dict[str, Any], res: DocumentResult | None, sizes: list[tuple[float, float]], profile: str) -> str:
    doc_id = row["id"]
    if res is None:
        refresh = "<meta http-equiv='refresh' content='3'>" if row["status"] in ("queued", "processing") else ""
        msg = escape(row.get("error") or "Processing … this page refreshes automatically.")
        return page(
            row["filename"],
            f"{refresh}<div class='card'><h2>{escape(row['filename'])}</h2>{pill(row['status'])}<p>{msg}</p></div>",
            profile,
        )
    boxes: dict[int, list[str]] = {}
    rows = []
    for i, f in enumerate(res.fields):
        for ev in f.evidence:
            w, h = sizes[ev.page - 1]
            x0, y0, x1, y1 = ev.bbox
            boxes.setdefault(ev.page, []).append(
                f"<div class='hl' data-f='{i}' title='{escape(f.name)}' style='left:{x0 / w * 100:.2f}%;top:{y0 / h * 100:.2f}%;"
                f"width:{(x1 - x0) / w * 100:.2f}%;height:{(y1 - y0) / h * 100:.2f}%'></div>"
            )
        quote = escape(f.evidence[0].quote) if f.evidence else escape(f.note)
        rows.append(
            f"<tr class='field' data-f='{i}'><td>{escape(f.name)}</td><td><b>{escape(f.value or '–')}</b>"
            f"<div class='mute'>{quote}</div></td><td>{pill(f.status)}</td><td>{f.confidence:.2f}</td></tr>"
        )
    pages = "".join(
        f"<div class='page'><img src='/documents/{doc_id}/pages/{n}.png' alt='page {n}'>{''.join(boxes.get(n, []))}</div>"
        for n in range(1, len(sizes) + 1)
    )
    findings = "".join(
        f"<li class='{f.severity}'><b>{escape(f.code)}</b>: {escape(f.message)}</li>" for f in res.findings
    )
    risks = "".join(
        f"<li class='warning'><b>{escape(r.code)}</b>: {escape(r.message)} <span class='mute'>({r.source})</span></li>"
        for r in res.risk_flags
    )
    calls = ", ".join(f"{c.role}: {c.model}" for c in res.calls) or "none"
    body = (
        f"<h2>{escape(row['filename'])} <span class='mute'>{escape(res.doc_type)}</span></h2>"
        f"<p class='mute'>{res.latency_ms / 1000:.1f} s · ${res.cost_usd:.4f} · parser: {escape(res.parse_source)} · "
        f"model calls: {escape(calls)}</p><div class='grid'><div>{pages}</div><div>"
        f"<div class='card'><h3>Checks</h3><ul>{findings or '<li class=mute>No rule violations.</li>'}</ul>"
        + (f"<h3>Risks</h3><ul>{risks}</ul>" if res.doc_type == "contract" else "")
        + f"</div><div class='card'><h3>Fields</h3><p class='mute'>Click a field to see where it is in the document.</p>"
        f"<table><tr><th>Field</th><th>Value and proof</th><th>Status</th><th>Conf.</th></tr>{''.join(rows)}</table></div>"
        "</div></div><script>document.querySelectorAll('tr.field').forEach(r=>r.addEventListener('click',()=>{"
        "document.querySelectorAll('.hl').forEach(h=>h.classList.toggle('on',h.dataset.f===r.dataset.f));"
        "const h=document.querySelector(`.hl[data-f='${r.dataset.f}']`);if(h)h.scrollIntoView({behavior:'smooth',block:'center'})}))</script>"
    )
    return page(row["filename"], body, profile)


def review(items: list[dict[str, Any]], profile: str) -> str:
    rows = "".join(
        f"<tr><td><a href='/ui/documents/{escape(it['document_id'])}'>{escape(it['document_id'])}</a></td><td>{escape(it['field'])}</td>"
        f"<td>{escape(it['value'] or '–')}<div class='mute'>{escape(it['note'])}</div></td><td>{pill(it['status'])}</td>"
        f"<td><form method='post' action='/ui/fields/{escape(it['field_id'])}/correction'>"
        f"<input type='text' name='value' value='{escape(it['value'] or '')}' required>"
        f"<label class='mute'><input type='checkbox' name='add_to_evalset' value='true'> add to eval set</label> "
        f"<button>Save</button></form></td></tr>"
        for it in items
    )
    body = (
        f"<div class='card'><h2>Review queue</h2><p class='mute'>Fields the agent could not prove or was not sure about.</p>"
        f"<table><tr><th>Document</th><th>Field</th><th>Value</th><th>Status</th><th>Correction</th></tr>"
        f"{rows or '<tr><td colspan=5 class=mute>Nothing to review.</td></tr>'}</table></div>"
    )
    return page("Review queue", body, profile)


def metrics_page(m: dict[str, Any], profile: str) -> str:
    kpi = [
        ("Documents", m["documents"]),
        ("Processed", m["done"]),
        ("Failed", m["failed"]),
        ("Cost total", f"${m['cost_usd_total']}"),
        ("Cost / document", f"${m['cost_usd_per_document']}"),
        ("Latency p50", f"{m['latency_ms_p50'] / 1000:.1f} s"),
        ("Latency p95", f"{m['latency_ms_p95'] / 1000:.1f} s"),
        ("Fallback rate", m["fallback_rate"]),
        ("Corrections", m["corrections"]),
    ]
    cards = "".join(f"<div class='card kpi'><span class='mute'>{k}</span><b>{escape(str(v))}</b></div>" for k, v in kpi)
    prov = "".join(f"<tr><td>{escape(k)}</td><td>{v}</td></tr>" for k, v in m["calls_per_provider"].items())
    body = (
        f"<h2>Metrics</h2><div class='kpis'>{cards}</div><div class='card'><h3>Model calls per provider</h3>"
        f"<table><tr><th>Provider</th><th>Calls</th></tr>{prov or '<tr><td colspan=2 class=mute>none</td></tr>'}</table></div>"
    )
    return page("Metrics", body, profile)
