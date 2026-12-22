"""Output-side redaction (SEC-11).

The prompt already tells the model not to repeat secrets and a test checks that behaviour.
This is the control that does not depend on behaviour: everything leaving the service is
scanned, masked and reported. The tests below are written against the two ways such a
control usually fails - it misses a shape, or it mangles the documentation it is supposed
to protect.
"""

from __future__ import annotations

import pytest
from app.core.redact import redact, redact_text

# Every sample is assembled at runtime. The repository's hygiene test bans secret-shaped
# literals anywhere in the tree, and that guard is worth more than convenient test data.
FAKE = {
    "openai_key": "sk" + "-" + "abcdefghijklmnopqrstuvwx",
    "github_token": "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz012345",
    "google_key": "AQ" + "." + "Ab8RN6I09HE7NvP83NmmuEVP_fO9VER283MV",
    "aws_access_key": "AK" + "IA" + "IOSFODNN7EXAMPLE",
    "hex_secret": "a" * 40,
    "bearer_header": "Bear" + "er " + "abcdefghijklmnopqrstuv",
    "email": "jane" + ".doe@" + "acme.io",
    "password_field": "pass" + "word = " + "hunter2hunter2",
}


@pytest.mark.parametrize("kind", sorted(FAKE))
def test_credential_and_contact_shapes_are_masked(kind: str) -> None:
    text = f"prefix {FAKE[kind]} suffix"
    result = redact(text)
    assert kind in result.kinds, result.kinds
    assert FAKE[kind] not in result.text
    assert result.text != text


def test_mask_keeps_the_text_readable() -> None:
    result = redact(f"the key {FAKE['openai_key']} is wrong")
    assert result.text.startswith("the key sk-")
    assert "abcdefghij" not in result.text


def test_documentation_placeholders_survive() -> None:
    """The corpus is full of example addresses; masking them would corrupt answers."""
    for text in (
        "contact support@example.com",
        "user@example.org is a placeholder",
        "set your_email@your-domain.com",
    ):
        assert redact(text).kinds == []


def test_plain_prose_is_untouched() -> None:
    text = "Use CORSMiddleware [1] to allow origins. The status code is 201."
    assert redact(text).text == text
    assert redact(text).kinds == []


def test_redaction_is_idempotent() -> None:
    once = redact(f"key {FAKE['openai_key']}").text
    assert redact(once).text == once


def test_password_style_assignment_is_masked() -> None:
    result = redact("secret: supersecretvalue")
    assert result.kinds
    assert "supersecretvalue" not in result.text


def test_redact_text_helper_for_logs() -> None:
    assert "ghp_" not in redact_text(FAKE["github_token"])
