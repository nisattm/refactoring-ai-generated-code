"""Single import point of ``release_copy`` for the catalog (LIB-RES-08).

The release procedure belongs to the reservation module. It runs when a copy becomes free: a
returned copy (LIB-LOAN-12), a new copy (LIB-CAT-07), a repaired copy (LIB-CAT-11), a transfer
arrival (LIB-BR-07). This file exists so that the rest of the catalog does not depend on the
reservation module directly: ``lms.catalog.service`` imports ``release_copy`` from here only.
"""

from lms.reservations.service import release_copy

__all__ = ["release_copy"]
