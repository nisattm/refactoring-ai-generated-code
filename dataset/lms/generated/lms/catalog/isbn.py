"""ISBN normalization (LIB-CAT-02)."""

from __future__ import annotations


def _isbn13_check_digit(first12: str) -> str:
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def _is_ascii_digits(text: str) -> bool:
    return text.isascii() and text.isdigit()


def _isbn10_to_isbn13(text: str) -> str:
    values = [10 if c in "Xx" else int(c) for c in text]
    if sum(value * weight for value, weight in zip(values, range(10, 0, -1))) % 11 != 0:
        raise ValueError("invalid ISBN-10 check character")
    return "978" + text[:9] + _isbn13_check_digit("978" + text[:9])


def _check_isbn13(text: str) -> str:
    if _isbn13_check_digit(text[:12]) != text[12]:
        raise ValueError("invalid ISBN-13 check digit")
    return text


def normalize_isbn(raw: str) -> str:
    """Return the ISBN-13 form of ``raw``; raises ``ValueError`` if it is not a valid ISBN-10 or ISBN-13."""
    text = raw.replace("-", "").replace(" ", "")
    if len(text) == 10 and _is_ascii_digits(text[:9]) and (_is_ascii_digits(text[9]) or text[9] in "Xx"):
        return _isbn10_to_isbn13(text)
    if len(text) == 13 and _is_ascii_digits(text) and text[:3] in ("978", "979"):
        return _check_isbn13(text)
    raise ValueError("isbn must be a valid ISBN-10 or ISBN-13")
