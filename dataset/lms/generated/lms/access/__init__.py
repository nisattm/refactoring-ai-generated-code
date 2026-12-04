"""Member cards and building access.

The package holds the library cards (issue, loss report, expiry), the gate scans (entry and exit),
the day passes for visitors, the access bans, the occupancy of a branch with its settings, and the
hooks and figures in ``usage.py`` that other modules call.

``usage.py`` must stay free of imports from the other business modules, so that those modules can
use it without import cycles. For the same reason this file imports nothing."""
