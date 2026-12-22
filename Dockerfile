# Multi-stage, non-root image. Python 3.11 slim; the embedding/rerank models are
# downloaded on first use into the cache path below, so the image stays small.
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/cache/fastembed

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
RUN pip install --no-cache-dir -e ".[fastembed]" || pip install --no-cache-dir .

COPY app ./app
COPY eval ./eval
COPY scripts ./scripts
COPY data/corpus.yaml ./data/corpus.yaml

RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /cache/fastembed \
 && chown -R appuser:appuser /app /cache
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8000/healthz || exit 1

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
