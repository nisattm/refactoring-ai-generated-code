"""Import and export without HTTP (LIB-IF-11, LIB-IF-12)."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from lms.audit import exporter, importer
from lms.auth.bootstrap import ensure_bootstrap_admin
from lms.core.clock import local_now
from lms.core.db import create_schema, get_engine
from lms.core.errors import Conflict, ValidationFailed
from lms.core.settings import Settings


def _session_factory(settings: Settings) -> sessionmaker[Session]:
    engine = get_engine(settings)
    create_schema(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _open_session_factory(settings: Settings) -> tuple[sessionmaker[Session], datetime.datetime]:
    """The session factory (the schema exists) and the current local time."""
    return _session_factory(settings), local_now(settings.clock)


def _problem_summary(exc: ValidationFailed) -> str:
    return "; ".join(f"{p['field']}: {p['problem']}" for p in exc.details["fields"])


def import_dataset(settings: Settings, data: dict[str, Any]) -> dict[str, int]:
    """``POST /api/v1/import`` without authentication. Raises ``ValueError`` if the data is invalid and
    ``RuntimeError`` if the database is not empty. Returns the counts per list."""
    factory, now = _open_session_factory(settings)
    try:
        with factory.begin() as session:
            ensure_bootstrap_admin(session, settings)
            return importer.import_data(session, now, None, settings.holidays, data)
    except ValidationFailed as exc:
        raise ValueError(f"invalid dataset: {_problem_summary(exc)}") from None
    except Conflict as exc:
        if exc.code == "DATABASE_NOT_EMPTY":
            raise RuntimeError(exc.message) from None
        raise


def export_dataset(settings: Settings) -> dict[str, Any]:
    """The document of ``GET /api/v1/export`` (section 22.1)."""
    factory, now = _open_session_factory(settings)
    with factory.begin() as session:
        document = exporter.build_document(session)
        exporter.record_export(session, now, None, "all")
    return document
