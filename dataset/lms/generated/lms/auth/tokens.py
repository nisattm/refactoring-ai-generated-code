"""Session token helpers (LIB-AUTH-07): only the SHA-256 digest of a token is stored."""

from __future__ import annotations

import hashlib


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
