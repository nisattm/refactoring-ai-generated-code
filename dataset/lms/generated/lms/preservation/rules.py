"""Vocabulary, limits and pure business rules of the preservation module.

The value sets (conditions, job kinds, providers, priorities, job statuses, outcomes) are declared once as
``Literal`` types. The named constants below each of them are unpacked from the same declaration, so the request
schemas and the services always use the same strings.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Literal, get_args

from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO

# --- vocabulary -------------------------------------------------------------------------------

Condition = Literal["good", "worn", "fragile"]
CONDITION_GOOD, CONDITION_WORN, CONDITION_FRAGILE = get_args(Condition)

JobKind = Literal["repair", "rebinding", "conservation"]

Provider = Literal["in_house", "supplier"]
PROVIDER_IN_HOUSE, PROVIDER_SUPPLIER = get_args(Provider)

Priority = Literal["normal", "urgent"]
PRIORITY_NORMAL, PRIORITY_URGENT = get_args(Priority)

JobStatus = Literal["requested", "approved", "sent", "returned", "cancelled", "lost"]
(
    STATUS_REQUESTED,
    STATUS_APPROVED,
    STATUS_SENT,
    STATUS_RETURNED,
    STATUS_CANCELLED,
    STATUS_LOST,
) = get_args(JobStatus)

Outcome = Literal["repaired", "unrepairable"]
OUTCOME_REPAIRED, OUTCOME_UNREPAIRABLE = get_args(Outcome)

# A job that is not finished: it still blocks its copy and counts against its supplier.
OPEN_STATUSES = (STATUS_REQUESTED, STATUS_APPROVED, STATUS_SENT)
# A job whose estimated cost is reserved in the budget.
COMMITTED_STATUSES = (STATUS_APPROVED, STATUS_SENT)
# A job that staff may still cancel.
CANCELLABLE_STATUSES = (STATUS_REQUESTED, STATUS_APPROVED)

CANCEL_STAFF = "staff_request"
CANCEL_EXPIRED = "expired"

# Statuses of a copy, owned by the catalog.
COPY_AVAILABLE = "available"
COPY_DAMAGED = "damaged"
COPY_IN_REPAIR = "in_repair"
COPY_LOST = "lost"
COPY_WITHDRAWN = "withdrawn"
# A copy in one of these statuses may be sent to repair.
SENDABLE_COPY_STATUSES = (COPY_DAMAGED, COPY_AVAILABLE)
# A copy in one of these statuses cannot be inspected any more.
UNINSPECTABLE_COPY_STATUSES = (COPY_LOST, COPY_WITHDRAWN)

# Values owned by other modules that the preservation rules rely on.
LOAN_RETURNED = "returned"
LOAN_RETURN_CONDITION_DAMAGED = "damaged"
FEE_KIND_DAMAGE = "damage_fee"
ROLE_ADMIN = "admin"

# --- limits ------------------------------------------------------------------------------------

MIN_YEAR = 2000  # first budget year accepted in a URL
MAX_YEAR = 2100  # last budget year accepted in a URL
MAX_BUDGET = Decimal("1000000.00")  # largest yearly budget of a branch
MAX_COST = Decimal("100000.00")  # largest estimated or actual cost of one job

APPROVAL_LIMIT = Decimal("500.00")  # above this cost only an admin approves a job
URGENT_MARGIN = Decimal("0.10")  # share of the budget that an urgent job may exceed
OVERRUN_FACTOR = Decimal("1.2")  # an actual cost above this multiple of the estimate needs a cost note
OVERRUN_PERCENT = int(OVERRUN_FACTOR * 100)
REQUEST_EXPIRY_DAYS = 60  # a request that is not approved after this many days is cancelled
WORN_LOANS = 30  # a worn copy with at least this many loans is suggested for repair

TURNAROUND_DAYS = {"repair": 7, "rebinding": 21, "conservation": 42}
SUPPLIER_EXTRA_DAYS = 7
URGENT_DIVISOR = 2  # an urgent job takes half the time

COST_RANGE_MESSAGE = f"the cost must be between {ZERO} and {MAX_COST}"
BUDGET_RANGE_MESSAGE = f"amount must be between {ZERO} and {MAX_BUDGET}"
APPROVAL_FORBIDDEN_MESSAGE = f"Only an admin approves a job above {APPROVAL_LIMIT}"
OVERRUN_NOTE_MESSAGE = f"cost_note is required when the actual cost is over {OVERRUN_PERCENT} % of the estimate"


# --- rules -------------------------------------------------------------------------------------


def halve_rounding_up(days: int) -> int:
    """``days`` divided by ``URGENT_DIVISOR``, rounded up to a whole day."""
    return -(-days // URGENT_DIVISOR)


def turnaround_days(kind: str, provider: str, priority: str) -> int:
    """Days until a job is due back: by kind, longer for a supplier, halved for an urgent job."""
    days = TURNAROUND_DAYS[kind] + (SUPPLIER_EXTRA_DAYS if provider == PROVIDER_SUPPLIER else 0)
    if priority == PRIORITY_URGENT:
        days = halve_rounding_up(days)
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
    """The local time range from the start of ``first`` up to (excluding) the start of the day after ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """The local time range from 1 January of ``year`` up to (excluding) 1 January of the next year."""
    return (
        datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ),
        datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ),
    )
