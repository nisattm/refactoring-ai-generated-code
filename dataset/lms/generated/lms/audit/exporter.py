"""Export of the JSON dataset and CSV files (LIB-IO-07 to LIB-IO-09, LIB-IO-12 to LIB-IO-14).

Facade over ``export_records`` (JSON dataset) and ``export_csv`` (CSV files); it adds the audit entry
of an export.
"""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.audit.export_csv import CSV_COLUMNS, CSV_ENTITIES, build_csv
from lms.audit.export_records import build_document
from lms.audit.service import record

__all__ = ["CSV_COLUMNS", "CSV_ENTITIES", "build_csv", "build_document", "record_export"]


def record_export(db: Session, now: datetime.datetime, actor_user_id: int | None, entity: str) -> None:
    """LIB-IO-09. ``entity`` is ``"all"`` for the JSON dataset, otherwise a CSV entity."""
    record(
        db,
        at=now,
        event="data_exported",
        actor_user_id=actor_user_id,
        entity_type="dataset",
        entity_id=None,
        details={"entity": entity},
    )
