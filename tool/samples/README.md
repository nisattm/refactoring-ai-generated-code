# Trial code for the refactoring tool (Week 8)

Trial code outside the LMS, from the Week 8 plan (İlay's part): one file of about 300 lines, one of about 500 lines and a project of 4 modules. Uses:

- Measure the times of test generation, refactoring and the analyzer.
- Try the evaluation screen and the zip mode.
- Fill the demo cache.

| Path | Lines | Content |
| --- | ---: | --- |
| `single/order_pricing.py` | 306 | Online shop order pricing: discounts, coupons, shipping, tax, invoice and receipt text, order text parsing |
| `single/gradebook.py` | 502 | Course gradebook: one large class with weighted scores, late penalties, dropped quiz, letter grades, statistics, curve, CSV import and export |
| `project/clinic/` | 438 (4 modules + `__init__.py`) | Clinic: `models` (66), `scheduling` (139), `billing` (107), `reports` (116) |
| `uml/library.mmd`, `uml/library.puml` | 5 classes | The same library class diagram in Mermaid and in PlantUML, for UML to code (#294); it is the diagram of the screen's sample (`tool/ui/samples/uml-library.json`) |

## How the code is written

- **Smells on purpose, no bugs on purpose.** The weaknesses are in the design, not in the behaviour, so that there is something to refactor and the characterization tests do not pin a bug:
  - long functions and deep nesting;
  - repeated blocks, for example invoice and receipt text, and the two CSV importers;
  - magic numbers;
  - string statuses.
- **The code works.** Every function has well-defined behaviour, and all of them were run once without errors (13 December).
- **Standard library only.** The test and refactoring containers have no network.
- **Deterministic.** No clock, random numbers, files or network, so characterization tests can pin the results.
- **Python 3.10 syntax.** Pynguin supports Python 3.10 (`tool/testgen/README.md`). Every file parses with `ast.parse(..., feature_version=(3, 10))`.

## How the code was made

The code was generated with AI on 13 December and then trimmed in the same session; no line was written by hand.

- **Tool and model:** Claude Code with Claude Opus 5.5, in İlay's session.
- **Instruction:** trial code outside the LMS for the Week 8 tool, in Turkish, in short:
  - one file of 300 lines and one of 500 lines, and a project of 3–5 modules;
  - Python only, standard library only;
  - written badly on purpose (long functions, deep nesting, repetition, magic numbers), so that there is something to refactor;
  - deterministic and testable, so that Pynguin and the stopper can use it.
- **Model's own choices:** the subjects (order pricing, gradebook, clinic), the smells and the import graph of the project.
- **Changes after the first version** (also by the model, on İlay's request):
  - Functions were removed to reach the line counts: `summarize_orders`, the `TOYS20` coupon and the UK shipping branch in `order_pricing.py`, and `honor_roll` in `gradebook.py`.
  - The order-line parser now splits on the last `x`, so that a SKU containing `x` is read correctly.

There is no single prompt to quote: the code came out of a conversation, and the instruction above is its summary.

## Clinic import graph

```
models  <-  scheduling  <-  reports
models  <-  billing     <-  reports
```

`scheduling` and `billing` do not import each other, so the tool can refactor them in parallel. `reports` depends on both. `models` imports nothing from the package. Code in the package imports with the package name (`from clinic.models import ...`), so the project folder (`project/`) is the code root.

## Complexity (radon, 13 December)

Functions with cyclomatic complexity of rank C or worse (CC ≥ 11):

| File | Functions |
| --- | --- |
| `order_pricing.py` | `validate_order` 14, `calculate_shipping` 14, `parse_order_text` 13, `calculate_discount` 11, `apply_coupon` 11 |
| `gradebook.py` | `add_student` 14, `import_students_csv` 12, and 5 methods with 11 |
| `clinic/scheduling.py` | `Schedule.book` 20 |
| `clinic/models.py` | `check_doctor` 12 |
| `clinic/billing.py` | `insurance_share` 11 |

Maintainability index (radon MI):
- `gradebook.py` is 0.00 (rank C).
- `order_pricing.py` is 19.6.
- The clinic modules are 23.6–38.5.

## Generating tests

Examples with `tool/testgen`:

```
sh tool/testgen/generate.sh tool/samples/single order_pricing .work/testgen/order_pricing 60
sh tool/testgen/generate.sh tool/samples/single gradebook .work/testgen/gradebook 60
sh tool/testgen/generate.sh tool/samples/project clinic.scheduling .work/testgen/clinic-scheduling 60
```

These files have not been run through Pynguin yet. Times and coverage come with the measurement of test generation.
