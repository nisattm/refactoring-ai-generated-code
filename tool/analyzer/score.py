"""Problem score, version 1 (docs/tool-api.md, section 7): a simple, explainable sum that ranks functions and modules.

    function score = cc + cognitive / 2 + 3 x (smells of the function) + (duplicated lines in the function) / 5
    module score   = sum of max(0, function score - 5) + (duplicated lines outside functions) / 5
                     + 3 x (smells outside functions)

``5`` is the score of a simple, acceptable function (CC about 3, cognitive about 4), so clean code adds nothing to a
module. Every duplicated line and every smell is counted once: a line or smell inside a function belongs to the
innermost function that contains it, the rest to the module. The parts are returned next to the score, so the screen
can answer "why this function?".
"""

from __future__ import annotations

VERSION = 1
COGNITIVE_WEIGHT = 0.5
SMELL_WEIGHT = 3
DUPLICATION_DIVISOR = 5
BASELINE = 5
SUGGESTED = 3                # docs/tool-api.md, 3.1: the 3 modules with the highest problem score
SELECTED_MAX_LINES = 3_000   # docs/tool-api.md, section 8: the selected modules of one job together


def _r(value: float) -> float | int:
    value = round(value, 2)
    return int(value) if value == int(value) else value


def function_score(cc: int | None, cognitive: int | None, smells: int, duplicated_lines: int) -> tuple[float, dict]:
    """Score of one function and its parts ``{cc, cognitive, smells, duplication}``; a missing value counts 0."""
    parts = {
        "cc": cc or 0,
        "cognitive": (cognitive or 0) * COGNITIVE_WEIGHT,
        "smells": SMELL_WEIGHT * smells,
        "duplication": duplicated_lines / DUPLICATION_DIVISOR,
    }
    return _r(sum(parts.values())), {k: _r(v) for k, v in parts.items()}


def module_score(function_scores: list[float], duplicated_lines: int, smells: int) -> tuple[float, dict]:
    """Score of one module and its parts ``{functions, duplication, module_smells}``.

    ``duplicated_lines`` and ``smells`` are the ones outside every function.
    """
    parts = {
        "functions": sum(max(0.0, s - BASELINE) for s in function_scores),
        "duplication": duplicated_lines / DUPLICATION_DIVISOR,
        "module_smells": SMELL_WEIGHT * smells,
    }
    return _r(sum(parts.values())), {k: _r(v) for k, v in parts.items()}


def suggest(modules: list[dict], max_lines: int = SELECTED_MAX_LINES, count: int = SUGGESTED) -> list[str]:
    """Names of the modules with the highest problem score (above 0), at most ``count``, whose lines together stay
    within ``max_lines`` (the limit of one job, docs/tool-api.md section 8); a module that does not fit is passed
    over for the next one, as in the service's stand-in (tool/server/intake.py)."""
    chosen, lines = [], 0
    for m in sorted(modules, key=lambda m: (-(m.get("problem_score") or 0), m.get("path") or m["name"])):
        if (m.get("problem_score") or 0) <= 0 or len(chosen) == count:
            break
        if lines + (m.get("lines") or 0) <= max_lines:
            chosen.append(m["name"])
            lines += m.get("lines") or 0
    return chosen
