"""Application factory (LIB-IF-01 to LIB-IF-03, LIB-IF-10)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import Engine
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
from lms.api.common import today_of
from lms.api.errors import register_error_handlers
from lms.auth.bootstrap import ensure_bootstrap_admin
from lms.core.db import create_schema, get_engine
from lms.core.settings import Settings

APP_TITLE = "Library Management System"
APP_VERSION = "0.21"
API_PREFIX = "/api/v1"
WEB_DIR = Path(__file__).resolve().parents[2] / "web"
UI_PREFIX = "/ui"

# The order decides route matching (for example ``/members/me`` must come before ``/members/{id}``).
ROUTERS = (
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


class HealthOut(BaseModel):
    status: str
    today: str


health_router = APIRouter(tags=["health"])


@health_router.get("/health", response_model=HealthOut)
def health(request: Request) -> HealthOut:
    return HealthOut(status="ok", today=today_of(request).isoformat())


def _prepare_database(settings: Settings) -> tuple[Engine, sessionmaker]:
    """Engine, schema, session factory and the bootstrap administrator."""
    engine = get_engine(settings)
    create_schema(engine)
    session_factory = sessionmaker(engine, expire_on_commit=False)
    with session_factory.begin() as session:
        ensure_bootstrap_admin(session, settings)
    return engine, session_factory


def _build_api_router() -> APIRouter:
    api = APIRouter(prefix=API_PREFIX)
    for router in ROUTERS:
        api.include_router(router)
    return api


def _mount_ui(app: FastAPI) -> None:
    if WEB_DIR.is_dir():  # LIB-UI-GEN-02: the web interface is optional
        app.mount(UI_PREFIX, StaticFiles(directory=WEB_DIR, html=True), name="ui")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    engine, session_factory = _prepare_database(settings)

    app = FastAPI(title=APP_TITLE, version=APP_VERSION, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    register_error_handlers(app)

    app.include_router(health_router)
    app.include_router(_build_api_router())
    _mount_ui(app)
    return app
