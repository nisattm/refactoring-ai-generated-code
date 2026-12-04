"""Announcements and messages.

The package holds the announcements of the library (with read marks, audiences, publication and statistics),
the message threads between members and staff, the scheduled processing, the messaging report and the hooks
that other modules call (in ``usage.py``).

``usage.py`` must stay free of imports from the other business modules (it imports only the messaging models
and schemas and the audit log), so that other modules can import it without import cycles. For the same reason
this file does not import anything.
"""
