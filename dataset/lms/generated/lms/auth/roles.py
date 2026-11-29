"""User roles (section 1.3)."""

from __future__ import annotations

from typing import Literal

ADMIN = "admin"
LIBRARIAN = "librarian"
MEMBER = "member"

Role = Literal["member", "librarian", "admin"]
StaffRole = Literal["librarian", "admin"]
