"""ISBN normalization (LIB-CAT-02)."""

from __future__ import annotations


def _is_ascii_digits(text: str) -> bool:
    return text.isascii() and text.isdigit()


def _isbn13_check_digit(first12: str) -> str:
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def _looks_like_isbn10(text: str) -> bool:
    return len(text) == 10 and _is_ascii_digits(text[:9]) and (_is_ascii_digits(text[9]) or text[9] in "Xx")


def _looks_like_isbn13(text: str) -> bool:
    return len(text) == 13 and _is_ascii_digits(text) and text[:3] in ("978", "979")


def _isbn10_to_13(text: str) -> str:
    """Check the ISBN-10 check character and return the ISBN-13 form."""
    values = [int(c) for c in text[:9]] + [10 if text[9] in "Xx" else int(text[9])]
    if sum(v * w for v, w in zip(values, range(10, 0, -1))) % 11 != 0:
        raise ValueError("invalid ISBN-10 check character")
    return "978" + text[:9] + _isbn13_check_digit("978" + text[:9])


def _validate_isbn13(text: str) -> str:
    """Check the ISBN-13 check digit and return ``text``."""
    if _isbn13_check_digit(text[:12]) != text[12]:
        raise ValueError("invalid ISBN-13 check digit")
    return text


def normalize_isbn(raw: str) -> str:
    """Return the ISBN-13 form of ``raw``; raises ``ValueError`` if it is not a valid ISBN-10 or ISBN-13."""
    text = raw.replace("-", "").replace(" ", "")
    if _looks_like_isbn10(text):
        return _isbn10_to_13(text)
    if _looks_like_isbn13(text):
        return _validate_isbn13(text)
    raise ValueError("isbn must be a valid ISBN-10 or ISBN-13")
