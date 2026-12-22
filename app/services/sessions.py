"""In-process session memory (CHAT-02).

Deliberately small: sessions are keyed by an opaque id, scoped to a principal,
truncated to the last few turns, and lost on restart. Durable conversation
storage with retention rules is Phase 3 work (PRD §9.3) - documented as a
limitation rather than pretended.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any


class SessionStore:
    def __init__(self, max_turns: int = 10) -> None:
        self.max_turns = max_turns
        self._turns: dict[str, deque[dict[str, str]]] = defaultdict(lambda: deque(maxlen=max_turns))
        self._owners: dict[str, str] = {}
        # The handoff summary (ANS-08) has to carry the evidence the answer already used, and
        # the message history deliberately stores text only - so the citation set and the gate
        # verdict are kept alongside it. A small deque, because only the last few turns matter
        # to a human agent and memory is per-process anyway.
        self._answers: dict[str, deque[dict[str, Any]]] = defaultdict(lambda: deque(maxlen=5))

    def check_owner(self, session_id: str, principal: str) -> bool:
        owner = self._owners.get(session_id)
        return owner is None or owner == principal

    def history(self, session_id: str) -> list[dict[str, str]]:
        return list(self._turns.get(session_id, []))

    def append(self, session_id: str, principal: str, role: str, content: str) -> None:
        self._owners.setdefault(session_id, principal)
        self._turns[session_id].append({"role": role, "content": content})

    def remember_answer(
        self,
        session_id: str,
        *,
        question: str,
        citations: list[dict[str, Any]],
        confidence: str,
        abstain_reason: str | None,
    ) -> None:
        self._answers[session_id].append(
            {
                "question": question,
                "citations": citations,
                "confidence": confidence,
                "abstain_reason": abstain_reason,
            }
        )

    def answers(self, session_id: str) -> list[dict[str, Any]]:
        return list(self._answers.get(session_id, []))

    def reset(self) -> None:
        self._turns.clear()
        self._owners.clear()
        self._answers.clear()
