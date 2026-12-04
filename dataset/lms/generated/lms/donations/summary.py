"""Donation figures of the member summary: the open donations, the copies received, the value of the current
year and the recognition level of the member as a donor.

The class sits in its own file so that ``usage.py``, which other modules import, and the members schemas can use
it without importing ``schemas.py`` and the modules that file depends on."""

from __future__ import annotations

from pydantic import BaseModel

from lms.donations.rules import Level


class DonationSummaryOut(BaseModel):
    open: int
    copies_received: int
    value_this_year: str
    level: Level
