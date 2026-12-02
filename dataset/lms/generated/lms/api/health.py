"""Health endpoint (LIB-IF-10). Registered outside the API prefix."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from lms.api.common import today_of

router = APIRouter()


class HealthOut(BaseModel):
    status: str
    today: str


@router.get("/health", response_model=HealthOut, tags=["health"])
def health(request: Request) -> HealthOut:
    return HealthOut(status="ok", today=today_of(request).isoformat())
