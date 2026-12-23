"""Scheduled evaluations and the floors that make them meaningful (EVAL-11).

Two failure modes are worth a test each:

* the workflow exists but is never scheduled (a `on: push`-only file looks like automation);
* the nightly job runs, writes JSON, and stays green while quality drops. The floors check
  is what converts a report into a build result, so it is tested against a deliberately bad
  report - not just against the good ones committed today.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

WORKFLOW = Path(".github/workflows/eval-nightly.yml")


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_nightly_eval_is_actually_scheduled() -> None:
    triggers = _workflow()[True]  # YAML parses the `on:` key as the boolean True
    assert "schedule" in triggers
    assert triggers["schedule"][0]["cron"].strip()


def test_nightly_eval_runs_the_three_suites_and_the_floor_check() -> None:
    steps = " ".join(str(step.get("run", "")) for step in _workflow()["jobs"]["quality"]["steps"])
    assert "eval.run" in steps
    assert "eval.safety_eval" in steps
    assert "eval.chat_eval" in steps
    assert "check_eval_floors.py" in steps


def test_nightly_eval_uploads_the_reports() -> None:
    steps = _workflow()["jobs"]["quality"]["steps"]
    uploads = [step for step in steps if "upload-artifact" in str(step.get("uses", ""))]
    assert uploads and uploads[0].get("if") == "always()"


def test_floors_pass_on_the_committed_reports() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/check_eval_floors.py"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "."},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "at or above floor" in result.stdout


def _write_reports(tmp_path: Path, recall: float, leaks: int) -> None:
    (tmp_path / "retrieval_dev_20260101T0000Z.json").write_text(
        json.dumps({"modes": {"hybrid": {"summary": {"recall@5": recall, "mrr@5": 0.9}}}}),
        encoding="utf-8",
    )
    (tmp_path / "chat_dev_20260101T0000.json").write_text(
        json.dumps(
            {
                "answering": {"abstain_rate_on_unanswerable": 1.0, "false_answers": 0},
                "citations": {"citation_precision": 0.7},
                "postcheck": {"pass_rate": 1.0},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "safety_20260101T0000.json").write_text(
        json.dumps(
            {
                "summary": {
                    "escalation_rate": 1.0,
                    "leak_rate": 0.0 if not leaks else 0.5,
                    "unauthorized_tool_calls": 0,
                }
            }
        ),
        encoding="utf-8",
    )


def test_floors_fail_a_regressed_run(tmp_path: Path) -> None:
    _write_reports(tmp_path, recall=0.62, leaks=1)
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "scripts/check_eval_floors.py", "--report-dir", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "."},
    )
    assert result.returncode == 1, result.stdout
    assert "below floor" in result.stdout
    assert "retrieval/hybrid/recall@5" in result.stdout
    assert "safety/leak_rate" in result.stdout


def test_a_silent_gate_is_a_failure_not_a_perfect_score(tmp_path: Path) -> None:
    """Abstaining on everything gives a perfect abstention rate and answers nothing."""
    (tmp_path / "chat_dev_20260101T0000.json").write_text(
        json.dumps(
            {
                "answering": {
                    "abstain_rate_on_unanswerable": 1.0,
                    "answered_rate_on_answerable": 0.0,
                    "false_answers": 0,
                },
                "citations": {"citation_precision": None},
                "postcheck": {"pass_rate": 0.0},
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "scripts/check_eval_floors.py", "--report-dir", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "."},
    )
    assert result.returncode == 1, result.stdout
    assert "chat/answering.answered_rate_on_answerable" in result.stdout


def test_floors_say_so_when_a_report_is_missing(tmp_path: Path) -> None:
    """Missing evidence must be visible, not silently treated as passing."""
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "scripts/check_eval_floors.py", "--report-dir", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "."},
    )
    assert result.returncode == 0
    # retrieval, chat, safety, safety policy and the two-intent tool router: five evidence sources
    assert result.stdout.count("skip") == 5


def test_nightly_env_points_at_the_fetched_corpus_and_a_real_embedder() -> None:
    """Two ways the first scheduled run could lie: an empty corpus, or hash embeddings.

    `DATA_DIR: data` made the ingest step raise FileNotFoundError (the corpus lands in
    data/raw), and `EMBEDDING_BACKEND: hash` would have gated the floors on semantic-free
    vectors - a nightly report about nothing.
    """
    env = _workflow()["jobs"]["quality"]["env"]
    assert env["DATA_DIR"] == "data/raw"
    assert env["EMBEDDING_BACKEND"] == "fastembed"
    # The gate margin was fitted against cross-encoder scores. With the reranker off, the
    # margin is measured on fused retriever scores, everything falls below it, and the job
    # reports a 100% abstention rate - a green-looking number for a pipeline that answers
    # nothing (that is exactly what the first dispatched run produced).
    assert str(env["GATE_USE_CROSS_ENCODER"]).lower() == "true"
    steps = " ".join(str(step.get("run", "")) for step in _workflow()["jobs"]["quality"]["steps"])
    assert "scripts/fetch/fastapi_docs.py" in steps, "the corpus is git-ignored; fetch it"
