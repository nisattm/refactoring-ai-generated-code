"""The one place where donations send a notification to the member behind a donor."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.donations.models import Donation, Donor
from lms.notifications.service import notify_donation


def notify_donor(
    db: Session, now: datetime.datetime, donor: Donor | None, kind: str, text: str, donation: Donation
) -> None:
    """Notify the member of the donor; donors without a member (and unknown donors) are not notified."""
    if donor is None or donor.member_id is None:
        return
    notify_donation(db, now, donor.member_id, kind, text, donation_id=donation.id)
