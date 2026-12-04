"""API layer: FastAPI routers, error handlers and the application factory.

Layout of the package:

* ``app``: ``create_app`` builds the application (database, state, routers, optional web UI).
* ``errors``: the exception handlers that produce the common error body.
* ``common``: helpers shared by the routers (clock access, ownership checks, date parameters,
  lookups, pagination helpers).
* one module per resource family (``members``, ``catalog``, ``loans``, ...), each exporting a
  ``router`` that ``app`` includes.
"""
