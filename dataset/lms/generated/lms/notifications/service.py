"""Public interface of module 8: notifications (LIB-NOT-01 to LIB-NOT-07).

Other modules call the ``notify_*`` functions in the transaction of the event they report. The implementation
lives in ``records`` (storage), ``system_notices`` (messages composed here), ``caller_notices`` (messages composed
by the caller), ``reminders`` and ``inbox`` (reading and listing).
"""

from __future__ import annotations

from lms.notifications.caller_notices import (
    digital_due_soon_sent,
    equipment_overdue_notice_sent,
    event_reminder_sent,
    notify_access,
    notify_announcement,
    notify_course,
    notify_digital,
    notify_donation,
    notify_equipment,
    notify_event,
    notify_ill,
    notify_message_reply,
    notify_printing,
    notify_program,
    notify_room,
    notify_suggestion,
    reserve_overdue_notice_sent,
    room_reminder_sent,
)
from lms.notifications.inbox import (
    get_notification_or_404,
    mark_all_read,
    mark_read,
    notification_list_stmt,
    unread_count,
)
from lms.notifications.reminders import run_reminders
from lms.notifications.system_notices import (
    notify_fee_created,
    notify_fee_waived,
    notify_loan,
    notify_member_deactivated,
    notify_membership_renewed,
    notify_payment_received,
    notify_reservation,
)

__all__ = [
    "digital_due_soon_sent",
    "equipment_overdue_notice_sent",
    "event_reminder_sent",
    "get_notification_or_404",
    "mark_all_read",
    "mark_read",
    "notification_list_stmt",
    "notify_access",
    "notify_announcement",
    "notify_course",
    "notify_digital",
    "notify_donation",
    "notify_equipment",
    "notify_event",
    "notify_fee_created",
    "notify_fee_waived",
    "notify_ill",
    "notify_loan",
    "notify_member_deactivated",
    "notify_membership_renewed",
    "notify_message_reply",
    "notify_payment_received",
    "notify_printing",
    "notify_program",
    "notify_reservation",
    "notify_room",
    "notify_suggestion",
    "reserve_overdue_notice_sent",
    "room_reminder_sent",
    "run_reminders",
    "unread_count",
]
