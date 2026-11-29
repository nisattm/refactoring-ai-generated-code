"""Module mode (Week 7, decisions K1-K11 of 29 November): which modules there are, in which order they are refactored,
and which feedback tests the stopper runs after each module.

Everything is read from the starting measurement (``--baseline``) and the tests folder, so the same rules hold for
the three approaches:

- modules: ``modules.csv`` (only modules with status ``generated``), their files from ``files.csv``;
- dependencies: the ``module_edge`` rows of ``architecture.csv`` (``source`` imports ``target``);
- order: the module that the fewest other modules import comes first (a change there can break the fewest tests),
  ties by module number; so the API layer (imported by one module) is early and Core (imported by 28) is last;
- stopper tests (K3, K9): the feedback tests of the module itself and of every module that imports it; a module
  without own feedback tests uses its characterization tests, and without those the full feedback set. The API layer
  is reached by every HTTP test, so it always gets the full set. The end-to-end scenarios go with modules 1-14.
  A mapping file (``--module-tests``, Şevval Sıla) can set the tests of any module; which source was used is recorded.

The stopper compares only the selected cases: ``filter_tests_csv`` writes the starting results of exactly those test
files, so cases that were not run are not counted as lost (compare.py counts a missing case as a regression).
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import run_tests  # noqa: E402  (TABLE_MODULES, CHAR_PREFIX)

FULL_SET_MODULES = {14}               # API layer: every HTTP test goes through it
E2E_MODULES = range(1, 15)            # the e2e scenarios run across modules 1-14 (as scripts/analyzer/baseline.py)
TEST_COMMAND = "python /engine/experiments/feedback_tests.py"


def _rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


FALLBACK_FILES = HERE.parent / "results" / "baseline" / "final" / "v0-ai-baseline" / "files.csv"


def files_csv(baseline: Path) -> Path:
    """``files.csv`` of the baseline; the detail CSVs of ``results/baseline/trial/`` are not committed, so a trial
    baseline without it takes the module paths of the full code's measurement (the packages of a module are the same
    in the pilot code and the full code; a path that a module does not have yet is simply never changed)."""
    own = baseline / "files.csv"
    return own if own.is_file() else FALLBACK_FILES


def load_modules(baseline: Path) -> list[dict]:
    """Every generated module: number, name, level and the paths in lms/ that belong to it (a package folder, or a
    single file such as ``lms/__init__.py`` of Core)."""
    files: dict[int, set[str]] = {}
    for row in _rows(files_csv(baseline)):
        no = int(row["module_no"]) if str(row.get("module_no", "")).isdigit() else None
        if no is None:
            continue
        parts = row["path"].split("/")
        files.setdefault(no, set()).add(f"lms/{parts[0]}/" if len(parts) > 1 else f"lms/{row['path']}")
    modules = []
    for row in _rows(baseline / "modules.csv"):
        if row.get("status", "generated") != "generated" or not str(row.get("module_no", "")).isdigit():
            continue
        no = int(row["module_no"])
        modules.append({"no": no, "name": row["module_name"], "level": row.get("level", ""),
                        "paths": sorted(files.get(no, set()))})
    return sorted(modules, key=lambda m: m["no"])


def import_edges(baseline: Path) -> dict[int, set[int]]:
    """Module -> the modules it imports (``module_edge`` rows of architecture.csv; self-edges dropped)."""
    edges: dict[int, set[int]] = {}
    path = baseline / "architecture.csv"
    if not path.is_file():
        return edges
    for row in _rows(path):
        if row.get("kind") == "module_edge" and row["source"].isdigit() and row["target"].isdigit():
            source, target = int(row["source"]), int(row["target"])
            if source != target:
                edges.setdefault(source, set()).add(target)
    return edges


def dependents(edges: dict[int, set[int]]) -> dict[int, set[int]]:
    """Module -> the modules that import it."""
    out: dict[int, set[int]] = {}
    for source, targets in edges.items():
        for target in targets:
            out.setdefault(target, set()).add(source)
    return out


def processing_order(modules: list[dict], edges: dict[int, set[int]]) -> list[int]:
    """Fewest dependents first, then module number (Week 7 open question, Fatima: decided 29 November)."""
    deps = dependents(edges)
    return [m["no"] for m in sorted(modules, key=lambda m: (len(deps.get(m["no"], ())), m["no"]))]


def own_stems(tests: Path, no: int) -> tuple[list[str], list[str]]:
    """(feedback test files, characterization test files) of module ``no`` (stems, as in run_tests.TABLE_MODULES)."""
    feedback, char = [], []
    for stem, module in sorted(run_tests.TABLE_MODULES.items()):
        if module != str(no) or not (tests / "feedback" / f"test_{stem}.py").is_file():
            continue
        feedback.append(stem)
        if (tests / "feedback" / f"test_{run_tests.CHAR_PREFIX}{stem}.py").is_file():
            char.append(f"{run_tests.CHAR_PREFIX}{stem}")
    return feedback, char


def stopper_tests(tests: Path, no: int, deps: dict[int, set[int]], mapping: dict | None = None) -> dict:
    """The test files the stopper runs after module ``no`` (K3, K9): ``stems`` (None = the full feedback set),
    ``source`` (``mapping`` · ``feedback`` · ``characterization`` · ``full``) and ``modules`` (whose tests are in)."""
    entry = (mapping or {}).get(str(no))
    if entry:
        return {"stems": entry.get("stems"), "source": "mapping", "note": entry.get("source", ""), "modules": [no]}
    if no in FULL_SET_MODULES:
        return {"stems": None, "source": "full", "modules": [], "note": "API layer: every HTTP test goes through it"}
    feedback, char = own_stems(tests, no)
    if not feedback and not char:
        return {"stems": None, "source": "full", "modules": [], "note": "no own feedback or characterization tests"}
    source = "feedback" if feedback else "characterization"
    stems, modules = set(feedback) | set(char), [no]
    for other in sorted(deps.get(no, ())):
        f, c = own_stems(tests, other)
        if f or c:
            stems |= set(f) | set(c)
            modules.append(other)
    if any(m in E2E_MODULES for m in modules) and (tests / "feedback" / "test_e2e.py").is_file():
        stems.add("e2e")
    return {"stems": sorted(stems), "source": source, "modules": modules, "note": ""}


def filter_tests_csv(src: Path, dest: Path, stems: list[str] | None) -> int:
    """The starting results of the selected feedback test files only (all feedback cases when ``stems`` is None).
    Returns the number of cases."""
    rows = [r for r in _rows(src) if r["set"] == "feedback" and (stems is None or r["table"] in stems)]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(run_tests.CSV_COLUMNS))
        writer.writeheader()
        writer.writerows({k: r.get(k, "") for k in run_tests.CSV_COLUMNS} for r in rows)
    return len(rows)


def read_mapping(path: str | None) -> dict | None:
    """``--module-tests`` file: ``{"<module no>": {"stems": [...], "source": "why"}}`` (Şevval Sıla, K9)."""
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None
