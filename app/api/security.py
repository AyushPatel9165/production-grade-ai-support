"""API-key authentication, scopes and rate limiting (API-07/08, SEC-12, SEC-15).

Keys are stored as **memory-hard hashes** in `AUTH_API_KEYS` (`scopes:hash;scopes:hash`),
never in plaintext. `hash_key()` uses `scrypt` from the standard library: a plain SHA-256
digest of a 32-character API key is fast to brute-force if the table ever leaks, and "the
table never leaks" is not a control. scrypt was chosen over argon2id only to avoid adding a
C extension to a project that must install everywhere; both are memory-hard.

Legacy SHA-256 digests are still accepted so a running deployment can rotate its table
without downtime - `needs_rehash()` tells an operator which entries to replace.

The principal (not the model) decides which customer a ticket belongs to, which is what
makes tool authorisation meaningful.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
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


#: scrypt parameters (RFC 7914). n=2**14 is ~16 MB and ~30 ms on a laptop, which is the
#: point: cheap for one login, expensive for a million guesses.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_key(raw: str, *, salt: bytes | None = None) -> str:
    """Memory-hard digest, `scrypt$n$r$p$salt$hash`, of a presented API key.

    A random salt per key means two keys with the same secret (nobody should have two, but)
    still produce different digests, so the table cannot be compared against a rainbow list.
    """
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        raw.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def legacy_hash_key(raw: str) -> str:
    """The pre-SEC-12 digest, kept so an existing table keeps working during rotation."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_key(raw: str, stored: str) -> bool:
    """Constant-time check of a presented key against either digest format."""
    if stored.startswith("scrypt$"):
        try:
            _, n, r, p, salt_hex, expected_hex = stored.split("$")
            digest = hashlib.scrypt(
                raw.encode("utf-8"),
                salt=bytes.fromhex(salt_hex),
                n=int(n),
                r=int(r),
                p=int(p),
                dklen=len(expected_hex) // 2,
            )
        except (ValueError, KeyError):
            return False
        return hmac.compare_digest(digest.hex(), expected_hex)
    return hmac.compare_digest(legacy_hash_key(raw), stored)


def needs_rehash(stored: str) -> bool:
    """True for a legacy SHA-256 entry that should be replaced with a scrypt digest."""
    return not stored.startswith("scrypt$")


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
        for known, scopes in self.keys.items():
            if verify_key(presented, known):
                if needs_rehash(known):
                    logger.warning(
                        "legacy sha256 API key in use - re-hash it with hash_key() to upgrade"
                    )
                return Principal(key_id=known[-8:], scopes=scopes)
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
