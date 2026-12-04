"""Module 2: Identity and access (section 6).

Public pieces:

- ``models``: ``User`` and ``AuthSession``, the role constants, ``new_user`` and ``normalize_email``.
- ``passwords``: password policy, hashing and verification.
- ``tokens``: digest of session tokens.
- ``deps``: FastAPI dependencies for authentication and role checks (``CurrentPrincipal``, ``AdminOnly``, ``StaffOnly``).
- ``service``: login, sessions and user management.
- ``schemas``: request and response models.
- ``bootstrap``: creation of the bootstrap administrator.
"""
