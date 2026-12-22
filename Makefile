.DEFAULT_GOAL := help
PY ?= python3
PIP ?= $(PY) -m pip

.PHONY: help install up down fetch ingest stats serve chat keys test lint fmt type eval eval-test eval-gate eval-chat check clean

help:  ## show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-12s %s\n", $$1, $$2}'

install:  ## install the package with dev + embedding extras into the current env
	$(PIP) install -e ".[dev]" fastembed

up:  ## start postgres (pgvector) + redis
	docker compose up -d db redis

down:  ## stop the local stack
	docker compose down

fetch:  ## download the approved corpus described in data/corpus.yaml
	$(PY) scripts/fetch/fastapi_docs.py --manifest data/corpus.yaml --out data/raw

ingest:  ## chunk + embed the corpus into the configured store
	$(PY) -m app.cli ingest

stats:  ## show store counts and index metadata
	$(PY) -m app.cli stats

serve:  ## run the API on :8000
	$(PY) -m app.cli serve --port 8000

chat:  ## ask one question through the full pipeline: make chat Q="how do I add CORS?"
	$(PY) -m app.cli chat "$(Q)"

keys:  ## hash an API key for AUTH_API_KEYS: make keys KEY=secret SCOPES="chat ticket"
	$(PY) -m app.cli keys "$(KEY)" --scopes $(or $(SCOPES),chat ticket)

test:  ## run the test suite
	$(PY) -m pytest -q

lint:  ## ruff lint
	$(PY) -m ruff check .

fmt:  ## ruff format + autofix
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

type:  ## mypy on the domain layer
	$(PY) -m mypy app

eval:  ## retrieval evaluation on the dev split
	$(PY) -m eval.run --split dev --modes dense hybrid hybrid_rerank --force-rerank

eval-test:  ## retrieval evaluation on the held-out test split
	$(PY) -m eval.run --split test --modes dense hybrid hybrid_rerank --force-rerank

eval-gate:  ## calibrate the grounding gate on dev, then verify on the held-out test split
	$(PY) -m eval.gate --split dev
	$(PY) -m eval.gate --split test --use-dev

eval-chat:  ## chat-level eval (citations, abstention, latency) on dev + test
	$(PY) -m eval.chat_eval --split dev
	$(PY) -m eval.chat_eval --split test

check: lint type test  ## everything CI runs

clean:  ## remove local index and fetched corpus
	rm -rf data/index data/raw .pytest_cache .ruff_cache .mypy_cache
