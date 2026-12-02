FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml README.md ./
COPY belegpruefer ./belegpruefer
RUN uv pip install --system ".[ocr]"

ENV BELEGPRUEFER_DATA_DIR=/data LLM_PROFILE=offline-small
VOLUME ["/data"]
EXPOSE 8820
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8820/health')"
CMD ["uvicorn", "belegpruefer.app.api:app", "--host", "0.0.0.0", "--port", "8820"]
