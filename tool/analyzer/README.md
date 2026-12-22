# Tool analyzer – fast evaluation of any Python code

Fills the analyzer's part of the tool's `Submission` ([`docs/tool-api.md`](../../docs/tool-api.md), 3.1): metrics, smells with names, problem scores, hotspots, suggested modules and the imports between modules.

```sh
# in the refactoring-env image (Radon, complexipy, Ruff, jscpd)
docker run --rm --network none -v "$PWD:/repo:ro" -w /tmp refactoring-env \
    python /repo/tool/analyzer/evaluate.py /repo/tool/samples/project
```

The argument is a `.py` file or a folder; the JSON goes to standard output (or `--out file.json`). Exit code 0, or 4 if a tool failed (the result's `failures` says which; the metrics that depend on it are `null`).

| Option | |
|---|---|
| `--max-lines N` | the suggested modules together stay within N lines (default 3,000, the limit of one job) |
| `--keep-package-name` | a folder that is itself a package keeps its name (`lms/core/db.py`, module `lms.core.db`), so that its own absolute imports are found; used for the LMS check below |

Paths and module names start at the given folder, as in the engine (`tool/refactor/codemap.py`): `clinic/billing.py` is the module `clinic.billing`, a single file is the module named after it. `__init__.py` files are measured (they count in the project's metrics) but are not modules the engine refactors, so they are never suggested and never a hotspot. Test files, hidden folders and virtual environments are left out; a file that does not parse is left out too (`files_unparsable`), so that one broken file does not leave the whole project without metrics (the service reports it as a problem).

## What it measures

It runs the measuring parts of the study's analyzer (`scripts/analyzer`, [ADR 003](../../docs/decisions/003-analyzer-and-success-rule.md)) unchanged: the AST scan, Radon, complexipy, Ruff and jscpd, the same rules and thresholds, and "a smell is counted once per S-ID, file and unit". On the whole LMS (`--keep-package-name`) it gives the same five primary metrics and the same 360 smells as the frozen baseline measurement (`results/baseline/final/v0-ai-baseline`; checked 13 December).

What is LMS-specific is left out:

| Analyzer (experiments) | Tool |
|---|---|
| LMS module mapping (`modules.csv`) | every file is a module, named by its import path (`clinic/billing.py` → `clinic.billing`) |
| S22: imports outside the LIB-TECH-02 list | not counted; an import that cannot run is the service's `unsupported_import` problem |
| S03 route handlers reported separately | no split |
| S10 from Pylint R1702 (24 s on the LMS) | from the AST, counted as Pylint 4 counts it (`pylint_nesting`): same result on 2,827 random functions |
| PyExamine, Vulture, LIB-TECH static cases | not run |
| test files left out (D1) | also hidden folders and virtual environments |

So the tool's `smell_count` is not the experiments' smell count.

## Problem score

`score.py`, version 1 (`docs/tool-api.md`, section 7):

```
function score = cc + cognitive / 2 + 3 × smells of the function + duplicated lines in the function / 5
module score   = Σ max(0, function score − 5) + duplicated lines outside functions / 5 + 3 × smells outside functions
```

`hotspots`: the 5 functions with the highest score above 5. `suggested_modules`: the 3 modules with the highest score above 0 whose lines together stay within 3,000 (a module that does not fit is passed over for the next one; `score.suggest`); a single file is always its own suggested module.

On the trial code the clinic modules come out as scheduling (70) > billing (41) > reports (35) > models (25), and the order does not change with other coefficients (cognitive × 1, smells × 1 or × 5, duplication ÷ 2, baseline 0 or 10). The trial code has no duplication across the clinic, so the duplication weight is not tested there.

## Smell names

`names.py`: `name` in English (API, the model's findings, documents; as in `docs/smell-catalog.md`, but S01 is "Long function"), `name_tr` for the Turkish screens.

## Structure, before and after, UML

Three files that need only the standard library, so the engine and the service can import them without the image. None of them runs the code or asks an LLM.

| File | Gives | Issue |
|---|---|---|
| `structure.py` | `extract(files)`: modules, classes, relations, imports, cycles; `mermaid(architecture)`; `diff(before, after)` | #292 |
| `compare.py` | `compare(before, after)` of two `evaluation.json`: every function before and after, most improved, distribution, smells by type, the architecture's `diff` | #293 |
| `uml.py` | `parse(text)`: a Mermaid or PlantUML class diagram; `conformance(diagram, code)`: score 0–100 | #294 |

```sh
python tool/analyzer/structure.py tool/samples/project --mermaid
python tool/analyzer/compare.py <job>/measure-before/evaluation.json <job>/measure-after/evaluation.json
python tool/analyzer/uml.py tool/samples/uml/library.mmd library.py
```

The formats are in `docs/tool-api.md`: 3.4.1 (`architecture`), 3.4.2 (`comparison`), 2.3 (`conformance`). `evaluate.py` writes `architecture` into every evaluation, so `Submission.architecture` is filled and the engine's two measurements already hold what `compare` needs.

Checked on 22 December: on the LMS the structure has the 484 classes and the one import cycle of the baseline measurement; for the final code of the Week 7 Multi-Agent run (`exp/multiagent/mm03/final`) the comparison shows the changes of the Week 7 summary. The Mermaid text of the trial code was read by Mermaid's own parser without an error.

Limits:

- Names are followed through imports, not through values: `x = make(); x.run()` is no call of `run`, and a class that is only created through a factory is no relation.
- A diagram is compared by class name. If the code has two classes of the same name in different modules, the first one counts.
- `split` is a rule, not a proof: it goes by who calls the new functions and whether the old one is shorter.

## In the service

One function for the service (`tool/server/app.py` calls it for a pasted or uploaded file and for a zip):

```python
from tool.analyzer import run
submission = run.merge(submission, code, mode="auto", max_lines=3000)   # code: the .py file or the zip's folder
```

The service's module list stays the reference (names, paths, lines, imports, `supported`); the evaluation adds `metrics`, `smells`, `smell_counts`, `sloc`, `problem_score` and `problem_score_parts` to the modules of the same name, the project's `metrics`, `sloc` and `smell_counts`, the `hotspots` of supported modules, and the `suggested_modules`. `TOOL_ANALYZER` chooses how it runs:

| `TOOL_ANALYZER` | |
|---|---|
| `auto` (default) | `local` when the tools are installed, else `docker` when Docker is, else `none`; on a Windows computer with Docker Desktop: `docker` |
| `docker` | in the `refactoring-env` image (`TOOL_IMAGE`), no network, read-only; about 3 s for one file and for the 4-module clinic zip, start of the container included (13–14 December) |
| `local` | in the service's own process; for the service inside the image |
| `none` | nothing is filled (the service's tests, `tool/server/tests/conftest.py`) |

A failed evaluation does not fail the submission: the fields stay as they were and `evaluation_error` says why.

## Tests

```sh
docker run --rm -v "$PWD:/work:ro" -w /work refactoring-env python -m pytest tool/analyzer/tests -q -p no:cacheprovider
```

Without the image's tools, the tests that run the whole evaluation are skipped. The service tests with the analyzer (`test_service_fills_*`) also need FastAPI, which the image has.
