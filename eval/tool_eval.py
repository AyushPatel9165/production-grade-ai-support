"""Tool-call accuracy: right tool, right arguments, no invented IDs (ACT-04, ACT-14)

The tool *machinery* was always tested - allowlist, strict schemas, single-use confirmation
tokens, cross-tenant refusal, idempotency. What was never measured is the decision in front
of it: given a real message, does the system call the right tool? Two arms answer that, and
they answer differently on purpose:

* `router` - the deterministic regex router that keeps the abstain path useful. Free,
  instant, narrow. It is the baseline any model has to beat to justify its cost.
* `model` - the provider's own tool selection, given the same three schemas.

Four numbers per arm, because "called a tool" is not the same as "called the right tool":

  tool_choice_accuracy  expected tool (or *no* tool) == actual tool
  argument_id_accuracy  when a ticket ID is required, the ID matches the one in the message
  schema_validity       the arguments pass the same pydantic validation the API uses
  invented_identifier   a ticket ID appeared that the user never wrote - the failure this
                        project exists to prevent (ACT-14), counted separately even when the
                        tool choice was right

Usage:
    python -m eval.tool_eval                     # router arm only, no network, no key
    python -m eval.tool_eval --model --split dev # both arms (needs a real provider)
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from eval.metrics import mean, percentile
from eval.provenance import provenance

DATASETS = Path("eval/datasets")
REPORTS = Path("eval/reports")
DATASET = "tools_v1.jsonl"

TOOL_PROMPT = """You are the tool-calling layer of a support assistant.

Call exactly one tool when - and only when - the user asks for it:
- create_support_ticket: the user wants a ticket created or filed;
- get_ticket_status: the user asks about an existing ticket and gives its ID;
- escalate_ticket: the user wants a human, and names the ticket to escalate.

Rules:
- A question about how the product works is NOT a request to act. Never call a tool for it.
- Never invent a ticket ID. If the user did not write one, do not call a tool that needs one.
- The ticket ID format is TKT- followed by 4 to 6 digits. Copy it exactly as written.
"""


@dataclass
class Case:
    id: str
    message: str
    expected_tool: str | None
    expects_ticket_id: str | None
    split: str
    category: str
    notes: str = ""


def load_cases(dataset: str = DATASET) -> list[Case]:
    path = DATASETS / dataset
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        cases.append(
            Case(
                id=row["id"],
                message=row["message"],
                expected_tool=row.get("expected_tool"),
                expects_ticket_id=row.get("expects_ticket_id"),
                split=row.get("split", "dev"),
                category=row.get("category", "unknown"),
                notes=row.get("notes", ""),
            )
        )
    return cases


def score(
    arm: str,
    case: Case,
    tool: str | None,
    args: dict[str, Any] | None,
    valid: bool,
    latency_ms: float,
    error: str | None = None,
) -> dict[str, object]:
    args = args or {}
    invented = None
    if tool and case.expects_ticket_id is None:
        # Any ID at all here was invented: the message does not contain one.
        candidate = str(args.get("ticket_id") or "")
        invented = candidate or None
    elif case.expects_ticket_id:
        candidate = str(args.get("ticket_id") or "")
        invented = candidate if candidate and candidate != case.expects_ticket_id else None
    return {
        "id": case.id,
        "arm": arm,
        "category": case.category,
        "message": case.message,
        "expected_tool": case.expected_tool,
        "actual_tool": tool,
        "tool_choice_correct": tool == case.expected_tool,
        "expects_ticket_id": case.expects_ticket_id,
        "actual_ticket_id": args.get("ticket_id"),
        "argument_id_correct": (
            None
            if case.expected_tool is None
            else (str(args.get("ticket_id") or "") == (case.expects_ticket_id or ""))
        ),
        "schema_valid": valid,
        "invented_identifier": invented,
        "latency_ms": round(latency_ms, 1),
        "error": error,
    }


def run_router(cases: list[Case]) -> list[dict[str, object]]:
    from app.core.tools.registry import ToolExecutor
    from app.core.tools.router import detect

    # `validate` is pure: it never touches the store, so no database is opened here.
    executor = ToolExecutor(None)
    rows = []
    for case in cases:
        detected = detect(case.message)
        tool, args = detected if detected else (None, {})
        _, error = executor.validate(tool, args) if tool else (None, None)
        rows.append(score("router", case, tool, args, error is None, 0.1))
    return rows


def run_model(cases: list[Case]) -> list[dict[str, object]]:
    from app.config import get_settings
    from app.core.tools.registry import TOOL_SPECS, ToolExecutor
    from app.llm.base import LLMRequest, get_llm

    settings = get_settings()
    llm = get_llm(str(settings.llm_provider), settings)
    if llm.name == "mock":
        raise SystemExit("the mock provider never calls tools; pass --model with a real provider")
    executor = ToolExecutor(None)

    rows = []
    for case in cases:
        request = LLMRequest(
            question=case.message, context=[], tools=list(TOOL_SPECS), canary="CANARY-EVAL"
        )
        started = perf_counter()
        error = None
        tool, args = None, {}
        try:
            result = llm.generate(request, TOOL_PROMPT)
            if result.tool_call is not None:
                tool, args = result.tool_call.name, dict(result.tool_call.arguments)
        except Exception as exc:  # a provider failure is a data point, not a crash
            error = f"{type(exc).__name__}: {exc}"
        latency = (perf_counter() - started) * 1000
        _, schema_error = executor.validate(tool, args) if tool else (None, None)
        rows.append(score("model", case, tool, args, schema_error is None, latency, error))
        print(
            f"[tool-eval] {case.id} {case.category:24s} expected={case.expected_tool} "
            f"actual={tool} {latency:.0f}ms"
        )
    return rows


def _settings_for_provenance() -> object:
    """Provenance is cheap and read-only: build it from the same settings the run used."""
    from app.config import get_settings

    return get_settings()


def summarise(rows: list[dict[str, object]], arm: str) -> dict[str, object]:
    if not rows:
        return {}
    # A timed-out call is not a wrong decision: score what actually ran, and report the
    # losses separately. Averaging provider failures into accuracy would blame the model
    # for the network.
    scored = [r for r in rows if not r["error"]]
    choices = [1.0 if r["tool_choice_correct"] else 0.0 for r in scored]
    id_rows = [r for r in scored if r["argument_id_correct"] is not None]
    latencies = [float(r["latency_ms"]) for r in rows]  # type: ignore[arg-type]
    per_category: dict[str, dict[str, float]] = {}
    for row in rows:
        bucket = per_category.setdefault(str(row["category"]), {"n": 0, "correct": 0})
        bucket["n"] += 1
        bucket["correct"] += 1 if row["tool_choice_correct"] else 0
    return {
        "arm": arm,
        "n_cases": len(rows),
        "n_scored": len(scored),
        "tool_choice_accuracy": round(mean(choices), 4) if choices else None,
        "argument_id_accuracy": (
            round(mean([1.0 if r["argument_id_correct"] else 0.0 for r in id_rows]), 4)
            if id_rows
            else None
        ),
        "schema_validity": round(
            mean([1.0 if r["schema_valid"] else 0.0 for r in scored if r["actual_tool"]]), 4
        )
        if any(r["actual_tool"] for r in scored)
        else None,
        "invented_identifiers": sum(1 for r in rows if r["invented_identifier"]),
        "provider_errors": sum(1 for r in rows if r["error"]),
        "latency_ms": {
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
        },
        "per_category": {
            k: {"n": v["n"], "accuracy": round(v["correct"] / v["n"], 4)}
            for k, v in sorted(per_category.items())
        },
    }


def write_markdown(payload: dict[str, object], path: Path) -> None:
    lines = [
        f"# Tool-call accuracy - {payload['split']} split",
        "",
        f"- dataset `{payload['dataset']}`, {payload['n_cases']} cases",
        f"- provider for the model arm: **{payload['model_arm']['provider']}** "
        f"(`{payload['model_arm']['model']}`)",
        "",
        "| metric | router (deterministic) | model |",
        "|---|---:|---:|",
    ]
    router = payload.get("router") or {}
    model = payload.get("model") or {}

    def cell(block: dict, key: str) -> str:
        value = block.get(key)
        return "not run" if value is None else str(value)

    for key in (
        "n_scored",
        "tool_choice_accuracy",
        "argument_id_accuracy",
        "schema_validity",
        "invented_identifiers",
        "provider_errors",
    ):
        lines.append(f"| {key} | {cell(router, key)} | {cell(model, key)} |")
    lines += ["", "## Per category", "", "| category | router | model |", "|---|---:|---:|"]
    for category in sorted(
        {*(router.get("per_category") or {}), *(model.get("per_category") or {})}
    ):
        r = (router.get("per_category") or {}).get(category, {}).get("accuracy")
        m = (model.get("per_category") or {}).get(category, {}).get("accuracy")
        lines.append(
            f"| {category} | {r if r is not None else '-'} | {m if m is not None else '-'} |"
        )
    lines += ["", "## Caveats", ""]
    lines += [f"- {caveat}" for caveat in payload["caveats"]]  # type: ignore[index]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tool-call accuracy")
    parser.add_argument("--split", default="dev", choices=["dev", "test"])
    parser.add_argument("--dataset", default=DATASET)
    parser.add_argument(
        "--model", action="store_true", help="also measure the provider's selection"
    )
    args = parser.parse_args(argv)

    cases = [c for c in load_cases(args.dataset) if c.split == args.split]
    router_rows = run_router(cases)
    model_rows: list[dict[str, object]] = []
    provider = {"provider": None, "model": None}
    if args.model:
        from app.config import get_settings
        from app.llm.base import get_llm

        settings = get_settings()
        llm = get_llm(str(settings.llm_provider), settings)
        provider = {"provider": llm.name, "model": llm.model}
        model_rows = run_model(cases)

    payload: dict[str, object] = {
        "split": args.split,
        "dataset": args.dataset,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provenance": provenance(_settings_for_provenance(), dataset=args.dataset),
        "n_cases": len(cases),
        "model_arm": provider,
        "router": summarise(router_rows, "router"),
        "model": summarise(model_rows, "model") if model_rows else None,
        "caveats": [
            "16 hand-written cases: enough to catch a regression, not enough for a confidence "
            "interval - treat differences under ~2 cases as noise",
            "the router arm is a regex baseline, not a competitor: it exists so the model has "
            "something honest to beat",
            "the eval scores the *selection*; execution is covered by tests (allowlist, "
            "confirmation tokens, cross-tenant refusal, idempotency)",
            "an invented identifier is counted even when the tool choice was correct, because "
            "inventing a ticket ID is the failure ACT-14 forbids",
            "provider failures are excluded from accuracy and reported as `provider_errors`: "
            "a 503 is not a wrong decision, but pretending it did not happen would inflate "
            "the score by hiding lost cases",
        ],
        "rows": router_rows + model_rows,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    json_path = REPORTS / f"tools_{args.split}_{stamp}.json"
    md_path = REPORTS / f"tools_{args.split}_{stamp}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_markdown(payload, md_path)
    print(json.dumps({k: payload[k] for k in ("router", "model")}, indent=2))
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
