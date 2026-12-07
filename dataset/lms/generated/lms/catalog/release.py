"""Release of a free copy (LIB-RES-08).

Called when a copy becomes free: a returned copy (LIB-LOAN-12), a new copy (LIB-CAT-07), a
repaired copy (LIB-CAT-11), a transfer arrival (LIB-BR-07). The procedure itself belongs to the
reservation module.
"""

# Re-exported here so that the other modules import ``release_copy`` from the catalog and not from the
# reservation module. This keeps their imports of the reservation module out of the import cycles
# between the two modules.
from lms.reservations.service import release_copy

__all__ = ["release_copy"]
