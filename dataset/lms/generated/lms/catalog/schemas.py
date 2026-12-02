"""Request and response schemas of module 4 (section 8)."""

from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, StrictInt, field_validator

from lms.catalog.isbn import normalize_isbn
from lms.catalog.models import Book, Copy, Publisher
from lms.core.money import Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime, parse_date

_LANGUAGE_RE = re.compile(r"^[a-z]{2}$")
_CLASSIFICATION_RE = re.compile(r"^[0-9]{3}(\.[0-9]{1,6})?$")
_BARCODE_RE = re.compile(r"^[A-Z0-9-]{6,20}$")

MIN_PUBLICATION_YEAR = 1450
MIN_PRICE = Decimal("0.01")
MAX_PRICE = Decimal("100000.00")

# --- field checks and the annotated types built from them --------------------------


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


def _reject_null(value: object) -> object:
    """Patch bodies: a field may be left out, but an explicit ``null`` is only allowed where documented."""
    if value is None:
        raise ValueError("must not be null")
    return value


DateField = Annotated[datetime.date, BeforeValidator(_date)]

Name = Annotated[str, Field(min_length=1, max_length=200)]
Subtitle = Annotated[str, Field(max_length=200)]
ShelfLocation = Annotated[str, Field(max_length=50)]
AuthorIds = Annotated[list[StrictInt], Field(min_length=1, max_length=10)]

Isbn = Annotated[str, AfterValidator(normalize_isbn)]
Language = Annotated[str, AfterValidator(_language)]
Classification = Annotated[str, AfterValidator(_classification)]
UniqueAuthorIds = Annotated[AuthorIds, AfterValidator(_unique_authors)]
PriceAmount = Annotated[Money, AfterValidator(_price)]
Barcode = Annotated[str, AfterValidator(check_barcode)]
PublicationYear = Annotated[StrictInt, Field(ge=MIN_PUBLICATION_YEAR)]


class _BookChecks(BaseModel):
    """Field checks of the book fields, for models outside this module (the exchange format).

    The request models of this module use the annotated types above instead.
    """

    @field_validator("isbn", check_fields=False)
    @classmethod
    def _check_isbn(cls, value: str) -> str:
        return normalize_isbn(value)

    @field_validator("author_ids", check_fields=False)
    @classmethod
    def _check_unique_authors(cls, value: list[int]) -> list[int]:
        return _unique_authors(value)

    @field_validator("language", check_fields=False)
    @classmethod
    def _check_language(cls, value: str) -> str:
        return _language(value)

    @field_validator("classification", check_fields=False)
    @classmethod
    def _check_classification(cls, value: str) -> str:
        return _classification(value)


# --- authors and publishers ---------------------------------------------------


class NameIn(RequestModel):
    name: Name


class NamePatchIn(RequestModel):
    name: Name | None = None

    @field_validator("name")
    @classmethod
    def _not_null(cls, value: object) -> object:
        return _reject_null(value)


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


class BookPatchIn(RequestModel):
    """Any subset of the create fields. Only ``subtitle`` may be ``null``."""

    isbn: Isbn | None = None
    title: Name | None = None
    subtitle: Subtitle | None = None
    author_ids: UniqueAuthorIds | None = None
    publisher_id: StrictInt | None = None
    publication_year: PublicationYear | None = None
    language: Language | None = None
    classification: Classification | None = None

    @field_validator(
        "isbn", "title", "author_ids", "publisher_id", "publication_year", "language", "classification"
    )
    @classmethod
    def _not_null(cls, value: object) -> object:
        return _reject_null(value)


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


def build_book_out(
    book: Book, authors: list[AuthorOut], publisher: Publisher, availability: list[AvailabilityOut]
) -> BookOut:
    """The response of ``book`` from its already loaded authors, publisher and availability."""
    return BookOut(
        id=book.id,
        isbn=book.isbn,
        title=book.title,
        subtitle=book.subtitle,
        authors=authors,
        publisher=PublisherOut(id=publisher.id, name=publisher.name),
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


class CopyPatchIn(RequestModel):
    """Any subset of the fields. Only ``shelf_location`` may be ``null``."""

    price: PriceAmount | None = None
    shelf_location: ShelfLocation | None = None
    home_branch_id: StrictInt | None = None

    @field_validator("price", "home_branch_id")
    @classmethod
    def _not_null(cls, value: object) -> object:
        return _reject_null(value)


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
