"""Module 11, branches and transfers (section 17).

Branches (LIB-BR-01 to LIB-BR-04) are created, listed and updated in ``service``. A copy moves between
branches by a transfer (LIB-BR-05 to LIB-BR-09): ``service.start_transfer`` starts one, and ``transfers``
holds relocation, the arrival of due transfers and the transfer list. ``models`` has the ORM models and the
transfer reason and status constants, and ``schemas`` the request and response schemas.
"""
