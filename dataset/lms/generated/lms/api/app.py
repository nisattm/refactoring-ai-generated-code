"""Application factory (LIB-IF-01 to LIB-IF-03, LIB-IF-10)."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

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


def _build_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(engine, expire_on_commit=False)


def _bootstrap(session_factory: sessionmaker, settings: Settings) -> None:
    with session_factory.begin() as session:
        ensure_bootstrap_admin(session, settings)


def _register_routers(app: FastAPI) -> None:
    app.include_router(health.router)
    api = APIRouter(prefix=API_PREFIX)
    api.include_router(calendar.router)
    api.include_router(auth.router)
    api.include_router(users.router)
    api.include_router(branches.router)
    api.include_router(members.router)
    api.include_router(catalog.router)
    api.include_router(loans.router)
    api.include_router(reservations.router)
    api.include_router(fines.router)
    api.include_router(transfers.router)
    api.include_router(notifications.router)
    api.include_router(search.router)
    api.include_router(reports.router)
    api.include_router(purchasing.router)
    api.include_router(audit.router)
    api.include_router(dataexchange.router)
    app.include_router(api)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()

    engine = get_engine(settings)
    create_schema(engine)
    session_factory = _build_session_factory(engine)
    _bootstrap(session_factory, settings)

    app = FastAPI(title="Library Management System", version=APP_VERSION, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    register_error_handlers(app)
    _register_routers(app)
    return app
