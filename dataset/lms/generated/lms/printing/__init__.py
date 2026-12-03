"""Printing and copying: printers, print jobs, page packs, the monthly free-page quota and the report.

``usage.py`` holds the hooks and figures that other modules call (member summary, cancelling the queued jobs of a
deactivated member, "does the branch have printers"). ``usage.py`` and ``quota.py`` must stay free of imports from the
other business modules (no service layers), so that those modules can use them without import cycles. For the same
reason this file has no imports."""
