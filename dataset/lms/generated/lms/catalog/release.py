"""Single import point of ``release_copy`` for the catalog.

This file exists so that the rest of the catalog does not depend directly on the reservation
module: catalog code imports ``release_copy`` from here and only this file knows where it lives.

``release_copy`` is the release of a free copy (LIB-RES-08). It is called when a copy becomes
free: a returned copy (LIB-LOAN-12), a new copy (LIB-CAT-07), a repaired copy (LIB-CAT-11), a
transfer arrival (LIB-BR-07). The procedure itself belongs to the reservation module.
"""

from lms.reservations.service import release_copy

__all__ = ["release_copy"]
