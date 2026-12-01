"""Database engine, schema and per-request transaction (LIB-TECH-05 to LIB-TECH-08, LIB-IF-05)."""

from __future__ import annotations

import weakref
from collections.abc import Iterator
from typing import TYPE_CHECKING, Annotated

import sqlalchemy as sa
from fastapi import Depends, Request
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from lms.core.text import normalize

if TYPE_CHECKING:
    from lms.core.settings import Settings


class Base(DeclarativeBase):
    """Base of all ORM models. Models set ``__table_args__ = {"sqlite_autoincrement": True}``
    so that ids are never reused (LIB-COM-14)."""


def _is_memory_database(url: URL) -> bool:
    return url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:")


def _register_connection_hooks(engine: sa.Engine) -> None:
    @sa.event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record) -> None:  # noqa: ANN001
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
    if _is_memory_database(url):
        # In-memory database: all connections of one application must see the same data.
        kwargs["poolclass"] = StaticPool
    engine = sa.create_engine(url, **kwargs)
    _register_connection_hooks(engine)
    return engine


_MEMORY_ENGINES: dict[int, sa.Engine] = {}


def get_engine(settings: Settings) -> sa.Engine:
    """The engine of ``settings``. An in-memory database exists once per ``Settings`` object, so that
    ``create_app`` and ``import_dataset`` / ``export_dataset`` called with the same settings see the same data."""
    if not _is_memory_database(make_url(settings.database_url)):
        return create_db_engine(settings.database_url)
    key = id(settings)
    engine = _MEMORY_ENGINES.get(key)
    if engine is None:
        engine = _MEMORY_ENGINES[key] = create_db_engine(settings.database_url)
        weakref.finalize(settings, _MEMORY_ENGINES.pop, key, None)
    return engine


def _register_models() -> None:
    """Import every model module so that its tables are registered on ``Base.metadata``."""
    import lms.audit.models  # noqa: F401
    import lms.auth.models  # noqa: F401
    import lms.branches.models  # noqa: F401
    import lms.catalog.models  # noqa: F401
    import lms.fines.models  # noqa: F401
    import lms.loans.models  # noqa: F401
    import lms.members.models  # noqa: F401
    import lms.notifications.models  # noqa: F401
    import lms.purchasing.models  # noqa: F401
    import lms.reservations.models  # noqa: F401


def create_schema(engine: sa.Engine) -> None:
    """LIB-TECH-07: create missing tables."""
    _register_models()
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
