"""Constants and pure rules of the preservation package.

It holds the value sets (statuses, providers, priorities, outcomes), the business limits of budgets, costs and
approvals, the turnaround rule of a repair job and the time windows used by budget years and reports.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Final, Literal

from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount

# --- value sets ------------------------------------------------------------------------------------

Condition = Literal["good", "worn", "fragile"]
JobKind = Literal["repair", "rebinding", "conservation"]
Provider = Literal["in_house", "supplier"]
Priority = Literal["normal", "urgent"]
JobStatus = Literal["requested", "approved", "sent", "returned", "cancelled", "lost"]
Outcome = Literal["repaired", "unrepairable"]

# Job statuses.
STATUS_REQUESTED: Final = "requested"
STATUS_APPROVED: Final = "approved"
STATUS_SENT: Final = "sent"
STATUS_RETURNED: Final = "returned"
STATUS_CANCELLED: Final = "cancelled"
STATUS_LOST: Final = "lost"

# Job statuses that count as an open job of a copy.
OPEN_STATUSES: Final = (STATUS_REQUESTED, STATUS_APPROVED, STATUS_SENT)
# Job statuses whose estimated cost is reserved in the budget.
COMMITTED_STATUSES: Final = (STATUS_APPROVED, STATUS_SENT)
# Job statuses in which a job can still be cancelled by the staff.
CANCELLABLE_STATUSES: Final = (STATUS_REQUESTED, STATUS_APPROVED)

# Reasons for the cancellation of a job.
CANCEL_STAFF: Final = "staff_request"
CANCEL_EXPIRED: Final = "expired"

# Providers of a repair.
PROVIDER_IN_HOUSE: Final = "in_house"
PROVIDER_SUPPLIER: Final = "supplier"

# Priorities of a job.
PRIORITY_NORMAL: Final = "normal"
PRIORITY_URGENT: Final = "urgent"

# Outcomes of a returned job.
OUTCOME_REPAIRED: Final = "repaired"
OUTCOME_UNREPAIRABLE: Final = "unrepairable"

# Statuses of a copy (owned by the catalog) that matter here.
COPY_AVAILABLE: Final = "available"
COPY_DAMAGED: Final = "damaged"
COPY_IN_REPAIR: Final = "in_repair"
COPY_LOST: Final = "lost"
COPY_WITHDRAWN: Final = "withdrawn"
# A copy needs one of these statuses to be sent to a repair.
SENDABLE_COPY_STATUSES: Final = (COPY_DAMAGED, COPY_AVAILABLE)
# A copy with one of these statuses cannot be inspected.
UNINSPECTABLE_COPY_STATUSES: Final = (COPY_LOST, COPY_WITHDRAWN)

# Values owned by the loans and fines modules.
LOAN_RETURNED: Final = "returned"
RETURNED_DAMAGED: Final = "damaged"
DAMAGE_FEE_KIND: Final = "damage_fee"

# Role that may approve expensive jobs.
ROLE_ADMIN: Final = "admin"

# --- limits ----------------------------------------------------------------------------------------

MIN_YEAR = 2000  # first budget year accepted by the API
MAX_YEAR = 2100  # last budget year accepted by the API
MAX_BUDGET = Decimal("1000000.00")  # highest yearly budget of a branch
MAX_COST = Decimal("100000.00")  # highest estimated or actual cost of a job

COST_RANGE_MESSAGE = f"the cost must be between {format_amount(ZERO)} and {format_amount(MAX_COST)}"
BUDGET_RANGE_MESSAGE = f"amount must be between {format_amount(ZERO)} and {format_amount(MAX_BUDGET)}"

APPROVAL_LIMIT = Decimal("500.00")  # above this estimated cost only an admin approves a job
URGENT_MARGIN = Decimal("0.10")  # share of the budget an urgent job may exceed
OVERRUN_FACTOR = Decimal("1.2")  # an actual cost above this multiple of the estimate needs a cost note
OVERRUN_PERCENT = int(OVERRUN_FACTOR * 100)  # the same limit as a percentage, for messages
REQUEST_EXPIRY_DAYS = 60  # a request that is not approved after this many days is cancelled
WORN_LOANS = 30  # a worn copy with at least this many loans is suggested for a repair

TURNAROUND_DAYS = {"repair": 7, "rebinding": 21, "conservation": 42}
SUPPLIER_EXTRA_DAYS = 7  # extra days of a job done by a supplier
URGENT_DIVISOR = 2  # an urgent job takes this part of the normal turnaround


def check_supplier_rule(provider: str, supplier_id: int | None) -> None:
    """A supplier is required for a ``supplier`` job and must be null for an ``in_house`` job."""
    if provider == PROVIDER_SUPPLIER and supplier_id is None:
        raise ValueError("supplier_id is required for a supplier job")
    if provider == PROVIDER_IN_HOUSE and supplier_id is not None:
        raise ValueError("supplier_id must be null for an in-house job")


def halve_rounding_up(days: int) -> int:
    """Divide by ``URGENT_DIVISOR`` and round up to whole days (7 days become 4)."""
    return -(-days // URGENT_DIVISOR)


def turnaround_days(kind: str, provider: str, priority: str) -> int:
    """Days between sending a job and the day it is due back."""
    days = TURNAROUND_DAYS[kind] + (SUPPLIER_EXTRA_DAYS if provider == PROVIDER_SUPPLIER else 0)
    if priority == PRIORITY_URGENT:
        days = halve_rounding_up(days)
    return days


def due_back_for(sent_on: datetime.date, kind: str, provider: str, priority: str) -> datetime.date:
    return sent_on + datetime.timedelta(days=turnaround_days(kind, provider, priority))


def local_day_range(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of ``first`` and the start of the day after ``last`` in the local time zone."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of ``year`` and the start of the next year in the local time zone."""
    return (
        datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ),
        datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ),
    )
