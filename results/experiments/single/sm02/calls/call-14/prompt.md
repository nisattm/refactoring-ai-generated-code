This folder contains the Python package lms/ of a Library Management System, its requirements.txt and INTERFACE.md. INTERFACE.md specifies the purpose of the system, its technical constraints, its common rules and its fixed service interface.

Refactor one module of the system: Member cards and building access (lms/access/). Analyze the code of this module and refactor it. Change only files of this module; changes to other files are undone.

Do not change the externally visible behavior of the code (REST API and the fixed service interface); only improve its structure. Do not modify tests.

The REST API includes its OpenAPI schema, and that schema must stay exactly the same: the names of the route functions and of the models, the types, defaults and constraints of the fields (also whether a field accepts null), and the docstrings of models and routes, of which none may be added, changed or removed. These names and docstrings appear in the schema; an alias does not keep a model's old name there, and a model name used in two files also carries the path of its file. Make no change that would alter the schema.

When you have finished, write REFACTORING_DONE on the last line of your final message.
