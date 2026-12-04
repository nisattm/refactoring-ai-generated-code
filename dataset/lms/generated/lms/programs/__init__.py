"""Reading programs.

The package holds the programs and their featured books (``programs.py``), the participations of members
(``participation.py``), the point entries with completion and rewards (``entries.py``), the ranking
(``ranking.py``), the periodic closing and reminders (``process.py``) and the hooks and figures that other modules
call (``usage.py``).

``usage.py`` is the only file meant to be imported by modules that the programs depend on, such as members and
branches, and by the reports. It imports nothing but the models, schemas, rules, ``common.py`` and the audit log, so
it cannot create import cycles. The other files import services of other modules and must not be imported from
those modules.

This file has no imports on purpose: importing the package must never pull in ``usage.py`` or anything else.
"""
