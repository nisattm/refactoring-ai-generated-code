"""Database engine, schema and per-request transaction (LIB-TECH-05 to LIB-TECH-08, LIB-IF-05)."""

from __future__ import annotations

import importlib
import weakref
from collections.abc import Iterator
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import Depends, Request
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from lms.core.settings import Settings
from lms.core.text import normalize


class Base(DeclarativeBase):
    """Base of all ORM models. Models set ``__table_args__ = {"sqlite_autoincrement": True}``
    so that ids are never reused (LIB-COM-14)."""


def _is_memory_url(url: URL) -> bool:
    """True for a SQLite in-memory database URL."""
    return url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:")


def _on_connect(dbapi_connection: Any, _record: Any) -> None:
    """Connect hook: enable foreign keys and register the SQL function ``lms_normalize``."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    # Normalization of LIB-COM-30 for columns that have no stored key (used by search, LIB-SRCH-01).
    dbapi_connection.create_function(
        "lms_normalize", 1, lambda text: None if text is None else normalize(text), deterministic=True
    )


def create_db_engine(database_url: str) -> sa.Engine:
    url = make_url(database_url)
    kwargs: dict = {"connect_args": {"check_same_thread": False}}
    if _is_memory_url(url):
        # In-memory database: all connections of one application must see the same data.
        kwargs["poolclass"] = StaticPool
    engine = sa.create_engine(url, **kwargs)
    sa.event.listen(engine, "connect", _on_connect)
    return engine


_MEMORY_ENGINES: dict[int, sa.Engine] = {}


def get_engine(settings: Settings) -> sa.Engine:
    """The engine of ``settings``. An in-memory database exists once per ``Settings`` object, so that
    ``create_app`` and ``import_dataset`` / ``export_dataset`` called with the same settings see the same data."""
    url = make_url(settings.database_url)
    if _is_memory_url(url):
        key = id(settings)
        engine = _MEMORY_ENGINES.get(key)
        if engine is None:
            engine = _MEMORY_ENGINES[key] = create_db_engine(settings.database_url)
            weakref.finalize(settings, _MEMORY_ENGINES.pop, key, None)
        return engine
    return create_db_engine(settings.database_url)


_MODEL_MODULES = (
    "lms.access.models",
    "lms.audit.models",
    "lms.auth.models",
    "lms.branches.models",
    "lms.catalog.models",
    "lms.courses.models",
    "lms.digital.models",
    "lms.donations.models",
    "lms.equipment.models",
    "lms.events.models",
    "lms.fines.models",
    "lms.ill.models",
    "lms.inventory.models",
    "lms.loans.models",
    "lms.members.models",
    "lms.messaging.models",
    "lms.notifications.models",
    "lms.preservation.models",
    "lms.printing.models",
    "lms.programs.models",
    "lms.purchasing.models",
    "lms.reservations.models",
    "lms.rooms.models",
    "lms.staff.models",
    "lms.suggestions.models",
)


def create_schema(engine: sa.Engine) -> None:
    """LIB-TECH-07: create missing tables."""
    for module_name in _MODEL_MODULES:  # importing registers the models on ``Base.metadata``
        importlib.import_module(module_name)

    Base.metadata.create_all(engine)


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one transaction per request. Any error rolls everything back."""
    factory: sessionmaker[Session] = request.app.state.session_factory
    session = factory()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


# ``scope="function"`` makes the transaction end (commit or rollback) before the response is sent.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
