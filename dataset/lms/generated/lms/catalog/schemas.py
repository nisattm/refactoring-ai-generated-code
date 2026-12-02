"""Request and response schemas of module 4 (section 8)."""

from __future__ import annotations

import datetime
import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, ClassVar

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StrictInt,
    ValidationInfo,
    field_validator,
)

from lms.catalog.isbn import normalize_isbn
from lms.catalog.models import Book, Copy
from lms.core.money import Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime, parse_date

_LANGUAGE_RE = re.compile(r"^[a-z]{2}$")
_CLASSIFICATION_RE = re.compile(r"^[0-9]{3}(\.[0-9]{1,6})?$")
_BARCODE_RE = re.compile(r"^[A-Z0-9-]{6,20}$")

MIN_PUBLICATION_YEAR = 1450
MIN_PRICE = Decimal("0.01")
MAX_PRICE = Decimal("100000.00")


# --- field checks and the types built from them ---------------------------------------


def _date(value: object) -> object:
    if isinstance(value, str):
        return parse_date(value.strip())
    raise ValueError("expected a date in the form YYYY-MM-DD")


def _unique_authors(value: list[int]) -> list[int]:
    if len(set(value)) != len(value):
        raise ValueError("author_ids must not contain duplicates")
    return value


def _language(value: str) -> str:
    if not _LANGUAGE_RE.match(value):
        raise ValueError("language must be two lower-case letters")
    return value


def _classification(value: str) -> str:
    if not _CLASSIFICATION_RE.match(value):
        raise ValueError("classification must be three digits, optionally a dot and 1-6 digits")
    return value


def _price(value: Decimal) -> Decimal:
    if not MIN_PRICE <= value <= MAX_PRICE:
        raise ValueError("price must be between 0.01 and 100000.00")
    return value


def check_barcode(value: str) -> str:
    value = value.upper()
    if not _BARCODE_RE.match(value):
        raise ValueError("barcode must be 6-20 characters from A-Z, 0-9 and -")
    return value


Name = Annotated[str, Field(min_length=1, max_length=200)]
Subtitle = Annotated[str, Field(max_length=200)]
ShelfLocation = Annotated[str, Field(max_length=50)]
AuthorIds = Annotated[list[StrictInt], Field(min_length=1, max_length=10)]
PublicationYear = Annotated[StrictInt, Field(ge=MIN_PUBLICATION_YEAR)]

DateField = Annotated[datetime.date, BeforeValidator(_date)]
Isbn = Annotated[str, AfterValidator(normalize_isbn)]
Language = Annotated[str, AfterValidator(_language)]
Classification = Annotated[str, AfterValidator(_classification)]
UniqueAuthorIds = Annotated[AuthorIds, AfterValidator(_unique_authors)]
PriceAmount = Annotated[Money, AfterValidator(_price)]
Barcode = Annotated[str, AfterValidator(check_barcode)]


class _BookChecks:
    """Mixin for models that declare the book fields with plain types (used by the dataset import).

    The catalog's own request models use the annotated types above instead.
    """

    @field_validator("isbn", check_fields=False)
    @classmethod
    def _validate_isbn(cls, value: str) -> str:
        return normalize_isbn(value)

    @field_validator("author_ids", check_fields=False)
    @classmethod
    def _validate_author_ids(cls, value: list[int]) -> list[int]:
        return _unique_authors(value)

    @field_validator("language", check_fields=False)
    @classmethod
    def _validate_language(cls, value: str) -> str:
        return _language(value)

    @field_validator("classification", check_fields=False)
    @classmethod
    def _validate_classification(cls, value: str) -> str:
        return _classification(value)


class _PatchModel(RequestModel):
    """Base of the patch bodies: a field may be omitted, but ``null`` is only allowed for ``nullable_fields``."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset()

    @field_validator("*", mode="before")
    @classmethod
    def _reject_null(cls, value: object, info: ValidationInfo) -> object:
        if value is None and info.field_name not in cls.nullable_fields:
            raise ValueError(f"{info.field_name} must not be null")
        return value


# --- authors and publishers ---------------------------------------------------


class NameIn(RequestModel):
    name: Name


class NamePatchIn(_PatchModel):
    name: Name | None = None


class AuthorOut(BaseModel):
    id: int
    name: str


class PublisherOut(BaseModel):
    id: int
    name: str


# --- books ------------------------------------------------------------------------


class BookCreateIn(RequestModel):
    isbn: Isbn
    title: Name
    subtitle: Subtitle | None = None
    author_ids: UniqueAuthorIds
    publisher_id: StrictInt
    publication_year: PublicationYear
    language: Language
    classification: Classification


class BookPatchIn(_PatchModel):
    """Any subset of the create fields. Only ``subtitle`` may be ``null``."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset({"subtitle"})

    isbn: Isbn | None = None
    title: Name | None = None
    subtitle: Subtitle | None = None
    author_ids: UniqueAuthorIds | None = None
    publisher_id: StrictInt | None = None
    publication_year: PublicationYear | None = None
    language: Language | None = None
    classification: Classification | None = None


class AvailabilityOut(BaseModel):
    branch_id: int
    available: int
    total: int


class BookOut(BaseModel):
    id: int
    isbn: str
    title: str
    subtitle: str | None
    authors: list[AuthorOut]
    publisher: PublisherOut
    publication_year: int
    language: str
    classification: str
    created_at: str
    availability: list[AvailabilityOut]


def book_out(
    book: Book, authors: Sequence[AuthorOut], publisher: PublisherOut, availability: list[AvailabilityOut]
) -> BookOut:
    return BookOut(
        id=book.id,
        isbn=book.isbn,
        title=book.title,
        subtitle=book.subtitle,
        authors=list(authors),
        publisher=publisher,
        publication_year=book.publication_year,
        language=book.language,
        classification=book.classification,
        created_at=format_datetime(book.created_at),
        availability=availability,
    )


# --- copies -----------------------------------------------------------------------


class CopyCreateIn(RequestModel):
    barcode: Barcode
    home_branch_id: StrictInt
    price: PriceAmount
    acquired_on: DateField | None = None
    shelf_location: ShelfLocation | None = None


class CopyPatchIn(_PatchModel):
    """Any subset of the fields. Only ``shelf_location`` may be ``null``."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset({"shelf_location"})

    price: PriceAmount | None = None
    shelf_location: ShelfLocation | None = None
    home_branch_id: StrictInt | None = None


class WithdrawIn(RequestModel):
    reason: Annotated[str, Field(min_length=5, max_length=500)]


class CopyOut(BaseModel):
    id: int
    book_id: int
    barcode: str
    home_branch_id: int
    current_branch_id: int | None
    price: str
    status: str
    acquired_on: str
    shelf_location: str | None
    withdrawn_reason: str | None


def copy_out(copy: Copy) -> CopyOut:
    return CopyOut(
        id=copy.id,
        book_id=copy.book_id,
        barcode=copy.barcode,
        home_branch_id=copy.home_branch_id,
        current_branch_id=copy.current_branch_id,
        price=format_amount(copy.price),
        status=copy.status,
        acquired_on=copy.acquired_on.isoformat(),
        shelf_location=copy.shelf_location,
        withdrawn_reason=copy.withdrawn_reason,
    )
