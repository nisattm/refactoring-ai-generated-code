"""Catalog endpoints (section 8.3): authors, publishers, books and copies.

The endpoints live in ``authors_publishers``, ``books`` and ``copies``. This module combines their
routers in the registration order that route matching depends on.
"""

from __future__ import annotations

from fastapi import APIRouter

from lms.api import authors_publishers, books, copies

router = APIRouter()
router.include_router(authors_publishers.router)
router.include_router(books.router)
router.include_router(copies.router)
