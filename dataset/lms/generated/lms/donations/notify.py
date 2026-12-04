"""Notifications to the donor about the donation."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.donations.models import Donation, Donor
from lms.notifications.service import notify_donation


def notify_donor(
    db: Session, now: datetime.datetime, donor: Donor | None, kind: str, text: str, donation: Donation
) -> None:
    """Notify the donor about the donation; only a donor that is a member can be notified."""
    if donor is None or donor.member_id is None:
        return
    notify_donation(db, now, donor.member_id, kind, text, donation_id=donation.id)
