"""Release of a free copy (LIB-RES-08).

Called when a copy becomes free: a returned copy (LIB-LOAN-12), a new copy (LIB-CAT-07), a
repaired copy (LIB-CAT-11), a transfer arrival (LIB-BR-07). The procedure itself belongs to the
reservation module.

This module is the single place in the catalog package that depends on ``lms.reservations``; the
other modules import ``release_copy`` from here, so the dependency is declared once and the
procedure can be located (or replaced) at one point.
"""

from lms.reservations.service import release_copy

__all__ = ["release_copy"]
