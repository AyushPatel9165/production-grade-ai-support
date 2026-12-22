"""In-process session memory (CHAT-02).

Deliberately small: sessions are keyed by an opaque id, scoped to a principal,
truncated to the last few turns, and lost on restart. Durable conversation
storage with retention rules is Phase 3 work (PRD §9.3) - documented as a
limitation rather than pretended.
"""

from __future__ import annotations

from collections import defaultdict, deque


class SessionStore:
    def __init__(self, max_turns: int = 10) -> None:
        self.max_turns = max_turns
        self._turns: dict[str, deque[dict[str, str]]] = defaultdict(lambda: deque(maxlen=max_turns))
        self._owners: dict[str, str] = {}

    def check_owner(self, session_id: str, principal: str) -> bool:
        owner = self._owners.get(session_id)
        return owner is None or owner == principal

    def history(self, session_id: str) -> list[dict[str, str]]:
        return list(self._turns.get(session_id, []))

    def append(self, session_id: str, principal: str, role: str, content: str) -> None:
        self._owners.setdefault(session_id, principal)
        self._turns[session_id].append({"role": role, "content": content})

    def reset(self) -> None:
        self._turns.clear()
        self._owners.clear()
