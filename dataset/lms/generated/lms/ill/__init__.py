"""Interlibrary loans: partner libraries, incoming and outgoing requests, late-fee accrual and usage hooks.

``partners`` manages the partner libraries, ``requests`` the incoming requests (the library borrows a book
for a member), ``outgoing`` the outgoing requests (the library lends a copy to a partner), ``accrual`` the
overdue state and late fees, and ``usage`` the figures for the member summary and the activity report.
``models``, ``rules``, ``schemas`` and ``common`` hold the tables, the constants, the API schemas and the
helpers shared by the services.
"""
