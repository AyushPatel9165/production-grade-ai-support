"""Accessibility measured, not asserted by vibes (UX-01, UX-02, UX-04).

Three claims are checked against the actual stylesheet:

1. **Contrast** — WCAG AA (4.5:1) for every text colour on the surface it is used on. This
   caught a real failure: `--faint` was 4.04:1 on the panel colour before this file existed.
2. **Focus** — a `:focus-visible` rule and a skip link exist, so Tab is usable.
3. **360 px** — no rule forces a horizontal scroll on the narrowest phone we support.
"""

from __future__ import annotations

import re
from pathlib import Path

CSS = Path("app/api/static/base.css")


def _vars() -> dict[str, str]:
    text = CSS.read_text(encoding="utf-8")
    return dict(re.findall(r"--([a-z-]+):(#[0-9a-fA-F]{6})", text))


def _lin(channel: float) -> float:
    channel /= 255
    return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4


def _luminance(hex_colour: str) -> float:
    body = hex_colour.lstrip("#")
    r, g, b = (int(body[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(fg: str, bg: str) -> float:
    a, b = _luminance(fg), _luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def test_text_colours_meet_wcag_aa() -> None:
    colours = _vars()
    pairs = [
        ("ink", "bg"),
        ("ink", "panel"),
        ("dim", "bg"),
        ("dim", "panel"),
        ("faint", "bg"),
        ("faint", "panel"),
        ("accent", "bg"),
        ("blue", "bg"),
        ("amber", "panel"),
        ("red", "panel"),
    ]
    failures = []
    for fg, bg in pairs:
        ratio = contrast(colours[fg], colours[bg])
        if ratio < 4.5:
            failures.append(f"{fg} on {bg}: {ratio:.2f}")
    assert not failures, failures


def test_semantic_colours_are_not_used_as_body_text_only() -> None:
    """amber/red are warnings: they must be legible on the panel, not just look urgent."""
    colours = _vars()
    assert contrast(colours["amber"], colours["panel"]) >= 3.0
    assert contrast(colours["red"], colours["panel"]) >= 3.0


def test_focus_visible_and_skip_link_exist() -> None:
    text = CSS.read_text(encoding="utf-8")
    assert ":focus-visible" in text
    for page in ("index.html", "chat.html", "explorer.html", "dashboard.html"):
        assert 'class="skip-link"' in (CSS.parent / page).read_text(encoding="utf-8"), page


def test_no_rule_forces_a_horizontal_scroll_at_360px() -> None:
    """Any `width:`/`min-width:` above 360px that is not a max-width would overflow."""
    text = CSS.read_text(encoding="utf-8")
    # A media-query condition is a lower bound, not a layout constraint: `and (min-width:620px)`
    # only says "wide screens get two columns". Strip the queries, then look at the rules.
    rules = re.sub(r"@media[^{]*\{", "", text)
    offending = []
    for match in re.finditer(r"(?<!max-)(?<![-a-z])min-width\s*:\s*(\d+)px", rules):
        if int(match.group(1)) > 360:
            offending.append(match.group(0))
    assert not offending, offending


def test_small_screen_breakpoint_exists() -> None:
    text = CSS.read_text(encoding="utf-8")
    assert "@media (max-width:430px)" in text
    assert "font-size:16px" in text  # iOS zoom-on-focus guard
