"""Import and export endpoints (sections 19.2 and 19.3)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from fastapi import APIRouter, Body, Path, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.api.common import csv_response, now_of, settings_of
from lms.audit import exporter
from lms.audit.importer import import_data
from lms.auth.deps import AdminOnly, Principal
from lms.core.db import SessionDep
from lms.core.errors import NotFound

router = APIRouter(tags=["import-export"])

T = TypeVar("T")


# Local on purpose: only the import endpoint of this file answers with this model.
class ImportedOut(BaseModel):
    imported: dict[str, int]


def _export_and_record(
    request: Request, db: Session, admin: Principal, entity: str, build: Callable[[Session], T]
) -> T:
    """Build an export, record it in the audit log under ``entity`` and return it."""
    now = now_of(request)
    result = build(db)
    exporter.record_export(db, now, admin.user.id, entity)
    return result


@router.post("/import", response_model=ImportedOut)
def run_import(
    request: Request, db: SessionDep, admin: AdminOnly, data: Annotated[Any, Body()]
) -> ImportedOut:
    now = now_of(request)
    return ImportedOut(imported=import_data(db, now, admin.user.id, settings_of(request).holidays, data))


@router.get("/export")
def export_all(request: Request, db: SessionDep, admin: AdminOnly) -> dict[str, Any]:
    return _export_and_record(request, db, admin, "all", exporter.build_document)


@router.get("/export/{entity}.csv")
def export_csv(
    entity: Annotated[str, Path()], request: Request, db: SessionDep, admin: AdminOnly
) -> Response:
    if entity not in exporter.CSV_ENTITIES:
        raise NotFound(f"Unknown entity {entity}", details={"resource": "entity", "entity": entity})
    text = _export_and_record(request, db, admin, entity, lambda session: exporter.build_csv(session, entity))
    return csv_response(text)
