"""Reading programs: programs, participations, entries and ranking.

The package holds the program models and their constants (``models``, ``rules``), the request and response
schemas (``schemas``), program management (``programs``), joining and reading participations
(``participation``), point entries, completion and rewards (``entries``), levels and ranks (``ranking``),
the periodic closing and reminder run (``process``), and small shared helpers (``common``, ``notices``).

``usage`` holds the hooks and figures that other packages call: the member and branch modules and the
programs report may import it. It imports only models, rules, schemas, ``common`` and the audit log, so
that it can be used without import cycles. This file has no imports for the same reason.
"""
