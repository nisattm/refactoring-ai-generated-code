"""Application factory (LIB-IF-01 to LIB-IF-03, LIB-IF-10)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.orm import sessionmaker

from lms.api import (
    access,
    audit,
    auth,
    branches,
    calendar,
    catalog,
    courses,
    dataexchange,
    digital,
    donations,
    equipment,
    events,
    fines,
    ill,
    inventory,
    loans,
    members,
    messaging,
    notifications,
    preservation,
    printing,
    programs,
    purchasing,
    reports,
    reservations,
    rooms,
    search,
    staff,
    suggestions,
    transfers,
    users,
)
from lms.api.errors import register_error_handlers
from lms.auth.bootstrap import ensure_bootstrap_admin
from lms.core.clock import today
from lms.core.db import create_schema, get_engine
from lms.core.settings import Settings

API_PREFIX = "/api/v1"
WEB_DIR = Path(__file__).resolve().parents[2] / "web"
UI_PREFIX = "/ui"


class HealthOut(BaseModel):
    status: str
    today: str


# The order is part of the contract: it decides the order of the paths in the OpenAPI schema.
ROUTERS: tuple[APIRouter, ...] = (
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
    rooms.router,
    equipment.router,
    digital.router,
    ill.router,
    staff.router,
    events.router,
    courses.router,
    donations.router,
    preservation.router,
    inventory.router,
    suggestions.router,
    programs.router,
    messaging.router,
    access.router,
    printing.router,
)


def _register_handlers(app: FastAPI) -> None:
    register_error_handlers(app)


def _register_health(app: FastAPI) -> None:
    @app.get("/health", response_model=HealthOut, tags=["health"])
    def health(request: Request) -> HealthOut:
        return HealthOut(status="ok", today=today(request.app.state.settings.clock).isoformat())


def _register_routers(app: FastAPI) -> None:
    api = APIRouter(prefix=API_PREFIX)
    for router in ROUTERS:
        api.include_router(router)
    app.include_router(api)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()

    engine = get_engine(settings)
    create_schema(engine)
    session_factory = sessionmaker(engine, expire_on_commit=False)
    with session_factory.begin() as session:
        ensure_bootstrap_admin(session, settings)

    app = FastAPI(title="Library Management System", version="0.21", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    _register_handlers(app)
    _register_health(app)
    _register_routers(app)
    if WEB_DIR.is_dir():  # LIB-UI-GEN-02: the web interface is optional
        app.mount(UI_PREFIX, StaticFiles(directory=WEB_DIR, html=True), name="ui")
    return app
