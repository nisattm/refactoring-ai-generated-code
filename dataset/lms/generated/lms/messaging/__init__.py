"""Announcements and message threads between members and staff.

The package holds the models (``models``), the business values (``rules``), the request and response schemas
(``schemas``), the announcement and thread services (``announcements``, ``threads``), the scheduled processing
(``process``), the report (``reports``), small shared helpers (``common``, ``support``) and the hooks and figures that
other modules use (``usage``).

``usage`` and ``support`` must stay free of imports from the other business modules, so that those modules can import
them without cycles. For the same reason this file imports nothing.
"""
