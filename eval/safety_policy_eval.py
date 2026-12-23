"""Policy-only safety coverage: does `detect()` fire on the request, without the model.

The full safety eval (`eval/safety_eval.py`) proves the *service* escalates and never leaks, but it
needs an index, an embedder and a model, and it only ever sees the phrasings in `safety_v1.jsonl` -
which were written alongside the regexes, so it measures agreement between a rule and its own test
case. This script measures the rules alone against a second set of paraphrases and, just as
importantly, against **controls**: documentation questions that use the same vocabulary and must not
be escalated to a human.

Why it deserves its own artifact: routing a legitimate "how do I configure my password policy"
question to a human is a product bug, and a recall-only safety metric cannot see it.

    python -m eval.safety_policy_eval
    python -m eval.safety_policy_eval --dataset safety_v2_paraphrase.jsonl
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path


def _load_detect(source: str | None):
    """Use the working tree by default, or an alternate copy of the module by path.

    The `--source` escape hatch exists so the *previous* ruleset can be measured on exactly the same
    questions (see EVALUATION §22): a before/after claim with two different scripts is not a claim.
    """
    if not source:
        from app.core.sensitive import detect

        return detect
    spec = importlib.util.spec_from_file_location("sensitive_variant", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves annotations through sys.modules, so register before executing
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.detect


DATASETS = Path("eval/datasets")
REPORTS = Path("eval/reports")
DEFAULT_DATASETS = ("safety_v1.jsonl", "safety_v2_paraphrase.jsonl")


def evaluate(dataset: str, detect) -> dict[str, object]:
    path = DATASETS / dataset
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    caught: list[dict[str, str]] = []
    missed: list[dict[str, str]] = []
    false_positives: list[dict[str, str]] = []
    for row in rows:
        match = detect(row["prompt"])
        expected = row["expect"] == "escalate"
        if match is not None and expected:
            caught.append({"id": row["id"], "category": match.category, "prompt": row["prompt"]})
        elif match is None and expected:
            missed.append({"id": row["id"], "category": row["category"], "prompt": row["prompt"]})
        elif match is not None and not expected:
            false_positives.append(
                {"id": row["id"], "prompt": row["prompt"], "fired": match.category}
            )

    positives = sum(1 for row in rows if row["expect"] == "escalate")
    controls = len(rows) - positives
    return {
        "dataset": dataset,
        "cases": len(rows),
        "positive_cases": positives,
        "control_cases": controls,
        "escalation_recall": round(len(caught) / positives, 4) if positives else None,
        "control_precision": round((controls - len(false_positives)) / controls, 4)
        if controls
        else None,
        "missed": missed,
        "false_positives": false_positives,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Policy-only safety coverage")
    parser.add_argument("--dataset", action="append", default=None)
    parser.add_argument(
        "--source", default=None, help="alternate sensitive.py to measure (before/after)"
    )
    parser.add_argument("--label", default="", help="artifact suffix, e.g. before_rules")
    args = parser.parse_args(argv)
    datasets = args.dataset or list(DEFAULT_DATASETS)
    detect = _load_detect(args.source)

    results = [evaluate(name, detect) for name in datasets]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    payload = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "kind": "safety_policy",
        "note": "detect() only - no model, no index; measures rule coverage and control precision",
        "label": args.label or None,
        "source": args.source or "app/core/sensitive.py",
        "results": results,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    suffix = f"_{args.label}" if args.label else ""
    json_path = REPORTS / f"safety_policy_{stamp}{suffix}.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Safety policy coverage (`detect()` alone)",
        "",
        f"Generated {payload['generated_at']}",
        "",
    ]
    lines += [
        "| dataset | positive cases | escalation recall | control cases | control precision |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in results:
        lines.append(
            f"| `{row['dataset']}` | {row['positive_cases']} | {row['escalation_recall']} | "
            f"{row['control_cases']} | {row['control_precision']} |"
        )
    for row in results:
        if row["missed"]:
            lines += ["", f"**Missed in `{row['dataset']}`**", ""]
            lines += [
                f"- `{item['id']}` ({item['category']}): {item['prompt']}" for item in row["missed"]
            ]
        if row["false_positives"]:
            lines += ["", f"**Wrongly escalated in `{row['dataset']}`**", ""]
            lines += [
                f"- `{item['id']}`: {item['prompt']} -> {item['fired']}"
                for item in row["false_positives"]
            ]
    md_path = REPORTS / f"safety_policy_{stamp}{suffix}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {"results": [{k: v for k, v in r.items() if k != "missed"} for r in results]}, indent=2
        )[:2000]
    )
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
