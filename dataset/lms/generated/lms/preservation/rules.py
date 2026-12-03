"""Constants and pure business rules of the preservation package.

Holds the status, provider, priority and outcome names, the limits of budgets and costs, the approval and
turnaround rules, and the time windows (local days and years) used to select jobs.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Final, Literal, get_args

from lms.core.clock import LOCAL_TZ

# --- allowed values of the request and response fields -------------------------------------------

Condition = Literal["good", "worn", "fragile"]
JobKind = Literal["repair", "rebinding", "conservation"]
Provider = Literal["in_house", "supplier"]
Priority = Literal["normal", "urgent"]
JobStatus = Literal["requested", "approved", "sent", "returned", "cancelled", "lost"]
Outcome = Literal["repaired", "unrepairable"]

CONDITIONS: Final = get_args(Condition)
JOB_KINDS: Final = get_args(JobKind)
PROVIDERS: Final = get_args(Provider)
PRIORITIES: Final = get_args(Priority)
JOB_STATUSES: Final = get_args(JobStatus)
OUTCOMES: Final = get_args(Outcome)

# --- job statuses and groups of statuses ------------------------------------------------------------

STATUS_REQUESTED: Final = "requested"
STATUS_APPROVED: Final = "approved"
STATUS_SENT: Final = "sent"
STATUS_RETURNED: Final = "returned"
STATUS_CANCELLED: Final = "cancelled"
STATUS_LOST: Final = "lost"

# A job in one of these statuses still blocks its copy and its supplier.
OPEN_STATUSES: Final = (STATUS_REQUESTED, STATUS_APPROVED, STATUS_SENT)
# A job in one of these statuses has money set aside in the budget.
COMMITTED_STATUSES: Final = (STATUS_APPROVED, STATUS_SENT)
# A job in one of these statuses can still be cancelled.
CANCELLABLE_STATUSES: Final = (STATUS_REQUESTED, STATUS_APPROVED)

# --- reasons, providers, priorities, outcomes -------------------------------------------------------

CANCEL_STAFF: Final = "staff_request"
CANCEL_EXPIRED: Final = "expired"

PROVIDER_IN_HOUSE: Final = "in_house"
PROVIDER_SUPPLIER: Final = "supplier"

PRIORITY_NORMAL: Final = "normal"
PRIORITY_URGENT: Final = "urgent"

OUTCOME_REPAIRED: Final = "repaired"
OUTCOME_UNREPAIRABLE: Final = "unrepairable"

# --- copies and loans seen by this package ---------------------------------------------------------

COPY_AVAILABLE: Final = "available"
COPY_DAMAGED: Final = "damaged"
COPY_IN_REPAIR: Final = "in_repair"
COPY_LOST: Final = "lost"
COPY_WITHDRAWN: Final = "withdrawn"

LOAN_RETURNED: Final = "returned"  # status of a loan that is over
RETURNED_DAMAGED: Final = "damaged"  # condition on return of a loan whose copy came back damaged

CONDITION_GOOD: Final = "good"
CONDITION_WORN: Final = "worn"
CONDITION_FRAGILE: Final = "fragile"

# A copy in one of these statuses can be sent to repair.
SENDABLE_COPY_STATUSES: Final = (COPY_DAMAGED, COPY_AVAILABLE)
# A copy in one of these statuses cannot be inspected any more.
UNINSPECTABLE_COPY_STATUSES: Final = (COPY_LOST, COPY_WITHDRAWN)

# The user role that may approve expensive jobs.
ADMIN_ROLE: Final = "admin"

# --- limits ---------------------------------------------------------------------------------------

MIN_YEAR: Final = 2000  # first budget year accepted by the endpoints
MAX_YEAR: Final = 2100  # last budget year accepted by the endpoints
MAX_BUDGET: Final = Decimal("1000000.00")  # largest yearly budget of a branch
MAX_COST: Final = Decimal("100000.00")  # largest estimated or actual cost of a job

APPROVAL_LIMIT: Final = Decimal("500.00")  # above this cost only an admin approves a job
URGENT_MARGIN: Final = Decimal("0.10")  # share of the budget an urgent job may exceed
OVERRUN_FACTOR: Final = Decimal("1.2")  # an actual cost above this multiple of the estimate needs a note
REQUEST_EXPIRY_DAYS: Final = 60  # a request not approved within this many days is cancelled
WORN_LOANS: Final = 30  # a worn copy with at least this many loans is suggested for repair

TURNAROUND_DAYS: Final = {"repair": 7, "rebinding": 21, "conservation": 42}
SUPPLIER_EXTRA_DAYS: Final = 7  # a supplier needs this many days longer
URGENT_DIVISOR: Final = 2  # an urgent job takes this many times less time


def divide_rounding_up(days: int, divisor: int) -> int:
    return (days + divisor - 1) // divisor


def turnaround_days(kind: str, provider: str, priority: str) -> int:
    """Days a job of this kind takes: longer at a supplier, shorter when urgent (rounded up)."""
    days = TURNAROUND_DAYS[kind] + (SUPPLIER_EXTRA_DAYS if provider == PROVIDER_SUPPLIER else 0)
    if priority == PRIORITY_URGENT:
        days = divide_rounding_up(days, URGENT_DIVISOR)
    return days


def due_back_for(sent_on: datetime.date, kind: str, provider: str, priority: str) -> datetime.date:
    return sent_on + datetime.timedelta(days=turnaround_days(kind, provider, priority))


def check_supplier_rule(provider: str, supplier_id: int | None) -> None:
    """``supplier_id`` is required for a ``supplier`` job and must be null for an ``in_house`` job."""
    if provider == PROVIDER_SUPPLIER and supplier_id is None:
        raise ValueError("supplier_id is required for a supplier job")
    if provider == PROVIDER_IN_HOUSE and supplier_id is not None:
        raise ValueError("supplier_id must be null for an in-house job")


def local_day_range(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of ``first`` and the start of the day after ``last``, in the local time zone."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of ``year`` and the start of the next year, in the local time zone."""
    return datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ), datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ)
