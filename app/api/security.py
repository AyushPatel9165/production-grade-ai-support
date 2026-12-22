"""API-key authentication, scopes and rate limiting (API-07/08, SEC-12, SEC-15).

Keys are stored as SHA-256 digests in `AUTH_API_KEYS` (`scopes:hash;scopes:hash`),
never in plaintext. The principal (not the model) decides which customer a ticket
belongs to, which is what makes tool authorisation meaningful.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Annotated

from fastapi import Header, HTTPException, Request, status

logger = logging.getLogger(__name__)

SCOPES = frozenset({"chat", "ticket", "admin"})


@dataclass(frozen=True)
class Principal:
    key_id: str
    scopes: frozenset[str]
    anonymous: bool = False

    def has(self, scope: str) -> bool:
        return scope in self.scopes


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_api_keys(raw: str) -> dict[str, frozenset[str]]:
    """`"chat,ticket:<hash>;admin:<hash>"` -> {hash: scopes}."""
    table: dict[str, frozenset[str]] = {}
    for entry in filter(None, (chunk.strip() for chunk in raw.split(";"))):
        scopes_part, _, digest = entry.partition(":")
        scopes = frozenset(s.strip() for s in scopes_part.split(",") if s.strip())
        if not digest or not scopes:
            logger.warning("ignoring malformed AUTH_API_KEYS entry (no secret or no scopes)")
            continue
        unknown = scopes - SCOPES
        if unknown:
            raise ValueError(f"unknown scopes in AUTH_API_KEYS: {sorted(unknown)}")
        table[digest.strip().lower()] = scopes
    return table


class Authenticator:
    def __init__(self, raw_keys: str, app_env: str) -> None:
        self.keys = parse_api_keys(raw_keys)
        self.app_env = app_env
        self.dev_open = not self.keys and app_env != "prod"
        if not self.keys and app_env == "prod":
            raise ValueError("AUTH_API_KEYS must be configured when APP_ENV=prod")
        if self.dev_open:
            logger.warning(
                "AUTH_API_KEYS is empty: running in open dev mode (chat+ticket+admin). "
                "This is refused in prod."
            )

    def authenticate(self, presented: str | None) -> Principal:
        if not presented:
            if self.dev_open:
                return Principal(key_id="dev-open", scopes=SCOPES, anonymous=True)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "UNAUTHENTICATED", "message": "missing X-API-Key header"},
            )
        digest = hash_key(presented)
        for known, scopes in self.keys.items():
            if hmac.compare_digest(digest, known):
                return Principal(key_id=known[:12], scopes=scopes)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHENTICATED", "message": "invalid API key"},
        )


class RateLimiter:
    """Sliding-window limiter, in-process. Redis is the multi-instance upgrade."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, key: str, bucket: str, limit: int, window_s: int) -> tuple[bool, int]:
        now = time.time()
        window = self._hits[(key, bucket)]
        while window and now - window[0] > window_s:
            window.popleft()
        if len(window) >= limit:
            retry_after = max(1, int(window_s - (now - window[0])) + 1)
            return False, retry_after
        window.append(now)
        return True, 0

    def reset(self) -> None:
        self._hits.clear()


def get_principal(request: Request, x_api_key: Annotated[str | None, Header()] = None) -> Principal:
    auth: Authenticator = request.app.state.auth
    return auth.authenticate(x_api_key)


def require_scope(scope: str):
    def dependency(
        request: Request, x_api_key: Annotated[str | None, Header()] = None
    ) -> Principal:
        principal = get_principal(request, x_api_key)
        if not principal.has(scope):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "FORBIDDEN", "message": f"this key lacks the {scope!r} scope"},
            )
        return principal

    return dependency
