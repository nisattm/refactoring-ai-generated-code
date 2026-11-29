"""Message texts of module 8: pure functions that turn event data into notification messages."""

from __future__ import annotations

import datetime
from decimal import Decimal

from lms.core.money import format_amount


def _kind_label(kind: str) -> str:
    return kind.replace("_", " ")


def _tl(amount: Decimal) -> str:
    return f"{format_amount(amount)} TRY"


# --- loans -----------------------------------------------------------------------


def loan_message(type_: str, title: str, due_date: datetime.date) -> str:
    """Message for ``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    due = due_date.isoformat()
    templates = {
        "loan_created": f'You borrowed "{title}". It is due on {due}.',
        "loan_renewed": f'Your loan of "{title}" was renewed. The new due date is {due}.',
        "loan_returned": f'You returned "{title}" (due date {due}).',
        "loan_lost": f'Your loan of "{title}" (due date {due}) was reported as lost.',
    }
    return templates[type_]


# --- reservations ----------------------------------------------------------------


def reservation_message(
    type_: str, title: str, hold_until: datetime.date | None, cancel_reason: str | None
) -> str:
    """Message for the four ``reservation_*`` types; any unknown type is treated as a cancellation."""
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


# --- fees and payments -----------------------------------------------------------


def fee_created_message(kind: str, amount: Decimal) -> str:
    return f"A {_kind_label(kind)} of {_tl(amount)} was added to your account."


def payment_received_message(amount: Decimal) -> str:
    return f"Your payment of {_tl(amount)} was received."


def fee_waived_message(kind: str, amount: Decimal, waived_amount: Decimal) -> str:
    return (
        f"Your {_kind_label(kind)} of {_tl(amount)} was waived "
        f"(waived amount {_tl(waived_amount)})."
    )


# --- membership ------------------------------------------------------------------


def membership_renewed_message(valid_until: datetime.date) -> str:
    return f"Your membership was renewed. It is valid until {valid_until.isoformat()}."


MEMBER_DEACTIVATED_MESSAGE = "Your membership was deactivated."


# --- reminders -------------------------------------------------------------------


def due_reminder_message(title: str, due_date: datetime.date) -> str:
    return f'Your loan of "{title}" is due on {due_date.isoformat()}.'


def overdue_notice_message(title: str, due_date: datetime.date) -> str:
    return f'Your loan of "{title}" was due on {due_date.isoformat()} and is overdue.'
