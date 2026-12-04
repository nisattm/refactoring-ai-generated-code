"""Application factory (LIB-IF-01 to LIB-IF-03, LIB-IF-10)."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from lms.api import (
    audit,
    auth,
    branches,
    calendar,
    catalog,
    dataexchange,
    fines,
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
from lms.api.deps import TodayDep
from lms.api.errors import register_error_handlers
from lms.auth.bootstrap import ensure_bootstrap_admin
from lms.core.db import create_schema, get_engine
from lms.core.settings import Settings

API_PREFIX = "/api/v1"


class HealthOut(BaseModel):
    status: str
    today: str


_ROUTERS = (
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
)


def _build_session_factory(engine: Engine) -> sessionmaker[Session]:
    create_schema(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _create_bootstrap_admin(session_factory: sessionmaker[Session], settings: Settings) -> None:
    with session_factory.begin() as session:
        ensure_bootstrap_admin(session, settings)


def _register_routers(app: FastAPI) -> None:
    api = APIRouter(prefix=API_PREFIX)
    for router in _ROUTERS:
        api.include_router(router)
    app.include_router(api)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()

    engine = get_engine(settings)
    session_factory = _build_session_factory(engine)
    _create_bootstrap_admin(session_factory, settings)

    app = FastAPI(title="Library Management System", version="0.7", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    register_error_handlers(app)

    @app.get("/health", response_model=HealthOut, tags=["health"])
    def health(day: TodayDep) -> HealthOut:
        return HealthOut(status="ok", today=day.isoformat())

    _register_routers(app)
    return app
