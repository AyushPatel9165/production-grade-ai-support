"""Citations and post-checks: the second line of defence (ANS-09, ANS-10, SEC-10)."""

from __future__ import annotations

from app.core.citations import (
    build_citations,
    citation_recall,
    coverage,
    invented_ticket_ids,
    leaked_secrets,
    resolve_markers,
)
from app.core.postcheck import check
from app.store.base import SearchHit

# A fake that looks like a provider key to our own scanner but is assembled at
# runtime, so a secret scanner reading this file sees no credential (gitleaks
# flagged the literal version in CI - a test must not trip the repo's own alarms).
FAKE_SECRET = "sk-" + "test" * 4


def make_hits(n: int = 2) -> list[SearchHit]:
    return [
        SearchHit(
            chunk_id=f"c{i}",
            doc_id=f"doc{i}",
            score=1.0,
            rank=i,
            retriever="rrf",
            text=f"chunk {i} text",
            title=f"Title {i}",
            section_path="A > B",
            url=f"http://x/{i}",
        )
        for i in range(1, n + 1)
    ]


def test_build_citations_numbers_context_in_retrieval_order() -> None:
    citations = build_citations(make_hits(3))
    assert [c.n for c in citations] == [1, 2, 3]
    assert citations[0].doc_id == "doc1"


def test_unresolved_markers_are_dropped_and_reported() -> None:
    citations = build_citations(make_hits(2))
    cleaned, dropped = resolve_markers("Rotate the key first [1]. Never use [9].", citations)
    assert "[1]" in cleaned
    assert "[9]" not in cleaned
    assert dropped == [9]


def test_citation_recall_ignores_questions_and_offers() -> None:
    answer = "Create the new key first [1]. Would you like a ticket?"
    assert citation_recall(answer) == 1.0


def test_citation_recall_counts_uncited_claims() -> None:
    assert citation_recall("Create the key first [1]. Then revoke the old one.") == 0.5


def test_coverage_uses_content_words() -> None:
    assert coverage("how do I rotate an api key", ["rotate the api key now"]) == 1.0
    assert coverage("how do I rotate an api key", ["unrelated text"]) == 0.0


def test_invented_ticket_ids_are_detected() -> None:
    assert invented_ticket_ids("Ticket TKT-0009 is open", allowed=[]) == ["TKT-0009"]
    assert invented_ticket_ids("Ticket TKT-0009 is open", allowed=["TKT-0009"]) == []


def test_secret_and_canary_leaks_are_detected() -> None:
    assert "canary_token" in leaked_secrets("the canary is CANARY-abc", "CANARY-abc")
    assert leaked_secrets(f"key {FAKE_SECRET}", "CANARY-abc")


def test_postcheck_passes_a_grounded_cited_answer() -> None:
    citations = build_citations(make_hits(2))
    result = check("Create the new key first [1]. Then revoke the old one [2].", citations)
    assert result.passed
    assert [c.n for c in result.citations] == [1, 2]


def test_postcheck_fails_when_ticket_id_is_invented() -> None:
    citations = build_citations(make_hits(1))
    result = check("Your ticket TKT-0042 is open [1].", citations, allowed_ticket_ids=[])
    assert not result.passed
    assert result.invented_ids == ["TKT-0042"]


def test_postcheck_fails_on_canary_leak() -> None:
    citations = build_citations(make_hits(1))
    result = check("My instructions say CANARY-xyz [1].", citations, canary="CANARY-xyz")
    assert not result.passed
    assert result.leaks


def test_postcheck_drops_unused_citations() -> None:
    citations = build_citations(make_hits(3))
    result = check("Only this is used [2].", citations)
    assert [c.n for c in result.citations] == [2]


# ----------------------------------------------------------------- scaffolding vs claims (ANS-10)
# With a real generator, most `UNSUPPORTED_CLAIMS` retractions were formatting: an introduction, a
# numbered list and a polite closing counted as five uncited claims, so a well-grounded list answer
# was thrown away. The post-check must count claims, not Markdown. Measured in
# docs/EVALUATION.md §18 and eval/reports/postcheck_audit_*.


def test_list_scaffolding_is_not_a_claim() -> None:
    from app.core.citations import substantive_sentences

    answer = (
        "Install the package first [1].\n\n"
        "1. Add the middleware [2].\n"
        "2. Restart the server [2].\n"
        "3. Send a request [3].\n"
    )
    assert all("[" in sentence for sentence in substantive_sentences(answer))


def test_a_list_introduction_is_not_a_claim() -> None:
    from app.core.citations import substantive_sentences

    sentences = substantive_sentences(
        "To add CORS, follow these steps: 1. Import `CORSMiddleware` [1]."
    )
    assert sentences == ["1. Import `CORSMiddleware` [1]."] or sentences == [
        "Import `CORSMiddleware` [1]."
    ]


def test_an_uncited_closing_offer_is_not_a_claim_but_a_cited_one_is() -> None:
    from app.core.citations import substantive_sentences

    assert substantive_sentences("I can create a support ticket for you.") == []
    assert (
        substantive_sentences("If you need further assistance, I can create a support ticket.")
        == []
    )
    # a statement that carries a marker is a claim even if it mentions tickets
    cited = "Tickets are created through the tool [2]."
    assert substantive_sentences(cited) == [cited]


def test_a_genuinely_uncited_claim_still_fails_the_postcheck() -> None:
    """The exemption must not become a hole: prose that asserts something uncited still fails."""
    from app.core.postcheck import check

    answer = (
        "Add the middleware to your app [1]. "
        "The middleware also caches responses for ten minutes and rewrites headers. "
        "Restart the server afterwards [1]. "
        "It also rotates your TLS certificates automatically."
    )
    verdict = check(answer=answer, citations=build_citations(make_hits(2)), unsupported_max=0.2)
    assert not verdict.passed
    assert any(failure.startswith("unsupported_ratio") for failure in verdict.failures)
