"""Reading programs: programs with featured books, participations of members, point entries, ranking and levels.

Files: ``models`` (tables and shared names), ``rules`` (business numbers), ``schemas`` (requests and responses),
``programs``, ``participation``, ``entries``, ``ranking`` and ``process`` (the operations), ``common`` and ``notices``
(shared helpers).

``usage.py`` holds the hooks and figures that other modules call (member deactivation, branch check, member summary,
programs report). It imports only ``models``, ``rules``, ``common``, ``schemas`` and the audit log, so that the members,
branches, reports and API modules may import it without import cycles. This package file imports nothing, for the same
reason."""
