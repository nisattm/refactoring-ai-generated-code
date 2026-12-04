"""Business logic of module 4: catalog (LIB-CAT-01 to LIB-CAT-12).

The implementation is split by entity: ``parties`` (authors and publishers), ``books`` and ``copies``.
This module is the single entry point the other modules and the API layer use.
"""

from __future__ import annotations

from lms.catalog.books import (
    availability,
    book_author_ids,
    book_out,
    check_publication_year,
    create_book,
    delete_book,
    get_book_or_404,
    is_lendable,
    update_book,
)
from lms.catalog.copies import (
    add_copy,
    check_acquired_on,
    get_copy_by_barcode_or_404,
    get_copy_or_404,
    repair_copy,
    update_copy,
    withdraw_copy,
)
from lms.catalog.parties import (
    create_author,
    create_publisher,
    delete_author,
    delete_publisher,
    get_author_or_404,
    get_publisher_or_404,
    update_author,
    update_publisher,
)

__all__ = [
    "add_copy",
    "availability",
    "book_author_ids",
    "book_out",
    "check_acquired_on",
    "check_publication_year",
    "create_author",
    "create_book",
    "create_publisher",
    "delete_author",
    "delete_book",
    "delete_publisher",
    "get_author_or_404",
    "get_book_or_404",
    "get_copy_by_barcode_or_404",
    "get_copy_or_404",
    "get_publisher_or_404",
    "is_lendable",
    "repair_copy",
    "update_author",
    "update_book",
    "update_copy",
    "update_publisher",
    "withdraw_copy",
]
