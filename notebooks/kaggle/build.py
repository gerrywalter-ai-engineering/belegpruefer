"""Generates notebooks/kaggle/belegpruefer_offline_eval.ipynb.

The notebook runs the offline profile on a free Kaggle GPU (T4) with a larger local model
(qwen2.5:7b via Ollama) over the dev split. No document leaves the notebook and no API key is
needed. Upload the notebook to Kaggle, enable GPU and internet (for the model download), run all.

    python notebooks/kaggle/build.py
"""

from __future__ import annotations

import json
from pathlib import Path

MODEL = "qwen2.5:7b"
CELLS = [
    ("markdown", "# Belegprüfer: offline eval on a Kaggle GPU

Runs the document agent with a local model "
                 f"(`{MODEL}` via Ollama) over the synthetic dev split. Nothing is sent to a cloud API."),
    ("code", "!apt-get -qq install -y zstd > /dev/null
"
             "!curl -fsSL https://ollama.com/install.sh | sh
"
             "import subprocess, time
"
             "subprocess.Popen(['ollama', 'serve'], stdout=open('/tmp/ollama.log', 'w'), stderr=subprocess.STDOUT)
"
             "time.sleep(8)
"
             f"!ollama pull {MODEL} > /dev/null && ollama pull qwen2.5:1.5b > /dev/null && ollama list"),
    ("code", "!git clone -q https://github.com/gerrywalter-ai-engineering/belegpruefer-invoice-audit-agent.git /tmp/bp
"
             "%cd /tmp/bp
"
             "!pip -q install -e '.[ocr]' || pip -q install -e ."),
    ("code", "!python -m belegpruefer.evals.dataset build --out data"),
    ("code", "import os, importlib.util
"
             f"os.environ['OLLAMA_MAIN_MODEL'] = '{MODEL}'
"
             "ocr = importlib.util.find_spec('rapidocr_onnxruntime') is not None
"
             "variant = '' if ocr else '--variant digital'  # without OCR, scanned invoices are skipped
"
             "print('OCR available:', ocr)
"
             "!python -m belegpruefer.evals.run --extractor llm --profile offline --split dev --limit 40 {variant} --name kaggle_offline_7b_dev40"),
    ("code", "!mkdir -p /kaggle/working/results && cp belegpruefer/evals/results/*kaggle_offline_7b* /kaggle/working/results/
"
             "!cat belegpruefer/evals/results/*kaggle_offline_7b_dev40.md"),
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
    print(out)


if __name__ == "__main__":
    main()
