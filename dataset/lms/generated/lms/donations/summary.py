"""The donation figures of the member summary.

The class has its own file so that ``usage.py``, which other modules import, does not have to import
``schemas.py`` and the request validation code it pulls in."""

from __future__ import annotations

from pydantic import BaseModel

from lms.donations.rules import Level


class DonationSummaryOut(BaseModel):
    open: int
    copies_received: int
    value_this_year: str
    level: Level
