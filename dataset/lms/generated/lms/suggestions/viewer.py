"""Who reads suggestions (LIB-SUG-02, LIB-SUG-12)."""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class Viewer:
    """Staff see everything; a member sees ``mine`` and ``supported_by_me`` and no ``member_id`` of other members'
    suggestions."""

    member_id: int | None = None  # None for staff
    hide_member_id: bool = False

    @property
    def is_staff(self) -> bool:
        return self.member_id is None


STAFF = Viewer()
