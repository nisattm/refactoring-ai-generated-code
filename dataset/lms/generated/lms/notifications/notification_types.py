"""Notification type names (section 14): the single list the service and the schemas share."""

from __future__ import annotations

from typing import Literal

NotificationType = Literal[
    "reservation_ready",
    "reservation_in_transit",
    "reservation_expired",
    "reservation_cancelled",
    "loan_created",
    "loan_renewed",
    "loan_returned",
    "loan_lost",
    "fee_created",
    "payment_received",
    "fee_waived",
    "membership_renewed",
    "member_deactivated",
    "due_reminder",
    "overdue_notice",
]

RESERVATION_READY: NotificationType = "reservation_ready"
RESERVATION_IN_TRANSIT: NotificationType = "reservation_in_transit"
RESERVATION_EXPIRED: NotificationType = "reservation_expired"
RESERVATION_CANCELLED: NotificationType = "reservation_cancelled"
LOAN_CREATED: NotificationType = "loan_created"
LOAN_RENEWED: NotificationType = "loan_renewed"
LOAN_RETURNED: NotificationType = "loan_returned"
LOAN_LOST: NotificationType = "loan_lost"
FEE_CREATED: NotificationType = "fee_created"
PAYMENT_RECEIVED: NotificationType = "payment_received"
FEE_WAIVED: NotificationType = "fee_waived"
MEMBERSHIP_RENEWED: NotificationType = "membership_renewed"
MEMBER_DEACTIVATED: NotificationType = "member_deactivated"
DUE_REMINDER: NotificationType = "due_reminder"
OVERDUE_NOTICE: NotificationType = "overdue_notice"
