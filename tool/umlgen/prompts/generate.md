Write a Python module from the class diagram below. Write it to the file {filename} in this folder; create no other file.

The diagram ({format}):

```
{uml}
```

Rules:

- Every class of the diagram is a class of the module, with the same name. Interfaces and abstract classes become classes (an abstract base class with `abc` where the diagram marks them abstract); an enum becomes an `enum.Enum`.
- Every field of a class is an attribute with the same name, set in `__init__` (or a class attribute for an enum or a constant). Every method has the same name, the parameters the diagram gives, in the same order, and the return type as an annotation.
- Inheritance in the diagram is inheritance in the code. An association, aggregation, composition or dependency between two classes means that one class uses the other: a field, a parameter or a return value of that class.
- Implement every method with plausible, simple behavior that fits the names: no `pass`, no `...`, no `NotImplementedError` except in an abstract method.
- Only the Python standard library. Nothing runs at import time (no input, no output, no files, no network); the module must import cleanly.
- Add no class, public method or public field that the diagram does not have. Private helpers (names starting with `_`) are allowed.
- Type annotations on every parameter and return value; a one-line docstring per class and public method.

When you have finished, write UML_DONE on the last line of your final message.
