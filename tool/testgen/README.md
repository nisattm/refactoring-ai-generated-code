# Test generation (Week 8)

Automatic characterization tests for the refactoring tool (plan of 9 December, Şevval's part): Pynguin first, Claude for what Pynguin does not cover.

## Stage 0: does Pynguin work?

Pynguin supports Python 3.10 (3.11–3.14 experimental), so it runs in its own image, not in `refactoring-env` (Python 3.14).

Build once (needs internet):

```
docker build -t refactoring-pynguin tool/testgen
```

Generate tests for a module, without network, read-only code, 60 s search:

```
sh tool/testgen/run_pynguin.sh tool/testgen/samples inventory .work/testgen/inventory 60
```

The output folder gets the generated tests (`test_<module>.py`), Pynguin's log (`pynguin.log`, `pynguin.out`), `info.txt` (exit codes and seconds) and `stable/` (see below).

`samples/inventory.py` is a small standard-library module for the first try; İlay's trial code (300 and 500 lines) comes next.

## Stable tests (`stabilize.py`)

The generated tests are only used by the stopper after `stabilize.py` (called by `run_pynguin.sh`):

1. Assertions on internal details are removed, because a refactoring may change them without changing the behaviour: the qualified type name (`__module__`, `__qualname__`), private attributes (`x._name`) and attributes read on a class (`module_0.Item.quantity`).
2. The tests are run twice on the original code; a test that fails in either run is dropped (unstable, or wrong on the original).
3. The kept tests are run once more with coverage.

Result in `stable/`: `test_<module>.py` and `summary.json` (tests generated and kept, dropped tests, assertions kept and removed by reason, line coverage).

Tests of the script:

```
docker run --rm --network none -v "$PWD/tool/testgen:/tool:ro" -w /tmp refactoring-pynguin python -m pytest /tool/tests -q -p no:cacheprovider
```

## Stage 0 result (10 December)

Pynguin 0.45.0 works in its own image (Python 3.10), without network and with read-only code.

| | `samples/inventory.py` (111 lines) |
| --- | --- |
| Generation time | 65 s (60 s search + about 5 s start and assertions) |
| Generated tests | 30 tests, 221 assertions |
| On the original code | all pass (24 passed, 6 xfailed) |
| Line coverage | 97 % (84 of 87 statements) |

Notes for the next steps:

- The 6 `xfail(strict=True)` tests are calls that raise an exception (for example a wrong argument type); they check that some exception is raised, not which one.
- Some assertions depend on internal details (the exact `history` list, the qualified class name, `Item.quantity` on the class). A refactoring could break them without changing the behaviour, so such assertions are filtered by `stabilize.py` (above).
- Still open in stage 0: code that only runs on Python 3.11+ (Pynguin on 3.10 cannot import it; then only Claude's tests), and the times on İlay's 300 and 500 line files.
