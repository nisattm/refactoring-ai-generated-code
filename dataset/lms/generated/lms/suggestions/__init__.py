"""Purchase suggestions: members suggest books for the library and other members support them.

The package is split by task:

* ``service``, ``views`` and ``checks``: suggesting, changing, withdrawing and supporting, the reading side (scores,
  lists, supporters) and the shared validation rules.
* ``review``: librarians approve, reject, merge and change the approval of suggestions.
* ``ordering``: ordering approved suggestions from a supplier and the expiry of old suggestions.
* ``arrival``: reservations for the people behind a suggestion and the arrival of ordered copies.
* ``reports``: the suggestions report.
* ``usage``: light-weight lookups and hooks that other modules call (branches, catalog, members, purchasing).
"""
