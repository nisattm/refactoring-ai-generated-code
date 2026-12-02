"""Session token storage: only the SHA-256 digest of a token is kept (LIB-AUTH-07)."""

from __future__ import annotations

import hashlib


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
