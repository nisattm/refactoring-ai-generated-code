"""The donation figures that are part of the member summary.

The class sits in its own file so that ``usage.py`` can return it without importing ``schemas.py``, which pulls in
the schemas of the catalog and members modules and would create import cycles.
"""

from __future__ import annotations

from pydantic import BaseModel

from lms.donations.rules import Level


class DonationSummaryOut(BaseModel):
    open: int
    copies_received: int
    value_this_year: str
    level: Level
