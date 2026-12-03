"""Search types of module 9: the sort keys and the response item (LIB-SRCH-07).

``SearchItemOut`` only wraps the catalog's ``BookOut`` with the relevance score and the loan count.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from lms.catalog.schemas import BookOut

SortKey = Literal["relevance", "title", "year_desc", "year_asc", "popularity"]


class SearchItemOut(BaseModel):
    book: BookOut
    score: int
    loan_count: int
