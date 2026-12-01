"""Message texts of the notifications (pure functions, no database access)."""

from __future__ import annotations

import datetime
from decimal import Decimal

from lms.core.money import format_amount

_LOAN_TEMPLATES = {
    "loan_created": 'You borrowed "{title}". It is due on {due}.',
    "loan_renewed": 'Your loan of "{title}" was renewed. The new due date is {due}.',
    "loan_returned": 'You returned "{title}" (due date {due}).',
    "loan_lost": 'Your loan of "{title}" (due date {due}) was reported as lost.',
}


def loan_message(type_: str, title: str, due_date: datetime.date) -> str:
    """Text for ``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    return _LOAN_TEMPLATES[type_].format(title=title, due=due_date.isoformat())


def reservation_message(
    type_: str, title: str, hold_until: datetime.date | None, cancel_reason: str | None
) -> str:
    """Text for the reservation types; any type other than the first three is a cancellation."""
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


def _fee_label(kind: str) -> str:
    return kind.replace("_", " ")


def fee_created_message(kind: str, amount: Decimal) -> str:
    return f"A {_fee_label(kind)} of {format_amount(amount)} TRY was added to your account."


def fee_waived_message(kind: str, amount: Decimal, waived_amount: Decimal) -> str:
    return (
        f"Your {_fee_label(kind)} of {format_amount(amount)} TRY was waived "
        f"(waived amount {format_amount(waived_amount)} TRY)."
    )


def payment_received_message(amount: Decimal) -> str:
    return f"Your payment of {format_amount(amount)} TRY was received."


def membership_renewed_message(valid_until: datetime.date) -> str:
    return f"Your membership was renewed. It is valid until {valid_until.isoformat()}."


MEMBER_DEACTIVATED_MESSAGE = "Your membership was deactivated."


def due_reminder_message(title: str, due_date: datetime.date) -> str:
    return f'Your loan of "{title}" is due on {due_date.isoformat()}.'


def overdue_notice_message(title: str, due_date: datetime.date) -> str:
    return f'Your loan of "{title}" was due on {due_date.isoformat()} and is overdue.'
