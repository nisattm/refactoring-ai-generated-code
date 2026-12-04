"""Request-scoped dependencies shared by the routers: settings and the configured clock.

Every dependency takes only the `Request`, so none of them adds a parameter to the OpenAPI schema.
"""

from __future__ import annotations

import datetime
from typing import Annotated

from fastapi import Depends, Request

from lms.core.clock import local_now, today
from lms.core.settings import Settings


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_now(request: Request) -> datetime.datetime:
    return local_now(get_settings(request).clock)


def get_today(request: Request) -> datetime.date:
    return today(get_settings(request).clock)


SettingsDep = Annotated[Settings, Depends(get_settings)]
NowDep = Annotated[datetime.datetime, Depends(get_now)]
TodayDep = Annotated[datetime.date, Depends(get_today)]
