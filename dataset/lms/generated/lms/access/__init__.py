"""Member cards and building access.

The package holds the library cards, the gate scans (entry and exit), the day passes for visitors, the
access bans, the occupancy figures and settings of a branch, the visits report, and the hooks in
``usage.py`` that other modules call.

``usage.py`` must stay free of imports from the other business modules, so that they can use it without
import cycles. For the same reason this file imports nothing.
"""
