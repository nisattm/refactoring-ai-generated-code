"""Shipments to a bindery (LIB-PRE-19, LIB-PRE-20)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, reference_not_found
from lms.core.timeutil import format_datetime
from lms.preservation import jobs
from lms.preservation.common import audit, get_or_404, supplier_inactive
from lms.preservation.models import APPROVED, SENT, RepairJob, Shipment
from lms.preservation.schemas import ShipmentOut
from lms.purchasing.models import Supplier


def get_shipment_or_404(db: Session, shipment_id: int) -> Shipment:
    return get_or_404(db, Shipment, shipment_id, "Shipment", "repair_shipment")


def shipment_out(db: Session, shipment: Shipment) -> ShipmentOut:
    rows = db.execute(
        sa.select(RepairJob.id, RepairJob.status).where(RepairJob.shipment_id == shipment.id).order_by(RepairJob.id)
    ).all()
    return ShipmentOut(
        id=shipment.id,
        code=shipment.code,
        supplier_id=shipment.supplier_id,
        branch_id=shipment.branch_id,
        job_ids=[job_id for job_id, _ in rows],
        open_jobs=sum(1 for _, status in rows if status == SENT),
        sent_at=format_datetime(shipment.sent_at),
    )


def _load_jobs(db: Session, job_ids: list[int]) -> list[RepairJob]:
    found: list[RepairJob] = []
    for job_id in job_ids:
        job = db.get(RepairJob, job_id)
        if job is None:
            raise reference_not_found("job_ids", job_id)
        found.append(job)
    return found


def _fits_shipment(job: RepairJob, supplier_id: int, branch_id: int) -> bool:
    """Whether the job is an approved job of the supplier and the branch of the shipment."""
    return (
        job.status == APPROVED
        and job.provider == "supplier"
        and job.supplier_id == supplier_id
        and job.branch_id == branch_id
    )


def _check_shippable(found: list[RepairJob], supplier_id: int) -> None:
    branch_id = found[0].branch_id
    for job in found:
        if not _fits_shipment(job, supplier_id, branch_id):
            raise Conflict(
                f"Repair job {job.id} cannot be sent in this shipment",
                code="SHIPMENT_MISMATCH",
                details={"job_id": job.id},
            )


def _next_code(db: Session, branch: Branch) -> str:
    count = db.scalar(sa.select(sa.func.count()).select_from(Shipment).where(Shipment.branch_id == branch.id)) or 0
    return f"SH-{branch.code}-{count + 1}"


def create_shipment(
    db: Session, now: datetime.datetime, actor: User, *, supplier_id: int, job_ids: list[int]
) -> Shipment:
    """LIB-PRE-19: all jobs are sent or none."""
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    found = _load_jobs(db, job_ids)
    if not supplier.is_active:
        raise supplier_inactive(supplier)
    _check_shippable(found, supplier_id)
    branch_id = found[0].branch_id
    branch = db.get(Branch, branch_id)
    assert branch is not None
    shipment = Shipment(code=_next_code(db, branch), supplier_id=supplier_id, branch_id=branch_id, sent_at=now)
    db.add(shipment)
    db.flush()
    for job in found:
        jobs.start_repair(db, now, job, shipment.id)
    db.flush()
    audit(
        db,
        now,
        actor.id,
        "repair_shipment_sent",
        "repair_shipment",
        shipment.id,
        {
            "code": shipment.code,
            "supplier_id": supplier_id,
            "branch_id": branch_id,
            "job_ids": sorted(job_ids),
        },
    )
    return shipment


def shipment_list_stmt(supplier_id: int | None, branch_id: int | None) -> sa.Select[tuple[Shipment]]:
    """LIB-PRE-20."""
    conditions: list[sa.ColumnElement[bool]] = []
    if supplier_id is not None:
        conditions.append(Shipment.supplier_id == supplier_id)
    if branch_id is not None:
        conditions.append(Shipment.branch_id == branch_id)
    return sa.select(Shipment).where(*conditions).order_by(Shipment.id.desc())
