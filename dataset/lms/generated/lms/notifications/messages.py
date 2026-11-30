"""Message texts of the notifications (LIB-NOT-01, LIB-NOT-02).

Pure functions: every text is built from values the caller has already looked up.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

from lms.core.money import format_amount


def _kind_label(kind: str) -> str:
    return kind.replace("_", " ")


def loan_message(type_: str, title: str, due_date: datetime.date) -> str:
    """Text of ``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    due = due_date.isoformat()
    return {
        "loan_created": f'You borrowed "{title}". It is due on {due}.',
        "loan_renewed": f'Your loan of "{title}" was renewed. The new due date is {due}.',
        "loan_returned": f'You returned "{title}" (due date {due}).',
        "loan_lost": f'Your loan of "{title}" (due date {due}) was reported as lost.',
    }[type_]


def reservation_message(
    type_: str, title: str, hold_until: datetime.date | None, cancel_reason: str | None
) -> str:
    """Text of ``reservation_ready``, ``reservation_in_transit``, ``reservation_expired`` and
    ``reservation_cancelled``."""
    hold = hold_until.isoformat() if hold_until is not None else None
    if type_ == "reservation_ready":
        return f'Your reservation of "{title}" is ready for pickup until {hold}.'
    if type_ == "reservation_in_transit":
        return f'A copy of "{title}" is on its way to your pickup branch.'
    if type_ == "reservation_expired":
        return f'Your reservation of "{title}" expired because it was not collected by {hold}.'
    message = f'Your reservation of "{title}" was cancelled ({cancel_reason}).'
    if hold is not None:
        message += f" The hold ran until {hold}."
    return message


def fee_created_message(kind: str, amount: Decimal) -> str:
    return f"A {_kind_label(kind)} of {format_amount(amount)} TRY was added to your account."


def payment_received_message(amount: Decimal) -> str:
    return f"Your payment of {format_amount(amount)} TRY was received."


def fee_waived_message(kind: str, amount: Decimal, waived_amount: Decimal) -> str:
    return (
        f"Your {_kind_label(kind)} of {format_amount(amount)} TRY was waived "
        f"(waived amount {format_amount(waived_amount)} TRY)."
    )


def membership_renewed_message(valid_until: datetime.date) -> str:
    return f"Your membership was renewed. It is valid until {valid_until.isoformat()}."


MEMBER_DEACTIVATED_MESSAGE = "Your membership was deactivated."


def due_reminder_message(title: str, due_date: datetime.date) -> str:
    return f'Your loan of "{title}" is due on {due_date.isoformat()}.'


def overdue_notice_message(title: str, due_date: datetime.date) -> str:
    return f'Your loan of "{title}" was due on {due_date.isoformat()} and is overdue.'
