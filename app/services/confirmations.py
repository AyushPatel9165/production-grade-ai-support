"""Single-use confirmation tokens for state-changing tools (ACT-05, ACT-11).

A token binds (principal, session, tool, validated args) and expires. Nothing is
executed until the client returns the token on a follow-up turn, which is what
makes "explicit confirmation" a backend property rather than a prompt request.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field


@dataclass
class PendingAction:
    token: str
    principal: str
    session_id: str
    tool: str
    args: object
    args_preview: dict[str, object]
    created_at: float = field(default_factory=time.time)

    def expired(self, ttl_s: int) -> bool:
        return (time.time() - self.created_at) > ttl_s


class ConfirmationStore:
    def __init__(self, ttl_s: int = 300) -> None:
        self.ttl_s = ttl_s
        self._pending: dict[str, PendingAction] = {}

    def issue(
        self, principal: str, session_id: str, tool: str, args: object, preview: dict[str, object]
    ) -> PendingAction:
        token = f"cfm_{secrets.token_urlsafe(18)}"
        action = PendingAction(
            token=token,
            principal=principal,
            session_id=session_id,
            tool=tool,
            args=args,
            args_preview=preview,
        )
        self._pending[token] = action
        return action

    def consume(
        self, token: str, principal: str, session_id: str
    ) -> tuple[PendingAction | None, str]:
        """Returns (action, error_code). Single use, bound to the requester."""
        action = self._pending.pop(token, None)
        if action is None:
            return None, "CONFIRMATION_EXPIRED"
        if action.principal != principal or action.session_id != session_id:
            return None, "FORBIDDEN"
        if action.expired(self.ttl_s):
            return None, "CONFIRMATION_EXPIRED"
        return action, "OK"

    def pending_count(self) -> int:
        return len(self._pending)

    def reset(self) -> None:
        self._pending.clear()
