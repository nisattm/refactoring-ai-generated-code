"""Bootstrap administrator (LIB-AUTH-01)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import ROLE_ADMIN, User
from lms.auth.users import canonical_email, new_user
from lms.core.clock import local_now
from lms.core.settings import Settings


def ensure_bootstrap_admin(session: Session, settings: Settings) -> None:
    """Create the bootstrap admin if no user with role ``admin`` exists. Idempotent."""
    exists = session.scalar(sa.select(User.id).where(User.role == ROLE_ADMIN).limit(1))
    if exists is not None:
        return
    session.add(
        new_user(
            email=canonical_email(settings.bootstrap_admin_email),
            full_name="Administrator",
            role=ROLE_ADMIN,
            password=settings.bootstrap_admin_password,
            now=local_now(settings.clock),
        )
    )
