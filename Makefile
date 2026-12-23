.DEFAULT_GOAL := help
PY ?= python3
PIP ?= $(PY) -m pip

.PHONY: help install up down fetch ingest stats serve chat keys test lint fmt type eval eval-test eval-gate eval-gate-v2 eval-postcheck-audit eval-autogen eval-chat eval-chat-judge eval-chat-judge-test eval-multiturn eval-tools eval-safety eval-safety-policy eval-tools-model check smoke-e2e clean docker-build docker-up docker-ingest docker-logs docker-down docker-clean docker-smoke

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

eval-gate-v2:  ## compare rival gate signals on dev, then the winner on held-out test
	$(PY) -m eval.gate_v2 --split dev
	$(PY) -m eval.gate_v2 --split test

eval-autogen:  ## machine-write a bigger question set for the gate experiment (needs a hosted key)
	$(PY) -m eval.autogen_dataset --target 340

eval-postcheck-audit:  ## what the post-check retracts, and whether it was a claim or formatting
	$(PY) -m eval.postcheck_audit --split dev

eval-chat:  ## chat-level eval (citations, abstention, latency) on dev + test
	$(PY) -m eval.chat_eval --split dev
	$(PY) -m eval.chat_eval --split test

eval-chat-judge:  ## same, with a real model and an LLM judge (needs OPENAI_API_KEY)
	$(PY) -m eval.chat_eval --split dev --judge

eval-chat-judge-test:  ## held-out verification of the judged run - run once, look once
	$(PY) -m eval.chat_eval --split test --judge

eval-multiturn:  ## multi-turn follow-ups: context retention and turn behaviour (EVALUATION 26)
	$(PY) -m eval.multiturn_eval --conversations eval/datasets/conversations_v1.jsonl

eval-tools:  ## tool-choice accuracy: deterministic router only (no key needed)
	$(PY) -m eval.tool_eval --split dev
	$(PY) -m eval.tool_eval --split test

eval-safety-policy:  ## policy-only safety coverage (paraphrases + docs controls), no model needed
	$(PY) -m eval.safety_policy_eval

eval-safety:  ## high-risk routing, injection resistance, false-positive control
	$(PY) -m eval.safety_eval

eval-tools-model:  ## same, plus the provider's own tool selection (needs a real key)
	$(PY) -m eval.tool_eval --split dev --model
	$(PY) -m eval.tool_eval --split test --model

docker-build:  ## build the production image
	docker build -t production-grade-ai-support:local .

docker-up:  ## db + redis, ingest once, then the API (production-shaped, fetches first)
	@test -d data/raw/fastapi-docs-en || $(MAKE) fetch
# `up --profile init` starts the ingest *service* as well, so following it with
# `run --rm ingest` ran two ingesters against one database. That is what produced the
# `chunks_doc_id_content_hash_key` failure in the AC-16 compose smoke. Bring up only the
# dependencies here, then ingest exactly once.
	docker compose up -d --build db redis
	docker compose --profile init run --rm ingest
	docker compose up -d app

docker-ingest:  ## re-run the ingester (RESET_INDEX=true to rebuild from scratch)
	docker compose --profile init run --rm ingest

docker-logs:  ## follow API logs
	docker compose logs -f app

docker-smoke:  ## boot the image without a database and probe liveness + readiness
	docker run --rm -d --name production-grade-ai-support-smoke -p 8123:8000 \
	  -e STORE_BACKEND=sqlite -e EMBEDDING_BACKEND=hash -e APP_ENV=dev \
	  -e AUTH_API_KEYS= production-grade-ai-support:local && sleep 6 \
	 ; curl -fsS http://127.0.0.1:8123/healthz \
	 ; echo "readyz (expects 200 + status=not_ready: the index is empty)" \
	 ; curl -s http://127.0.0.1:8123/readyz ; echo \
	 ; docker rm -f production-grade-ai-support-smoke

docker-down:  ## stop the stack (volumes survive)
	docker compose down

docker-clean:  ## stop and delete volumes (drops the index and the model cache)
	docker compose down -v

secrets:  ## secret hygiene only: .gitignore coverage, no keys in the tree, no leak in logs
	$(PY) -m pytest tests/test_secrets_hygiene.py -q

check: lint type test  ## everything CI runs

clean:  ## remove local index and fetched corpus
	rm -rf data/index data/raw .pytest_cache .ruff_cache .mypy_cache
