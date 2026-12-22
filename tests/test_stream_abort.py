"""Abortable streams (CHAT-11).

A Stop button or a closed tab raises `GeneratorExit` inside the generator. Two things must be
true when that happens: the abort is *recorded* (otherwise a truncated answer looks like a
short one), and nothing state-changing has run - a customer must never end up with a ticket
because a browser gave up halfway through the text.
"""

from __future__ import annotations

import logging

from app.core.observability import METRICS


def test_aborted_stream_is_recorded(chat, caplog) -> None:
    caplog.set_level(logging.INFO)
    METRICS.reset()
    stream = chat.handle_stream("alice", None, "how do I rotate an api key")
    next(stream)  # consume the first event, then walk away
    stream.close()

    assert "stream_aborts_total" in METRICS.render()
    assert "stream_aborted" in caplog.text


def test_completed_stream_is_not_an_abort(chat) -> None:
    METRICS.reset()
    events = list(chat.handle_stream("alice", None, "how do I rotate an api key"))
    assert events[-1]["event"] == "done"
    assert "stream_aborts_total" not in METRICS.render()


def test_abort_leaves_no_tool_action_behind(chat) -> None:
    """Streaming proposes actions, it never executes them - so an abort is always safe.

    The store fixture is session-scoped, so the counts are compared before and after rather
    than asserted empty - a ticket created by an earlier test must not fail this one.
    """
    # ids, not counts: rows created within the same second tie on created_at, so an index
    # slice is not a reliable "new rows" test.
    ids_before = {row["audit_id"] for row in chat.store.list_tool_audit(limit=500)}
    tickets_before = len(chat.store.list_tickets("alice"))

    stream = chat.handle_stream("alice", None, "please create a ticket about 429 errors")
    for _ in range(2):
        next(stream, None)
    stream.close()

    new_rows = [
        row for row in chat.store.list_tool_audit(limit=500) if row["audit_id"] not in ids_before
    ]
    executed = [row for row in new_rows if str(row["phase"]).startswith("executed")]
    assert executed == [], executed
    assert len(chat.store.list_tickets("alice")) == tickets_before
