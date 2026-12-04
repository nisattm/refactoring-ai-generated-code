"""Names of the copy status values (section 8.2).

Kept free of imports from the rest of the module so that ``models.py`` and ``status.py`` can both use them.
"""

from __future__ import annotations

from typing import Final

AVAILABLE: Final = "available"
ON_LOAN: Final = "on_loan"
ON_HOLD: Final = "on_hold"
IN_TRANSFER: Final = "in_transfer"
DAMAGED: Final = "damaged"
LOST: Final = "lost"
WITHDRAWN: Final = "withdrawn"
