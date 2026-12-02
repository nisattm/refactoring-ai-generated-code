"""Single import point of ``release_copy`` for the catalog (LIB-RES-08).

This file exists so that the catalog does not depend directly on the reservation module: the
catalog service imports ``release_copy`` from here only. The procedure itself belongs to the
reservation module. It is called when a copy becomes free: a returned copy (LIB-LOAN-12), a new
copy (LIB-CAT-07), a repaired copy (LIB-CAT-11), a transfer arrival (LIB-BR-07).
"""

from lms.reservations.service import release_copy

__all__ = ["release_copy"]
