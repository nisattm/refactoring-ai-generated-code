"""Module 11: branches and transfers of copies between them (section 17).

* ``models.py``: the ``Branch`` and ``Transfer`` tables and the transfer status and reason constants.
* ``schemas.py``: request and response schemas.
* ``service.py``: branch management (LIB-BR-01 to LIB-BR-04), the lookup helpers used by other
  modules and ``start_transfer`` (LIB-BR-05).
* ``transfers.py``: relocation, arrival of due transfers and the transfer list query
  (LIB-BR-06 to LIB-BR-09).
"""
