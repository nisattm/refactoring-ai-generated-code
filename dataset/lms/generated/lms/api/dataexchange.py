"""Import and export endpoints (sections 19.2 and 19.3)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from fastapi import APIRouter, Body, Path, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.api.common import CSV_TYPE, not_found, now_of, settings_of
from lms.audit import exporter
from lms.audit import importer as audit_importer
from lms.auth.deps import AdminOnly, Principal
from lms.core.db import SessionDep

router = APIRouter(tags=["import-export"])

T = TypeVar("T")


class ImportedOut(BaseModel):
    imported: dict[str, int]


def _export(request: Request, db: Session, admin: Principal, entity: str, build: Callable[[Session], T]) -> T:
    """Build an export and record it in the audit log."""
    now = now_of(request)
    result = build(db)
    exporter.record_export(db, now, admin.user.id, entity)
    return result


# The handler name is the operation id of the route; the import itself is done by the audit module.
@router.post("/import", response_model=ImportedOut)
def import_dataset(
    request: Request, db: SessionDep, admin: AdminOnly, data: Annotated[Any, Body()]
) -> ImportedOut:
    now = now_of(request)
    return ImportedOut(imported=audit_importer.import_data(db, now, admin.user.id, settings_of(request).holidays, data))


@router.get("/export")
def export_all(request: Request, db: SessionDep, admin: AdminOnly) -> dict[str, Any]:
    return _export(request, db, admin, "all", exporter.build_document)


@router.get("/export/{entity}.csv")
def export_csv(
    entity: Annotated[str, Path()], request: Request, db: SessionDep, admin: AdminOnly
) -> Response:
    if entity not in exporter.CSV_ENTITIES:
        raise not_found("entity", message=f"Unknown entity {entity}", entity=entity)
    text = _export(request, db, admin, entity, lambda session: exporter.build_csv(session, entity))
    return Response(content=text.encode("utf-8"), media_type=CSV_TYPE)
