"""Session token digest (LIB-AUTH-07). Kept free of web dependencies so that any layer can use it."""

from __future__ import annotations

import hashlib


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
