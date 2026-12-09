"""Functional correctness of the runs: the final test results of each run (Week 7 comparison item 3).

    python scripts/functional.py [--runs-csv results/experiments/runs.csv ...] [--start-ref v0-ai-baseline]
        [--mode modules|single-piece|any] [--include ID,...] [--exclude ID,...]
        [--out results/analysis/week7/functional]

The runs are chosen exactly as in ``stats.py`` (same functions): the last row of a run ID, valid runs only
(``valid=true``), started from ``--start-ref``, in ``--mode``, without the runs of ``stats.NOT_MAIN_RUNS`` (sm01b)
unless ``--include`` names them. For each run the final comparison
``<approach>/<run>/final/compare/compare.json`` is read (written by ``compare.py`` at the end of the run, after the full
feedback set, the full held-out set and the two repetitions of the failing cases, D18):

- feedback and held-out cases passing before and after, cases lost or newly passing;
- regressions: a case that passed at the start and fails afterwards; **confirmed** if it fails in both repetitions
  (D18), otherwise unconfirmed; flaky cases excluded by the comparison are counted apart;
- the module and the type (failure, error, ...) of each regression, and the module counts of the run (passed,
  unchanged, skipped) from ``runs.csv``.

**Run of the analysis** (decision of 8 December): each approach is represented by ``stats.analysis_run`` (its first
valid main run); the other runs of an approach give its range. The run of the analysis is marked in the tables.

**Per case type** (Normal, Boundary, Error, Scenario, Characterization, ... from the ``type`` column of the runner's
``tests.csv``): cases, cases passing at the start (``--start-tests``, the test results of the starting measurement) and
at the end of each run (``final/tests/tests.csv``), confirmed regressions and newly passing cases.

Per approach: number of runs, runs without a confirmed regression, confirmed regressions in total and per run (median,
minimum, maximum), regressions in the held-out set, and the success rate (``run_successful``).

Output in ``--out``: ``report.md``, ``runs.csv`` (one row per run), ``regressions.csv`` (one row per regression),
``types.csv`` (one row per run and case type).
Standard library only; nothing is run or measured again.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stats  # noqa: E402  (same run selection as the statistics)

RUN_FIELDS = (
    "run_id", "approach", "repetition", "outcome", "run_successful", "modules_passed", "modules_no_change",
    "modules_skipped", "feedback_before", "feedback_after", "heldout_before", "heldout_after", "baseline_failing",
    "regressions_confirmed", "regressions_unconfirmed", "regressions_feedback", "regressions_heldout",
    "excluded_flaky", "lost_cases", "new_passing", "analysis_run", "compare_file",
)
TYPE_FIELDS = ("run_id", "approach", "analysis_run", "type", "cases", "passed_start", "passed_end",
               "regressions_confirmed", "new_passing")
TYPE_ORDER = ("Normal", "Boundary", "Error", "Scenario", "Property", "Characterization")
START_TESTS = "results/baseline/final/v0-ai-baseline-ct/tests.csv"
REGRESSION_FIELDS = ("run_id", "approach", "set", "case", "module", "type", "before", "after", "repeat_results",
                     "confirmed")


def read_tests(path: Path) -> dict[str, dict]:
    """case ID -> row of a runner ``tests.csv`` (case, module, table, type, set, result); empty if missing."""
    try:
        with path.open(encoding="utf-8") as handle:
            return {r["case"]: r for r in csv.DictReader(handle)}
    except OSError:
        return {}


def type_order(types) -> list[str]:
    known = [t for t in TYPE_ORDER if t in types]
    return known + sorted(t for t in types if t not in TYPE_ORDER)


def type_rows(run: dict, repo: Path, row: dict, start: dict[str, dict], regressions: list[dict]) -> list[dict]:
    """One row per case type of a run: cases, passing at the start and at the end, regressions, newly passing."""
    end = read_tests(stats.run_folder(row, repo) / "final" / "tests" / "tests.csv")
    if not end:
        return []
    confirmed = [g for g in regressions if g["run_id"] == run["run_id"] and g["confirmed"] == "true"]
    rows = []
    for kind in type_order({r["type"] for r in end.values()}):
        cases = [c for c, r in end.items() if r["type"] == kind]
        rows.append({
            "run_id": run["run_id"], "approach": run["approach"], "analysis_run": run["analysis_run"], "type": kind,
            "cases": len(cases),
            "passed_start": sum(1 for c in cases if start.get(c, {}).get("result") == "passed"),
            "passed_end": sum(1 for c in cases if end[c]["result"] == "passed"),
            "regressions_confirmed": sum(1 for g in confirmed if g["type"] == kind),
            "new_passing": sum(1 for c in cases if end[c]["result"] == "passed"
                               and start.get(c, {}).get("result") not in (None, "passed")),
        })
    return rows


def compare_file(row: dict, repo: Path) -> Path:
    return stats.run_folder(row, repo) / "final" / "compare" / "compare.json"


def run_summary(row: dict, repo: Path) -> tuple[dict, list[dict]]:
    """The functional row of one run and its regressions."""
    path = compare_file(row, repo)
    out = {field: row.get(field, "") for field in ("run_id", "approach", "repetition", "outcome", "run_successful",
                                                    "modules_passed", "modules_no_change", "modules_skipped")}
    try:
        tests = json.loads(path.read_text(encoding="utf-8"))["tests"]
    except (OSError, ValueError, KeyError):
        out["compare_file"] = "missing"
        return out, []
    out["compare_file"] = str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path)
    sets = tests.get("sets", {})
    feedback, heldout = sets.get("feedback", {}), sets.get("heldout", {})
    out.update({
        "feedback_before": feedback.get("before_passed", ""),
        "feedback_after": feedback.get("after_passed", ""),
        "heldout_before": heldout.get("before_passed", ""),
        "heldout_after": heldout.get("after_passed", ""),
        "baseline_failing": sum(s.get("baseline_failing", 0) for s in sets.values()),
        "regressions_confirmed": tests.get("regressions_confirmed", 0),
        "regressions_unconfirmed": tests.get("regressions_unconfirmed", 0),
        "regressions_feedback": feedback.get("regressions", 0),
        "regressions_heldout": heldout.get("regressions", 0),
        "excluded_flaky": len(tests.get("excluded_flaky", [])),
        "lost_cases": len(tests.get("lost_cases", [])),
        "new_passing": len(tests.get("new_passing", [])),
    })
    regressions = [{
        "run_id": row["run_id"], "approach": row["approach"], "set": r.get("set", ""), "case": r.get("case", ""),
        "module": r.get("module", ""), "type": r.get("type", ""), "before": r.get("before", ""),
        "after": r.get("after", ""), "repeat_results": "/".join(r.get("repeat_results", [])),
        "confirmed": str(bool(r.get("confirmed"))).lower(),
    } for r in tests.get("regressions", [])]
    return out, regressions


def approach_summary(runs: list[dict]) -> dict:
    measured = [r for r in runs if r.get("compare_file") != "missing"]
    confirmed = [int(r["regressions_confirmed"]) for r in measured]
    return {
        "runs": len(runs),
        "measured": len(measured),
        "without_regression": sum(1 for c in confirmed if c == 0),
        "confirmed_total": sum(confirmed),
        "confirmed_median": statistics.median(confirmed) if confirmed else None,
        "confirmed_min": min(confirmed) if confirmed else None,
        "confirmed_max": max(confirmed) if confirmed else None,
        "heldout_total": sum(int(r["regressions_heldout"]) for r in measured),
        "successful": sum(1 for r in runs if (r.get("run_successful") or "").lower() == "true"),
    }


def fmt(value) -> str:
    if value is None or value == "":
        return "–"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def types_section(runs: list[dict], types: list[dict]) -> list[str]:
    analysis = [r for r in runs if r["analysis_run"] == "true"]
    if not types or not analysis:
        return []
    by = {(t["run_id"], t["type"]): t for t in types}
    kinds = type_order({t["type"] for t in types})
    single_others = [r["run_id"] for r in runs if r["approach"] == "single" and r["analysis_run"] != "true"]
    head = "| Type | Cases | Start | " + " | ".join(f"{r['run_id']} ({r['approach']})" for r in analysis)
    head += " | Single range |" if single_others else " |"
    lines = ["## Per case type", "",
             "Cases passing at the start and at the end of each run of the analysis, by case type (`type` in "
             "`tests.csv`); in brackets the confirmed regressions of that type. Single range: passing cases over all "
             "Single runs (minimum–maximum)." if single_others else
             "Cases passing at the start and at the end of each run of the analysis, by case type (`type` in "
             "`tests.csv`); in brackets the confirmed regressions of that type.", "", head,
             "| --- | ---: | ---: | " + " | ".join("---:" for _ in analysis) + (" | ---: |" if single_others else " |")]
    for kind in kinds:
        first = next((by[(r["run_id"], kind)] for r in analysis if (r["run_id"], kind) in by), None)
        if first is None:
            continue
        cells = []
        for r in analysis:
            t = by.get((r["run_id"], kind))
            cells.append("–" if t is None else f"{t['passed_end']}" + (f" ({t['regressions_confirmed']})"
                                                                       if t["regressions_confirmed"] else ""))
        line = f"| {kind} | {first['cases']} | {first['passed_start']} | " + " | ".join(cells)
        if single_others:
            values = [by[(rid, kind)]["passed_end"] for rid in [*single_others,
                      *[r["run_id"] for r in analysis if r["approach"] == "single"]] if (rid, kind) in by]
            line += f" | {min(values)}–{max(values)} |" if values else " | – |"
        else:
            line += " |"
        lines.append(line)
    lines.append("")
    return lines


def report(runs: list[dict], regressions: list[dict], left_out: list[tuple[str, str]], settings: dict,
           types: list[dict] | None = None) -> str:
    lines = ["# Functional correctness of the runs", "",
             "Final test results of each run (Week 7 comparison item 3), from `final/compare/compare.json`. "
             "A regression is a case that passed at the start and fails at the end; it is **confirmed** if it also "
             "fails in both repetitions (D18). Generated by `scripts/functional.py`; do not edit by hand.", "",
             f"Selection: start `{settings['start_ref'] or 'any'}`, mode `{settings['mode']}`, valid runs only"
             + (f"; excluded: {', '.join(sorted(settings['exclude']))}" if settings["exclude"] else "") + ".", "",
             "## Per approach", "",
             "| Approach | Runs | Without confirmed regression | Confirmed regressions (total) | Per run: median (min–max) "
             "| Of these in held-out | Successful runs |",
             "| --- | ---: | ---: | ---: | --- | ---: | ---: |"]
    for approach in stats.APPROACHES:
        group = [r for r in runs if r["approach"] == approach]
        if not group:
            lines.append(f"| {approach} | 0 | – | – | – | – | – |")
            continue
        s = approach_summary(group)
        lines.append(f"| {approach} | {s['runs']} | {s['without_regression']} of {s['measured']} | "
                     f"{s['confirmed_total']} | {fmt(s['confirmed_median'])} ({fmt(s['confirmed_min'])}–"
                     f"{fmt(s['confirmed_max'])}) | {s['heldout_total']} | {s['successful']} of {s['runs']} |")
    lines += [""] + types_section(runs, types or []) + ["## Per run", "",
              "| Run | Approach | Outcome | Modules passed / unchanged / skipped | Feedback before → after | "
              "Held-out before → after | Confirmed | Unconfirmed | Flaky excluded |",
              "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |"]
    for r in runs:
        if r.get("compare_file") == "missing":
            lines.append(f"| {r['run_id']} | {r['approach']} | {r['outcome']} | – | no final comparison | – | – | – | – |")
            continue
        name = f"**{r['run_id']}** (analysis)" if r.get("analysis_run") == "true" else r["run_id"]
        lines.append(f"| {name} | {r['approach']} | {r['outcome']} | {fmt(r['modules_passed'])} / "
                     f"{fmt(r['modules_no_change'])} / {fmt(r['modules_skipped'])} | {r['feedback_before']} → "
                     f"{r['feedback_after']} | {r['heldout_before']} → {r['heldout_after']} | "
                     f"{r['regressions_confirmed']} | {r['regressions_unconfirmed']} | {r['excluded_flaky']} |")
    lines += ["", "## Regressions", ""]
    if regressions:
        lines += ["| Run | Set | Case | Module | Type | Repetitions | Confirmed |", "| --- | --- | --- | --- | --- | --- | --- |"]
        lines += [f"| {g['run_id']} | {g['set']} | {g['case']} | {g['module']} | {g['type']} | {g['repeat_results']} "
                  f"| {g['confirmed']} |" for g in regressions]
    else:
        lines.append("None.")
    lines += ["", "Cases that already failed at the start (`baseline_failing`, e.g. T-INV-20-a) are not regressions.", ""]
    if left_out:
        lines += ["## Rows left out", "", "| Run | Reason |", "| --- | --- |"]
        lines += [f"| {rid} | {why} |" for rid, why in left_out]
        lines.append("")
    return "\n".join(lines)


def write_csv(path: Path, fields: tuple[str, ...], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({f: row.get(f, "") for f in fields} for row in rows)


def split(text: str) -> set[str]:
    return {part.strip() for part in text.split(",") if part.strip()}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs-csv", type=Path, action="append", help="runs.csv (repeatable)")
    parser.add_argument("--start-ref", default="v0-ai-baseline", help="only runs from this start ('' for any)")
    parser.add_argument("--mode", default="modules", choices=("modules", "single-piece", "any"))
    parser.add_argument("--include", default="", help="comma-separated run IDs to use (default: all)")
    parser.add_argument("--exclude", default="", help="comma-separated run IDs to leave out")
    parser.add_argument("--start-tests", type=Path, default=REPO / START_TESTS,
                        help="tests.csv of the starting measurement (cases passing at the start)")
    parser.add_argument("--out", type=Path, default=REPO / "results" / "analysis" / "week7" / "functional")
    args = parser.parse_args(argv)
    paths = args.runs_csv or [REPO / "results" / "experiments" / "runs.csv"]
    used, left_out = stats.select(stats.read_rows(paths), REPO, args.start_ref, args.mode, split(args.include),
                                  split(args.exclude))
    order = {a: i for i, a in enumerate(stats.APPROACHES)}
    used.sort(key=lambda r: (order.get(r["approach"], 99), r["run_id"]))
    chosen = {a: stats.analysis_run([r for r in used if r["approach"] == a]) for a in stats.APPROACHES}
    chosen_ids = {r["run_id"] for r in chosen.values() if r}
    runs, regressions = [], []
    for row in used:
        summary, found = run_summary(row, REPO)
        summary["analysis_run"] = str(row["run_id"] in chosen_ids).lower()
        runs.append(summary)
        regressions.extend(found)
    start = read_tests(args.start_tests)
    types = [t for row, run in zip(used, runs) for t in type_rows(run, REPO, row, start, regressions)]
    args.out.mkdir(parents=True, exist_ok=True)
    settings = {"start_ref": args.start_ref, "mode": args.mode, "exclude": split(args.exclude)}
    (args.out / "report.md").write_text(report(runs, regressions, left_out, settings, types), encoding="utf-8")
    write_csv(args.out / "runs.csv", RUN_FIELDS, runs)
    write_csv(args.out / "regressions.csv", REGRESSION_FIELDS, regressions)
    write_csv(args.out / "types.csv", TYPE_FIELDS, types)
    print(f"{len(runs)} runs, {len(regressions)} regressions -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
