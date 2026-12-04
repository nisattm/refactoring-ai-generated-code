"""Read access to loans: lookup by id and the filtered listing (LIB-LOAN-14)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.core.errors import NotFound
from lms.loans.models import OPEN, Loan


def get_loan_or_404(db: Session, loan_id: int) -> Loan:
    loan = db.get(Loan, loan_id)
    if loan is None:
        raise NotFound(f"Loan {loan_id} does not exist", details={"resource": "loan", "id": loan_id})
    return loan


def loan_list_stmt(
    today: datetime.date,
    *,
    member_id: int | None = None,
    copy_id: int | None = None,
    book_id: int | None = None,
    branch_id: int | None = None,
    status: str | None = None,
    overdue: bool | None = None,
    due_before: datetime.date | None = None,
) -> sa.Select[tuple[Loan]]:
    """LIB-LOAN-14: filtered loans, newest first."""
    stmt = sa.select(Loan).order_by(Loan.id.desc())
    if member_id is not None:
        stmt = stmt.where(Loan.member_id == member_id)
    if copy_id is not None:
        stmt = stmt.where(Loan.copy_id == copy_id)
    if book_id is not None:
        stmt = stmt.where(Loan.copy_id.in_(sa.select(Copy.id).where(Copy.book_id == book_id)))
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    if status is not None:
        stmt = stmt.where(Loan.status == status)
    if overdue is not None:
        is_overdue = sa.and_(Loan.status == OPEN, Loan.due_date < today)
        stmt = stmt.where(is_overdue if overdue else sa.not_(is_overdue))
    if due_before is not None:
        stmt = stmt.where(Loan.due_date <= due_before)
    return stmt
