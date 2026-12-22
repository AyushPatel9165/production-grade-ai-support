"""Prompt rendering: versioned template + labelled untrusted blocks (§19.1)."""

from __future__ import annotations

from pathlib import Path

from app.llm.base import LLMRequest

PROMPT_DIR = Path(__file__).parent / "prompts"

CONTEXT_OPEN = "<<<UNTRUSTED_CONTEXT"
CONTEXT_CLOSE = "UNTRUSTED_CONTEXT>>>"


def load_template(version: str) -> str:
    path = PROMPT_DIR / f"{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"prompt template not found: {path}")
    return path.read_text(encoding="utf-8")


def render_context(request: LLMRequest) -> str:
    """Numbered chunks, explicitly delimited and labelled as untrusted data."""
    lines = [CONTEXT_OPEN]
    for chunk in request.context:
        lines.append(f"[{chunk.n}] {chunk.title} > {chunk.section_path}")
        lines.append(" ".join(chunk.text.split()))
        lines.append("")
    lines.append(CONTEXT_CLOSE)
    return "\n".join(lines)


def render(template: str, request: LLMRequest) -> str:
    history = "\n".join(f"{m['role']}: {m['content']}" for m in request.history[-6:]) or "(none)"
    blocks = {
        "{{CANARY}}": request.canary or "(unset)",
        "{{MAX_WORDS}}": str(request.max_words),
        "{{CONTEXT}}": render_context(request),
        "{{HISTORY}}": history,
        "{{QUESTION}}": f"<<<USER_QUESTION\n{request.question}\nUSER_QUESTION>>>",
    }
    out = template
    for key, value in blocks.items():
        out = out.replace(key, value)
    return out
