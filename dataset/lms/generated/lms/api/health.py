"""Health endpoint. It lives outside the versioned API prefix."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from lms.api.common import today_of

router = APIRouter(tags=["health"])


class HealthOut(BaseModel):
    status: str
    today: str


@router.get("/health", response_model=HealthOut)
def health(request: Request) -> HealthOut:
    return HealthOut(status="ok", today=today_of(request).isoformat())
