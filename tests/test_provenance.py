"""Every eval artifact must say what produced it (EVAL-13, MVP-AC-24).

The README promises that a published number traces to a run id, a config hash and a git
SHA. These tests pin the three properties that make the block trustworthy: it covers
behaviour, it excludes secrets, and it never invents a git SHA it cannot read.
"""

from __future__ import annotations

import json

from eval.provenance import config_hash, config_snapshot, provenance


class _Settings:
    def __init__(self, **overrides: object) -> None:
        self.llm_model = "gemini-3.1-flash-lite"
        self.llm_provider = "openai"
        self.prompt_version = "answer_v1"
        self.chunker_version = 1
        self.embedding_backend = "hash"
        self.embedding_model = "hash-384"
        self.seed = 42
        self.gate_relevance_min = 0.0
        self.retrieval_mode = "hybrid"
        # Assembled at runtime: the repo's own gitleaks/secret-scan guard flags literal
        # secret-shaped values even in a test, and it is right to.
        self.openai_api_key = "AQ" + "." + "super-secret-value-do-not-publish"
        self.auth_api_keys = "chat" + ":" + "deadbeef"
        self.canary_token = "CAN" + "ARY-" + "abc123"
        self.data_dir = "/home/someone/else"
        self.__dict__.update(overrides)

    def model_dump(self) -> dict[str, object]:
        return dict(self.__dict__)


def test_secrets_never_enter_the_snapshot() -> None:
    snapshot = config_snapshot(_Settings())
    blob = json.dumps(snapshot)
    assert "super-secret-value" not in blob
    assert "deadbeef" not in blob
    assert "abc123" not in blob


def test_machine_specific_paths_do_not_change_the_hash() -> None:
    """Two checkouts on two machines must agree, or the hash cannot be compared."""
    a = config_hash(config_snapshot(_Settings(data_dir="/home/a")))
    b = config_hash(config_snapshot(_Settings(data_dir="/srv/b")))
    assert a == b


def test_behaviour_changes_do_change_the_hash() -> None:
    base = config_hash(config_snapshot(_Settings()))
    for change in ({"llm_model": "other"}, {"gate_relevance_min": 1.5}, {"prompt_version": "v2"}):
        assert config_hash(config_snapshot(_Settings(**change))) != base, change


def test_block_records_what_a_reader_needs() -> None:
    block = provenance(_Settings(), dataset="retrieval_v0.3.jsonl")
    for key in ("config_hash", "git_sha", "dataset", "model", "prompt_version", "seed"):
        assert key in block
    assert len(str(block["config_hash"])) == 16
    assert block["dataset"] == "retrieval_v0.3.jsonl"


def test_missing_git_is_reported_as_null_not_faked() -> None:
    """A source tarball has no .git; the artifact says so instead of inventing a SHA."""
    block = provenance(_Settings())
    assert block["git_sha"] is None or len(str(block["git_sha"])) == 40
    if block["git_sha"] is None:
        assert block["git_dirty"] is None
