"""Small helpers shared by the catalog services."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.errors import NotFound


def resource_not_found(resource: str, resource_id: int) -> NotFound:
    return NotFound(
        f"{resource.capitalize()} {resource_id} does not exist", details={"resource": resource, "id": resource_id}
    )


def exists(db: Session, id_column: sa.ColumnElement, *conditions: sa.ColumnElement) -> bool:
    """True if at least one row of the column's table matches all ``conditions``."""
    return db.scalar(sa.select(id_column).where(*conditions).limit(1)) is not None
