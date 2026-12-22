"""The architecture diagram is text, and text can be checked (OD-06).

A committed PNG is a claim nobody re-reads. A Mermaid block is a claim that CI can hold to
the code: every module it names must exist, and every requirement id it cites must be in the
PRD. That is the whole reason to keep the diagram as source.
"""

from __future__ import annotations

import re
from pathlib import Path

ARCHITECTURE = Path("docs/ARCHITECTURE.md")
PRD = Path("docs/PRD.md")


def _mermaid_blocks() -> list[str]:
    text = ARCHITECTURE.read_text(encoding="utf-8")
    return re.findall(r"```mermaid\n(.*?)```", text, flags=re.S)


def test_architecture_has_a_mermaid_diagram() -> None:
    blocks = _mermaid_blocks()
    assert blocks, "no ```mermaid block in docs/ARCHITECTURE.md"
    assert "flowchart" in blocks[0] or "graph" in blocks[0]


def test_diagram_names_the_real_components() -> None:
    block = _mermaid_blocks()[0]
    for expected in (
        "app/services/chat.py",
        "app/core/summary.py",
        "security.py",
        "Store",
        "check_eval_floors.py",
        "eval-nightly.yml",
    ):
        assert expected in block, expected


def test_every_requirement_id_in_the_diagram_exists_in_the_prd() -> None:
    block = _mermaid_blocks()[0]
    cited = set(re.findall(r"\b[A-Z]{2,5}-\d{2}\b", block))
    prd = PRD.read_text(encoding="utf-8")
    unknown = sorted(rid for rid in cited if rid not in prd)
    assert not unknown, unknown


def test_mermaid_edges_are_balanced() -> None:
    """Structural sanity: every edge target must be a declared node in the same block."""
    block = _mermaid_blocks()[0]
    declared = set(re.findall(r"^\s*([A-Z_]+)\[", block, flags=re.M))
    declared |= set(re.findall(r"^\s*([A-Z_]+)\(", block, flags=re.M))
    used: set[str] = set()
    for line in block.splitlines():
        if "-->" in line and not line.strip().startswith(("flowchart", "graph")):
            parts = re.split(r"-->|\|", line)
            for part in parts:
                token = part.strip().split(" ")[0].strip(";")
                if re.fullmatch(r"[A-Z_]+", token):
                    used.add(token)
    assert used <= declared | {"UI", "API_CALLER"}
    assert not (used - declared), used - declared
