"""Generates notebooks/kaggle/belegpruefer_offline_eval.ipynb and kernel-metadata.json.

The notebook runs the offline profile on a free Kaggle GPU (T4) with a larger local model
(qwen2.5:7b via Ollama) over the German and the English (UK/US) dev split.

Scanned invoices need OCR. If the notebook has a Kaggle secret named MISTRAL_API_KEY
(Add-ons -> Secrets), scanned pages go to the Mistral OCR API (OCR 4, about 0.004 USD per page,
capped at 0.20 USD); only those page images leave the notebook. Without the secret the notebook
tries local RapidOCR and otherwise evaluates digital PDFs only. Extraction itself never leaves
the notebook.

    python notebooks/kaggle/build.py
    # put your Kaggle user name into kernel-metadata.json, then:
    kaggle kernels push -p notebooks/kaggle
"""

from __future__ import annotations

import json
from pathlib import Path

MODEL = "qwen2.5:7b"

SETUP_OLLAMA = "\n".join([
    "!apt-get -qq install -y zstd > /dev/null",
    "!curl -fsSL https://ollama.com/install.sh | sh",
    "import subprocess, time",
    "subprocess.Popen(['ollama', 'serve'], stdout=open('/tmp/ollama.log', 'w'), stderr=subprocess.STDOUT)",
    "time.sleep(8)",
    f"!ollama pull {MODEL} > /dev/null && ollama pull qwen2.5:1.5b > /dev/null && ollama list",
])
INSTALL = "\n".join([
    "!git clone -q https://github.com/gerrywalter-ai-engineering/belegpruefer-invoice-audit-agent.git /tmp/bp",
    "%cd /tmp/bp",
    "!pip -q install -e '.[ocr]' || pip -q install -e .",
])
RUN = "\n".join([
    "import os, importlib.util",
    f"os.environ['OLLAMA_MAIN_MODEL'] = '{MODEL}'",
    "try:",
    "    from kaggle_secrets import UserSecretsClient",
    "    os.environ['MISTRAL_API_KEY'] = UserSecretsClient().get_secret('MISTRAL_API_KEY')",
    "    os.environ['BELEGPRUEFER_OCR'] = 'mistral'",
    "except Exception as exc:  # no secret attached",
    "    print('no MISTRAL_API_KEY secret:', type(exc).__name__)",
    "    os.environ['BELEGPRUEFER_OCR'] = 'rapid' if importlib.util.find_spec('rapidocr_onnxruntime') else 'none'",
    "ocr = os.environ['BELEGPRUEFER_OCR']",
    "variant = '' if ocr != 'none' else '--variant digital'  # without OCR, scanned invoices are skipped",
    "print('OCR engine:', ocr)",
    "if ocr != 'none':  # the German digital-only run is already in the README; rerun it only with OCR",
    "    !python -m belegpruefer.evals.run --extractor llm --profile offline --split dev --limit 40 "
    "--name kaggle_offline_7b_dev40_{ocr}",
    "!python -m belegpruefer.evals.run --extractor llm --profile offline --data data_en --split dev --limit 40 "
    "{variant} --name kaggle_offline_7b_en_dev40_{ocr}",
])
COLLECT = "\n".join([
    "!mkdir -p /kaggle/working/results && cp belegpruefer/evals/results/*kaggle_offline_7b* /kaggle/working/results/",
    "!cp ocr-ledger.json /kaggle/working/results/ 2>/dev/null || true",
    "!head -40 belegpruefer/evals/results/*kaggle_offline_7b*.md",
])
CELLS = [
    ("markdown", "# Belegprüfer: offline eval on a Kaggle GPU\n\nRuns the document agent with a local model "
                 f"(`{MODEL}` via Ollama) over the German and English (UK/US) dev splits. Extraction never "
                 "leaves the notebook; with a `MISTRAL_API_KEY` secret, scanned pages are read by Mistral OCR."),
    ("code", SETUP_OLLAMA),
    ("code", INSTALL),
    ("code", "!python -m belegpruefer.evals.dataset build --out data && "
             "python -m belegpruefer.evals.dataset build --lang en --out data_en"),
    ("code", RUN),
    ("code", COLLECT),
]


def main() -> None:
    nb = {
        "cells": [
            {"cell_type": t, "metadata": {}, "source": src.splitlines(keepends=True),
             **({"outputs": [], "execution_count": None} if t == "code" else {})}
            for t, src in CELLS
        ],
        "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                     "accelerator": "GPU"},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    out = Path(__file__).with_name("belegpruefer_offline_eval.ipynb")
    out.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    meta = {
        "id": "KAGGLE_USERNAME/belegpruefer-offline-eval",  # replace with your Kaggle user name before pushing
        "title": "Belegpruefer offline eval",
        "code_file": out.name,
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }
    out.with_name("kernel-metadata.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
