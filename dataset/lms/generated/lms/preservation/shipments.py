"""Shipments to a bindery (LIB-PRE-19, LIB-PRE-20)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, reference_not_found
from lms.core.timeutil import format_datetime
from lms.preservation import jobs, rules
from lms.preservation.common import not_found, optional_filters, require_active_supplier
from lms.preservation.models import RepairJob, Shipment
from lms.preservation.schemas import ShipmentOut
from lms.purchasing.models import Supplier


def get_shipment_or_404(db: Session, shipment_id: int) -> Shipment:
    shipment = db.get(Shipment, shipment_id)
    if shipment is None:
        raise not_found("repair_shipment", "Shipment", shipment_id)
    return shipment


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
        open_jobs=sum(1 for _, status in rows if status == rules.STATUS_SENT),
        sent_at=format_datetime(shipment.sent_at),
    )


def _load_jobs(db: Session, job_ids: list[int]) -> list[RepairJob]:
    """The jobs in the order of ``job_ids``; the first missing id of the request is reported."""
    by_id = {job.id: job for job in db.scalars(sa.select(RepairJob).where(RepairJob.id.in_(job_ids)))}
    found: list[RepairJob] = []
    for job_id in job_ids:
        job = by_id.get(job_id)
        if job is None:
            raise reference_not_found("job_ids", job_id)
        found.append(job)
    return found


def _require_shippable(supplier: Supplier, found: list[RepairJob]) -> None:
    """The supplier must be active; then all jobs must be approved jobs of the supplier at one branch."""
    require_active_supplier(supplier)
    branch_id = found[0].branch_id
    for job in found:
        if (
            job.status != rules.STATUS_APPROVED
            or job.provider != rules.PROVIDER_SUPPLIER
            or job.supplier_id != supplier.id
            or job.branch_id != branch_id
        ):
            raise Conflict(
                f"Repair job {job.id} cannot be sent in this shipment",
                code="SHIPMENT_MISMATCH",
                details={"job_id": job.id},
            )


def _next_shipment_code(db: Session, branch_id: int) -> str:
    """The code of the next shipment of the branch: the branch code and a running number."""
    branch_code = db.execute(sa.select(Branch.code).where(Branch.id == branch_id)).scalar_one()
    count = db.scalar(sa.select(sa.func.count()).select_from(Shipment).where(Shipment.branch_id == branch_id)) or 0
    return f"SH-{branch_code}-{count + 1}"


def create_shipment(
    db: Session, now: datetime.datetime, actor: User, *, supplier_id: int, job_ids: list[int]
) -> Shipment:
    """LIB-PRE-19: all jobs are sent or none."""
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    found = _load_jobs(db, job_ids)
    _require_shippable(supplier, found)
    branch_id = found[0].branch_id
    shipment = Shipment(
        code=_next_shipment_code(db, branch_id), supplier_id=supplier_id, branch_id=branch_id, sent_at=now
    )
    db.add(shipment)
    db.flush()
    for job in found:
        jobs.start_repair(db, now, job, shipment.id)
    db.flush()
    record(
        db,
        at=now,
        event="repair_shipment_sent",
        actor_user_id=actor.id,
        entity_type="repair_shipment",
        entity_id=shipment.id,
        details={
            "code": shipment.code,
            "supplier_id": supplier_id,
            "branch_id": branch_id,
            "job_ids": sorted(job_ids),
        },
    )
    return shipment


def shipment_list_stmt(supplier_id: int | None, branch_id: int | None) -> sa.Select[tuple[Shipment]]:
    """LIB-PRE-20."""
    return optional_filters(
        sa.select(Shipment).order_by(Shipment.id.desc()),
        ((Shipment.supplier_id, supplier_id), (Shipment.branch_id, branch_id)),
    )
