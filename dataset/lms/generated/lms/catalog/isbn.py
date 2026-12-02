"""ISBN normalization (LIB-CAT-02)."""

from __future__ import annotations

_ISBN13_PREFIXES = ("978", "979")


def _is_ascii_digits(text: str) -> bool:
    """``True`` for a non-empty string of the digits 0-9 (``str.isdigit`` alone accepts other scripts)."""
    return text.isascii() and text.isdigit()


def _isbn13_check_digit(first12: str) -> str:
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def _is_isbn10_shape(text: str) -> bool:
    return len(text) == 10 and _is_ascii_digits(text[:9]) and (_is_ascii_digits(text[9]) or text[9] in "Xx")


def _normalize_isbn10(text: str) -> str:
    check = text[9]
    values = [int(c) for c in text[:9]] + [10 if check in "Xx" else int(check)]
    if sum(v * w for v, w in zip(values, range(10, 0, -1))) % 11 != 0:
        raise ValueError("invalid ISBN-10 check character")
    first12 = "978" + text[:9]
    return first12 + _isbn13_check_digit(first12)


def _is_isbn13_shape(text: str) -> bool:
    return len(text) == 13 and _is_ascii_digits(text) and text[:3] in _ISBN13_PREFIXES


def _normalize_isbn13(text: str) -> str:
    if _isbn13_check_digit(text[:12]) != text[12]:
        raise ValueError("invalid ISBN-13 check digit")
    return text


def normalize_isbn(raw: str) -> str:
    """Return the ISBN-13 form of ``raw``; raises ``ValueError`` if it is not a valid ISBN-10 or ISBN-13."""
    text = raw.replace("-", "").replace(" ", "")
    if _is_isbn10_shape(text):
        return _normalize_isbn10(text)
    if _is_isbn13_shape(text):
        return _normalize_isbn13(text)
    raise ValueError("isbn must be a valid ISBN-10 or ISBN-13")
