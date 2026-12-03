"""Printing and copying: printers, print jobs, page packs, the monthly quota, the printing report and the hooks in
``usage.py`` that other modules call.

``usage.py`` and ``quota.py`` must stay free of imports from the other business modules (apart from the few models
and the audit log they already use), so that those modules can use them without import cycles. This file imports
nothing, so that importing the package never pulls anything in."""
