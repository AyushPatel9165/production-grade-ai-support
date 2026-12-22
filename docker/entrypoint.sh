#!/usr/bin/env bash
# Small, explicit entrypoint: the same image runs the API, the ingester and
# one-off commands, so a deploy never needs a second Dockerfile.
set -euo pipefail

case "${1:-serve}" in
  serve)
    echo "[entrypoint] starting api on :${PORT} with ${WEB_CONCURRENCY} worker(s)"
    echo "[entrypoint] store=${STORE_BACKEND} llm=${LLM_PROVIDER:-mock} env=${APP_ENV}"
    exec uvicorn app.api.main:app \
      --host 0.0.0.0 \
      --port "${PORT}" \
      --workers "${WEB_CONCURRENCY}" \
      --proxy-headers \
      --forwarded-allow-ips='*' \
      --timeout-keep-alive 65 \
      --no-access-log
    ;;
  ingest)
    shift
    echo "[entrypoint] ingesting corpus (reset=${RESET_INDEX:-false})"
    exec python -m app.cli ingest "$@"
    ;;
  fetch)
    shift
    exec python scripts/fetch/fastapi_docs.py --manifest data/corpus.yaml --out data/raw "$@"
    ;;
  shell)
    exec /bin/bash
    ;;
  *)
    exec "$@"
    ;;
esac
