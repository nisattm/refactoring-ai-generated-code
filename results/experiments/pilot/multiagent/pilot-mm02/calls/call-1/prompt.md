This folder contains the Python package lms/ of a Library Management System, its requirements.txt and INTERFACE.md. INTERFACE.md specifies the purpose of the system, its technical constraints, its common rules and its fixed service interface.

You are the analyzer. The code in lms/ will be refactored later, one module at a time. Whoever refactors a module gets only your section for that module. Analyze the code in lms/ and write, for each module below, a list of the places that should be refactored. Do not change any file.

The refactoring must follow this rule: "Do not change the externally visible behavior of the code (REST API and the fixed service interface); only improve its structure. Do not modify tests."

The REST API includes its OpenAPI schema, and that schema must stay exactly the same: the names of the route functions and of the models, the types, defaults and constraints of the fields (also whether a field accepts null), and the docstrings of models and routes, of which none may be added, changed or removed. These names and docstrings appear in the schema; an alias does not keep a model's old name there, and a model name used in two files also carries the path of its file. List no change that would alter the schema.

The modules, each with its files:

- Identity and access: lms/auth/
- Members: lms/members/
- Catalog: lms/catalog/
- Branches and transfers: lms/branches/
- Purchasing: lms/purchasing/
- API layer: lms/api/

Write one section for every module of this list, in this order, and no section for any other module. A section has exactly this form:

## MODULE: <module name as in the list>
- <file> | <function or class> | <what should change> | <why>
## END MODULE: <module name as in the list>

Write one line per place. Every file in a section is a file of that module, and the change must be possible by editing only the files of that module. If you have nothing to list for a module, write NONE as the only line between its two headings.

Write the section of a module as soon as you have analyzed that module, before you go on to the next one. Do not use these two headings for anything else.
