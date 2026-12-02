"""Application factory (LIB-IF-01 to LIB-IF-03, LIB-IF-10)."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from lms.api import (
    audit,
    auth,
    branches,
    calendar,
    catalog,
    dataexchange,
    fines,
    health,
    loans,
    members,
    notifications,
    purchasing,
    reports,
    reservations,
    search,
    transfers,
    users,
)
from lms.api.errors import register_error_handlers
from lms.auth.bootstrap import ensure_bootstrap_admin
from lms.core.db import create_schema, get_engine
from lms.core.settings import Settings

API_PREFIX = "/api/v1"
APP_VERSION = "0.7"


def _build_session_factory(settings: Settings) -> tuple[Engine, sessionmaker[Session]]:
    """Create the engine and the schema, and a session factory bound to the engine."""
    engine = get_engine(settings)
    create_schema(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)


def _bootstrap(session_factory: sessionmaker[Session], settings: Settings) -> None:
    """Make sure the bootstrap administrator exists."""
    with session_factory.begin() as session:
        ensure_bootstrap_admin(session, settings)


def _register_routers(app: FastAPI) -> None:
    """Register the health route and every router below the API prefix."""
    app.include_router(health.router)
    api = APIRouter(prefix=API_PREFIX)
    for router in (
        calendar.router,
        auth.router,
        users.router,
        branches.router,
        members.router,
        catalog.router,
        loans.router,
        reservations.router,
        fines.router,
        transfers.router,
        notifications.router,
        search.router,
        reports.router,
        purchasing.router,
        audit.router,
        dataexchange.router,
    ):
        api.include_router(router)
    app.include_router(api)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()

    engine, session_factory = _build_session_factory(settings)
    _bootstrap(session_factory, settings)

    app = FastAPI(title="Library Management System", version=APP_VERSION, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    register_error_handlers(app)
    _register_routers(app)
    return app
