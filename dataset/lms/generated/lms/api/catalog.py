"""Catalog endpoints (section 8.3): authors, publishers, books and copies.

The resources live in their own router modules. They are included in this order, which is
the registration order of the routes (``/books/{book_id}/copies`` is declared in ``copies``).
"""

from __future__ import annotations

from fastapi import APIRouter

from lms.api import authors_publishers, books, copies

# No tags here: every sub-router already carries the "catalog" tag.
router = APIRouter()
router.include_router(authors_publishers.router)
router.include_router(books.router)
router.include_router(copies.router)
