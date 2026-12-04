"""Announcements and message threads.

The package holds the announcements (models, rules, `announcements.py`), the member/staff message threads
(`threads.py`), the scheduled processing (`process.py`), the messaging report (`reports.py`) and the hooks that other
modules call (`usage.py`).

`usage.py` must stay free of imports from the other business modules, because those modules import it. Nothing is
imported here, so that importing the package never creates a cycle.
"""
