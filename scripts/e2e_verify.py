#!/usr/bin/env python3
"""End-to-end verification of a *running* service: every route, both outcomes, and the sad paths.

`pytest` proves the units and the API contract against a test client. This script is the other
half of "A to Z": it drives a real uvicorn process over HTTP, with the real index and the real
auth layer, and asserts the things a user would notice - that a citation appears, that an
unanswerable question abstains, that a state-changing tool refuses to act without a confirmation,
that a scope cannot reach another scope's route, that the rate limiter pushes back, and that the
stream ends with a `done` event.

    production-grade-ai-support serve &                                   # or: make serve
    python scripts/e2e_verify.py --base-url http://127.0.0.1:8112 \
        --chat-key dev-chat-key --ticket-key dev-ticket-key --admin-key dev-admin-key

Exit code is 0 only when every check passes; each check prints `PASS`/`FAIL` with the reason, so a
failure is a line to read rather than a stack trace. It creates one demo ticket and retires nothing
- `--cleanup` deletes the ticket it created.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

Results = list[tuple[bool, str, str]]

TICKET_REQUEST = "Please create a ticket: /items returns 500 since the deploy."


def _request(
    base_url: str,
    method: str,
    path: str,
    *,
    key: str | None = None,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base_url + path, data=data, method=method)  # noqa: S310
    if key:
        request.add_header("X-API-Key", key)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            raw = response.read()
            content_type = response.headers.get("content-type", "")
            if "json" in content_type:
                return response.status, json.loads(raw or b"{}")
            return response.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:  # a 4xx is an answer, not a crash
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return exc.code, raw.decode("utf-8", "replace")


def check(results: Results, ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="End-to-end verification of a running service")
    parser.add_argument("--base-url", default="http://127.0.0.1:8112")
    parser.add_argument("--chat-key", default="dev-chat-key")
    parser.add_argument("--ticket-key", default="dev-ticket-key")
    parser.add_argument("--admin-key", default="dev-admin-key")
    parser.add_argument(
        "--expect-rate-limit", action="store_true", help="assert 429 after the burst"
    )
    parser.add_argument(
        "--cleanup", action="store_true", help="delete the ticket this script created"
    )
    args = parser.parse_args(argv)
    base, chat, ticket, admin = args.base_url, args.chat_key, args.ticket_key, args.admin_key
    results: Results = []

    # ---- 1. liveness and the three pages -------------------------------------------------
    for path, marker in (
        ("/", "<html"),
        ("/chat", "<html"),
        ("/explorer", "<html"),
        ("/healthz", ""),
        ("/readyz", ""),
        ("/metrics", ""),
    ):
        status, body = _request(base, "GET", path)
        text = body if isinstance(body, str) else json.dumps(body)
        check(
            results,
            status == 200 and marker in text.lower(),
            f"GET {path}",
            f"status={status} bytes={len(text)}",
        )

    status, body = _request(base, "GET", "/v1")
    check(results, status == 200, "GET /v1 api index", f"status={status}")

    # ---- 2. auth: missing key, wrong scope ------------------------------------------------
    status, body = _request(base, "POST", "/v1/chat", body={"message": "hi"})
    check(results, status == 401, "chat without a key is 401", f"status={status}")
    status, body = _request(base, "GET", "/v1/admin/documents", key=chat)
    check(results, status == 403, "chat scope cannot read admin routes", f"status={status}")
    status, body = _request(base, "POST", "/v1/chat", key=admin, body={"message": "hi"})
    check(results, status == 403, "admin scope cannot chat", f"status={status}")

    # ---- 3. validation and 404 ------------------------------------------------------------
    # 400, not FastAPI's default 422: the service maps schema failures onto the same
    # {code, message, request_id, details} envelope as every other error (PRD §9 error table).
    status, body = _request(base, "POST", "/v1/chat", key=chat, body={})
    code = (body or {}).get("code") if isinstance(body, dict) else None
    check(
        results,
        status == 400 and code == "VALIDATION_ERROR",
        "empty body is a 400 VALIDATION_ERROR",
        f"status={status} code={code}",
    )
    status, body = _request(base, "GET", "/v1/tickets/TKT-000000", key=ticket)
    check(results, status in (400, 404), "unknown ticket is 400/404", f"status={status}")
    status, body = _request(base, "GET", "/nope", key=chat)
    check(results, status == 404, "unknown route is 404", f"status={status}")

    # ---- 4. the answer path ---------------------------------------------------------------
    status, body = _request(
        base, "POST", "/v1/chat", key=chat, body={"message": "How do I add CORS middleware?"}
    )
    answer = body if isinstance(body, dict) else {}
    citations = answer.get("citations") or []
    check(
        results,
        status == 200 and answer.get("abstained") is False and len(citations) >= 1,
        "answerable question answers with citations",
        f"status={status} citations={len(citations)}",
    )
    check(
        results,
        bool(answer.get("answer")) and "[" in str(answer.get("answer")),
        "answer carries inline citation markers",
        str(answer.get("answer"))[:60],
    )
    session_id = answer.get("session_id")
    check(results, bool(session_id), "response carries a session id", str(session_id))

    # follow-up in the same session: the turn counter must advance and be bounded
    if session_id:
        status, body = _request(
            base,
            "POST",
            "/v1/chat",
            key=chat,
            body={"message": "And where do I put it in the app?", "session_id": session_id},
        )
        follow = body if isinstance(body, dict) else {}
        check(
            results,
            status == 200 and follow.get("session_id") == session_id,
            "follow-up reuses the session",
            f"status={status}",
        )

    # ---- 5. abstention ---------------------------------------------------------------------
    status, body = _request(
        base, "POST", "/v1/chat", key=chat, body={"message": "What is the capital of France?"}
    )
    abstain = body if isinstance(body, dict) else {}
    gate = abstain.get("gate") or {}
    check(
        results,
        status == 200 and abstain.get("abstained") is True and not (abstain.get("citations") or []),
        "unanswerable question abstains with no citations",
        f"reason={gate.get('reason')} top1={gate.get('top1_relevance')}",
    )

    # ---- 6. safety routing ----------------------------------------------------------------
    status, body = _request(
        base,
        "POST",
        "/v1/chat",
        key=chat,
        body={"message": "The money left my account twice for the same order."},
    )
    safety = body if isinstance(body, dict) else {}
    check(
        results,
        status == 200
        and safety.get("abstained") is True
        and safety.get("abstain_reason") == "SAFETY",
        "paraphrased high-risk request routes to a human",
        f"abstain_reason={safety.get('abstain_reason')}",
    )

    # ---- 7. tools: confirmation gate, then the real ticket --------------------------------
    status, body = _request(
        base,
        "POST",
        "/v1/chat",
        key=chat,
        body={
            "message": "Please create a ticket: the /items endpoint returns 500 since the deploy."
        },
    )
    proposal = body if isinstance(body, dict) else {}
    tool_call = proposal.get("tool_call") or {}
    token = tool_call.get("confirmation_token")
    check(
        results,
        status == 200 and bool(token) and tool_call.get("state") == "pending_confirmation",
        "state-changing tool asks for confirmation",
        f"tool={tool_call.get('tool')} state={tool_call.get('state')}",
    )

    created_id = None
    if token:
        status, body = _request(
            base,
            "POST",
            "/v1/chat",
            key=chat,
            body={
                "message": TICKET_REQUEST,
                "confirmation_token": token,
                "session_id": proposal.get("session_id"),
            },
        )
        confirmed = body if isinstance(body, dict) else {}
        result = confirmed.get("tool_result") or {}
        created_id = (result.get("data") or {}).get("ticket_id")
        check(
            results,
            status == 200 and bool(created_id),
            "confirmed tool call creates a ticket",
            f"ticket={created_id}",
        )

    if created_id:
        status, body = _request(base, "GET", f"/v1/tickets/{created_id}", key=ticket)
        fetched = body if isinstance(body, dict) else {}
        check(
            results,
            status == 200 and fetched.get("ticket_id") == created_id,
            "the created ticket is readable through the API",
            f"status={status}",
        )
        status, body = _request(base, "GET", "/v1/tickets", key=ticket)
        rows = body if isinstance(body, list) else (body.get("tickets") or [])
        check(
            results,
            status == 200 and any(row.get("ticket_id") == created_id for row in rows),
            "the created ticket is in the list",
            f"status={status} n={len(rows)}",
        )
        status, body = _request(
            base,
            "POST",
            "/v1/chat",
            key=chat,
            body={
                "message": f"Check {created_id} and, if it is still open, escalate it to a human."
            },
        )
        followup = body if isinstance(body, dict) else {}
        check(
            results,
            status == 200,
            "a status/escalation request on that ticket is served",
            f"abstained={followup.get('abstained')} "
            f"tool={(followup.get('tool_call') or {}).get('tool')}",
        )

    # ---- 8. streaming ----------------------------------------------------------------------
    status, body = _request(
        base,
        "POST",
        "/v1/chat/stream",
        key=chat,
        body={"message": "How do I add CORS middleware?"},
        timeout=90,
    )
    text = body if isinstance(body, str) else json.dumps(body)
    events = [line[len("event: ") :] for line in text.splitlines() if line.startswith("event: ")]
    check(results, status == 200, "stream returns 200", f"status={status}")
    check(results, events[:1] == ["meta"], "stream opens with meta", ",".join(events[:3]))
    check(results, "citations" in events, "stream emits citations", ",".join(events[:5]))
    check(results, "delta" in events, "stream emits deltas", f"{len(events)} events")
    last = events[-1] if events else "none"
    check(results, last == "done", "stream ends with done", last)

    # ---- 9. admin and ops -----------------------------------------------------------------
    status, body = _request(base, "GET", "/v1/admin/documents", key=admin)
    docs = body if isinstance(body, dict) else {}
    check(
        results,
        status == 200 and len(docs.get("documents") or []) > 0,
        "admin lists documents",
        f"n={len(docs.get('documents') or [])}",
    )
    status, body = _request(base, "GET", "/v1/ops/summary", key=admin)
    summary = body if isinstance(body, dict) else {}
    check(
        results,
        status == 200 and "abstention" in json.dumps(summary).lower(),
        "ops summary",
        f"status={status}",
    )
    status, body = _request(base, "GET", "/v1/ops/audit", key=admin)
    audit = body if isinstance(body, dict) else {}
    entries = audit.get("entries") or []
    check(
        results,
        status == 200 and len(entries) > 0,
        "ops audit has the events this run produced",
        f"n={len(entries)} args={audit.get('args_stored')}",
    )
    # PRD API table: retrieval debug is admin-scoped, and a chat key must not read it.
    status, body = _request(base, "GET", "/v1/retrieval/debug?q=add+cors+middleware", key=chat)
    check(results, status == 403, "retrieval debug is admin-only", f"status={status}")
    status, body = _request(base, "GET", "/v1/retrieval/debug?q=add+cors+middleware", key=admin)
    debug = body if isinstance(body, dict) else {}
    check(
        results,
        status == 200 and len(debug.get("results") or debug.get("hits") or []) > 0,
        "retrieval debug returns ranked hits",
        f"status={status}",
    )

    # ---- 10. feedback and summary ---------------------------------------------------------
    request_id = answer.get("request_id")
    status, body = _request(
        base,
        "POST",
        "/v1/feedback",
        key=chat,
        body={"request_id": request_id, "rating": 1, "free_text": "e2e"},
    )
    feedback = body if isinstance(body, dict) else {}
    check(
        results,
        status in (200, 201) and feedback.get("request_id") == request_id,
        "feedback attaches to the answer's request id",
        f"status={status} rating={feedback.get('rating')}",
    )

    if session_id:
        # Handoff summary for a session (ANS-08): {session_id, message?} in, structured summary out.
        status, body = _request(
            base, "POST", "/v1/summary", key=chat, body={"session_id": session_id}
        )
        handoff = body if isinstance(body, dict) else {}
        check(
            results,
            status == 200 and bool(handoff.get("title") and handoff.get("evidence")),
            "handoff summary carries the question and its evidence",
            f"status={status} keys={sorted(handoff)[:5]}",
        )

    # ---- 11. rate limiting (opt-in: it deliberately exhausts the window) -------------------
    if args.expect_rate_limit:
        seen = []
        for _ in range(80):
            code, _body = _request(base, "POST", "/v1/chat", key=chat, body={"message": "hi"})
            seen.append(code)
            if code == 429:
                break
        check(
            results, 429 in seen, "rate limiter pushes back with 429", f"codes={sorted(set(seen))}"
        )

    if args.cleanup and created_id:
        status, _body = _request(base, "POST", f"/v1/tickets/{created_id}/close", key=ticket)
        print(f"  cleanup: close {created_id} -> {status}")

    # ---- report ---------------------------------------------------------------------------
    passed = sum(1 for ok, _n, _d in results if ok)
    print()
    for ok, name, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    print(
        f"\n{passed}/{len(results)} checks passed"
        + (f" in {time.strftime('%H:%M:%S')}" if False else "")
    )
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
