"""Build and load the eval dataset.

    python -m belegpruefer.evals.dataset build            # 150 German invoices + 50 contracts in data/
    python -m belegpruefer.evals.dataset build --small    # 30 + 10 for quick runs and CI
    python -m belegpruefer.evals.dataset build --lang en --out data_en   # 100 UK/US invoices

The dataset is fully synthetic and deterministic (seed 42), so it is generated on demand
instead of being committed. The dev/test split is derived from the document ID and the list of
test IDs is frozen in evals/datasets/split.json (with its sha256); the test split is only used
for the final held-out run.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

from belegpruefer.evals.generators import GroundTruth, GTField, write_pair
from belegpruefer.evals.generators import contract as contract_gen
from belegpruefer.evals.generators import invoice as invoice_gen

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA = Path("data")
SPLIT_FILE = ROOT / "datasets" / "split.json"
SPLIT_FILE_EN = ROOT / "datasets" / "split_en.json"
SEED = 42


def split_of(doc_id: str) -> str:
    h = int(hashlib.sha256(doc_id.encode()).hexdigest(), 16)
    return "test" if h % 10 < 3 else "dev"


def scan_augment(pdf: bytes, rng: random.Random) -> bytes:
    """Render to an image with slight rotation, noise and JPEG artefacts; no text layer left."""
    from PIL import Image, ImageFilter

    src = pymupdf.open(stream=pdf, filetype="pdf")
    out = pymupdf.open()
    for page in src:
        pix = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        img = img.rotate(rng.uniform(-1.5, 1.5), expand=False, fillcolor=255, resample=Image.Resampling.BICUBIC)
        noise = Image.effect_noise(img.size, rng.uniform(8, 18))
        img = Image.blend(img, noise, 0.08).filter(ImageFilter.GaussianBlur(rng.uniform(0.2, 0.6)))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=rng.randint(55, 80))
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, stream=buf.getvalue())
    data = out.tobytes(garbage=3, deflate=True)
    src.close()
    out.close()
    return data


def build(
    out_dir: Path = DEFAULT_DATA,
    n_invoices: int = 150,
    n_contracts: int = 50,
    scan_share: float = 0.15,
    seed: int = SEED,
) -> list[GroundTruth]:
    rng = random.Random(seed)
    fake_de = invoice_gen.faker_de(seed)
    fake_en = contract_gen.faker_en(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    gts: list[GroundTruth] = []
    originals: dict[str, list[GroundTruth]] = {"dev": [], "test": []}
    n_dupes = max(1, round(n_invoices * 0.05))
    dupe_slots = set(rng.sample(range(n_invoices // 3, n_invoices), n_dupes))
    for i in range(n_invoices):
        doc_id = f"inv-{i:04d}"
        split = split_of(doc_id)
        errors: list[str] = []
        duplicate_of = None
        if i in dupe_slots and originals[split]:
            duplicate_of = rng.choice(originals[split]).meta
        elif rng.random() < 0.5:
            errors = rng.sample(invoice_gen.ERRORS, 2 if rng.random() < 0.15 else 1)
        pdf, gt = invoice_gen.generate(i, rng, fake_de, errors=errors, duplicate_of=duplicate_of)
        if not duplicate_of and not errors:
            originals[split].append(gt)
        if rng.random() < scan_share:
            pdf = scan_augment(pdf, rng)
            gt.variant = "scan"
        write_pair(out_dir, gt, pdf)
        gts.append(gt)
    for i in range(n_contracts):
        pdf, gt = contract_gen.generate(i, rng, fake_en)
        write_pair(out_dir, gt, pdf)
        gts.append(gt)
    return gts


def build_en(out_dir: Path, n_invoices: int = 100, scan_share: float = 0.15, seed: int = SEED) -> list[GroundTruth]:
    """English invoices (UK and US) with the same error and duplicate mix as the German set."""
    from belegpruefer.evals.generators import invoice_en

    rng = random.Random(seed + 1000)
    fakers = invoice_en.fakers_en(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    gts: list[GroundTruth] = []
    originals: dict[str, list[GroundTruth]] = {"dev": [], "test": []}
    n_dupes = max(1, round(n_invoices * 0.05))
    dupe_slots = set(rng.sample(range(n_invoices // 3, n_invoices), n_dupes))
    for i in range(n_invoices):
        doc_id = f"en-inv-{i:04d}"
        split = split_of(doc_id)
        errors: list[str] = []
        duplicate_of = None
        if i in dupe_slots and originals[split]:
            duplicate_of = rng.choice(originals[split]).meta
        elif rng.random() < 0.5:
            errors = rng.sample(invoice_en.ERRORS_UK, 2 if rng.random() < 0.15 else 1)
        pdf, gt = invoice_en.generate(i, rng, fakers, errors=errors, duplicate_of=duplicate_of)
        if not duplicate_of and not gt.errors:
            originals[split].append(gt)
        if rng.random() < scan_share:
            pdf = scan_augment(pdf, rng)
            gt.variant = "scan"
        write_pair(out_dir, gt, pdf)
        gts.append(gt)
    return gts


@dataclass
class Item:
    id: str
    pdf: Path
    gt: GroundTruth
    split: str


def _gt_from_json(d: dict[str, Any]) -> GroundTruth:
    fields = [GTField(**f) for f in d.pop("fields")]
    return GroundTruth(fields=fields, **d)


def load(
    data_dir: Path = DEFAULT_DATA,
    split: str = "dev",
    kinds: tuple[str, ...] = ("invoice", "contract"),
    limit: int | None = None,
    variant: str | None = None,
) -> list[Item]:
    items = []
    for j in sorted(data_dir.glob("*.json")):
        gt = _gt_from_json(json.loads(j.read_text(encoding="utf-8")))
        s = split_of(gt.id)
        if (split != "all" and s != split) or gt.doc_type not in kinds:
            continue
        if variant and gt.variant != variant:
            continue
        items.append(Item(gt.id, j.with_suffix(".pdf"), gt, s))
    if limit:
        # Keep the invoice/contract mix when limiting.
        inv = [x for x in items if x.gt.doc_type == "invoice"]
        con = [x for x in items if x.gt.doc_type == "contract"]
        k_con = round(limit * len(con) / max(1, len(items)))
        items = sorted(inv[: limit - k_con] + con[:k_con], key=lambda x: x.id)
    return items


def freeze_split(gts: list[GroundTruth], path: Path = SPLIT_FILE) -> dict[str, Any]:
    test_ids = sorted(g.id for g in gts if split_of(g.id) == "test")
    payload = {
        "test_ids": test_ids,
        "sha256": hashlib.sha256("\n".join(test_ids).encode()).hexdigest(),
        "n_total": len(gts),
        "seed": SEED,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return payload


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build"])
    ap.add_argument("--out", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--small", action="store_true")
    ap.add_argument("--lang", choices=["de", "en"], default="de", help="de: German invoices, en: UK/US invoices")
    a = ap.parse_args()
    if a.lang == "en":
        gts = build_en(a.out, 20 if a.small else 100)
    else:
        gts = build(a.out, *((30, 10) if a.small else (150, 50)))
    if not a.small:
        info = freeze_split(gts, SPLIT_FILE_EN if a.lang == "en" else SPLIT_FILE)
        print(f"split frozen: {len(info['test_ids'])} test documents, sha256 {info['sha256'][:12]}")
    inv = [g for g in gts if g.doc_type == "invoice"]
    print(
        f"built {len(inv)} invoices ({sum(g.variant == 'scan' for g in inv)} scans, "
        f"{sum(bool(g.errors) for g in inv)} with errors) and {len(gts) - len(inv)} contracts in {a.out}"
    )


if __name__ == "__main__":
    main()
