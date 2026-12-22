# syntax=docker/dockerfile:1
#
# Two stages: a builder that installs the package into a venv, and a slim runtime
# that only carries the venv, the code and the model cache. The image runs as a
# non-root user and exposes a healthcheck that the compose stack waits on.
#
# The embedding model is downloaded at first use into FASTEMBED_CACHE_PATH. Mount a
# volume there in production so a redeploy does not re-download ~90 MB.

FROM python:3.11-slim AS builder

# WITH_EXTRAS=0 builds a lean image without the local embedding/rerank models;
# CI uses it for the smoke build, production keeps the default.
ARG WITH_EXTRAS=1

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build
# `app/` is copied before the install so the wheel actually contains the package
# (setuptools' packages.find only sees what is in the build context).
COPY pyproject.toml README.md ./
COPY app ./app
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# The extras are optional on purpose: if the fastembed wheels are unavailable for
# the platform, the image still builds and the hash embedder keeps tests/demo alive.
# `docs` is pypdf (~1 MB, pure Python): PDF ingestion (KB-02) must work in the image, not
# only in a developer venv. `fastembed` stays optional because its wheels are platform-bound.
RUN pip install --upgrade pip \
 && if [ "$WITH_EXTRAS" = "1" ]; then \
      pip install ".[fastembed,docs]" || pip install ".[docs]" || pip install .; \
    else \
      pip install ".[docs]" || pip install .; \
    fi


FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    FASTEMBED_CACHE_PATH=/cache/fastembed \
    HF_HOME=/cache/hf \
    APP_ENV=prod \
    STORE_BACKEND=postgres \
    PORT=8000 \
    WEB_CONCURRENCY=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 appuser

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY app ./app
COPY eval ./eval
COPY scripts ./scripts
COPY data/corpus.yaml ./data/corpus.yaml
COPY docker/entrypoint.sh ./docker/entrypoint.sh

RUN chmod +x ./docker/entrypoint.sh \
 && mkdir -p /cache/fastembed /cache/hf /app/data/index \
 && chown -R appuser:appuser /app /cache

USER appuser
EXPOSE 8000

# /healthz answers without touching the store, so a slow index never blocks liveness.
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

ENTRYPOINT ["./docker/entrypoint.sh"]
CMD ["serve"]
