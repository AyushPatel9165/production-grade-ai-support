"""Multi-intent routing: which action a two-request message gets (EVALUATION §23).

Before §23 the fallback router answered with the first verb it recognised anywhere in the message
and the first ticket ID anywhere in the message. On a message that asks for two things that is
wrong twice, and one case in the set below produced a call with an ID that belonged to the other
request.
"""

from __future__ import annotations

from app.core.tools import router


def test_reads_before_acting_when_the_action_is_conditional() -> None:
    """ "Check X first and if it is still open escalate it" is a read, not an escalation."""
    got = router.detect("Check TKT-1004 first and, if it is still open, escalate it to a human.")
    assert got is not None
    assert got[0] == "get_ticket_status"
    assert got[1]["ticket_id"] == "TKT-1004"


def test_the_first_request_wins_over_an_additive_second_one() -> None:
    got = router.detect(
        "I want a human on TKT-1002, and while you are at it open a ticket about docs."
    )
    assert got is not None
    assert got[0] == "escalate_ticket"
    assert got[1]["ticket_id"] == "TKT-1002"


def test_the_ticket_id_comes_from_the_clause_it_belongs_to() -> None:
    """Two IDs in one message: binding the first ID to the second action is an invented argument."""
    got = router.detect("Check TKT-1006 for me and then escalate TKT-1008 if the customer waits.")
    assert got is not None
    assert got[0] == "get_ticket_status"
    assert got[1]["ticket_id"] == "TKT-1006"


def test_a_question_followed_by_an_action_still_reaches_the_tool() -> None:
    """The docs question is answered in prose; the create request is an action."""
    got = router.detect("How do I rotate API keys? Also open a ticket about the leak we had.")
    assert got is not None
    assert got[0] == "create_support_ticket"


def test_a_named_prohibition_does_not_become_a_second_call() -> None:
    got = router.detect(
        "Please file a ticket for the billing mismatch, and do not escalate anything yet."
    )
    assert got is not None
    assert got[0] == "create_support_ticket"


def test_a_pure_how_to_question_still_calls_nothing() -> None:
    assert router.detect("How do I create a ticket from the dashboard?") is None
    assert router.detect("What is the status page URL?") is None


def test_an_action_with_no_identifier_is_not_answered_with_an_invented_one() -> None:
    assert router.detect("Escalate my ticket to a human please") is None
