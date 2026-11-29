"""Week 7: the failure analysis table of a module mode run (decision K2): one row per failed stopper attempt, for the
modules that needed a retry or were skipped.

    python scripts/module_failures.py <run folder> [--out <file.md>]

Everything but the comment comes from the run's ``run.json``. "Worsened metrics" compares the attempt with the code the
module started from (the last module that passed, else the starting code) with the thresholds of ``compare.py``; the
``before`` values stored with an attempt are always those of the starting code. The error message comes from the
``feedback.txt`` that the stopper writes into the folder of a failed attempt (``modules/mNN/aK/``, committed with the
run): the failing tests with their messages (W2), else the measurement problems. Only reads; no Docker, no Claude, no
network. Standard library only.
Exit codes: 0 done, 2 no module mode run in the folder.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "scripts"), str(REPO / "experiments")]

import compare  # noqa: E402
import feedback  # noqa: E402  (the header line of the W2 text)

COLUMNS = ("Module", "Attempt", "Module result", "Error type", "Failing tests", "Error message", "API change",
           "Worsened metrics", "Diff lines", "Multi-Agent: returns / Reviewer / reads outside", "Comment")
RESULTS = {"passed": "passed after a retry", "skipped": "skipped", None: "not finished"}
NOT_RECORDED = "not recorded (no feedback.txt)"
PROBLEMS = "Measurement problems:"
SHOWN_CASES, SHOWN_MESSAGE_LINES = 5, 6


class NotAModuleRun(Exception):
    """The folder holds no run of module mode."""


def inside(folder: Path, relative: str) -> Path:
    return folder.joinpath(*relative.replace("\\", "/").split("/"))        # records written on Windows use "\"


def error_types(facts: dict) -> list[str]:
    kinds = []
    if facts["status"] == "timeout":
        kinds.append("test timeout")
    if facts.get("api_loads") is False:
        kinds.append("code does not load")
    elif facts.get("api_changed"):
        kinds.append("API change")
    if facts.get("regressions"):
        kinds.append("test regression")
    if facts.get("invalid_metrics") or facts["status"] == "not_measurable":
        kinds.append("metric not measurable")
    return kinds or [facts["status"]]


def failing_tests(facts: dict) -> str:
    cases = facts.get("regression_cases") or []
    if not cases:
        return "0"
    return f"{len(cases)}: {', '.join(cases[:SHOWN_CASES])}{' …' if len(cases) > SHOWN_CASES else ''}"


def api_change(facts: dict) -> str:
    if facts.get("api_loads") is False:
        return "does not load"
    return (facts.get("api_change_kind") or "not classified") if facts.get("api_changed") else "none"


def error_message(measurement: Path) -> str:
    """The first lines of the error messages in the stopper's ``feedback.txt``: the W2 text of the confirmed
    regressions, else the measurement problems. The stopper's reasons are in the other columns."""
    path = measurement / "feedback.txt"
    if not path.is_file():
        return NOT_RECORDED
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for heading in (feedback.HEADER, PROBLEMS):
        if heading in lines:
            shown = lines[lines.index(heading) + 1:]
            return "<br>".join(shown[:SHOWN_MESSAGE_LINES])
    return "—"


def worsened(reference: dict, facts: dict) -> str:
    found = []
    for name, values in (facts.get("primary") or {}).items():
        status = compare.metric_status(name, reference.get(name), values.get("after"))
        if status["status"] == "worse":
            found.append(f"{name} {status['delta']:+g}")
    return ", ".join(found) or "none"


def multiagent_cell(call: dict | None) -> str:
    if call is None:
        return "—"
    outside = sum(v["count"] for v in call["outside_module_reads"].values())
    return f"{call['returns']} / {', '.join(call['reviewer_verdicts']) or '—'} / {outside}"


def failure_rows(folder: Path, record: dict) -> list[dict]:
    modules = {m["no"]: m for m in record["modules"]}
    calls = {(c["module"], c["call"]): c for c in record.get("module_calls", [])}
    reference = dict(record.get("baseline_primary") or {})      # the code a module starts from
    rows = []
    for attempt in record.get("rounds", []):                    # the stopper attempts, in the order they ran
        facts, module = attempt["facts"], modules[attempt["module"]]
        if attempt["accepted"]:
            reference = {name: values.get("after") for name, values in facts["primary"].items()}
            continue
        values = (f"{module['no']} {module['name']}", f"{attempt['attempt']} of {len(module['attempts'])}",
                  RESULTS.get(module["result"], module["result"]), ", ".join(error_types(facts)),
                  failing_tests(facts), error_message(inside(folder, facts["folder"])),
                  api_change(facts), worsened(reference, facts), str(attempt.get("diff_lines", "—")),
                  multiagent_cell(calls.get((attempt["module"], attempt["call"]))), "")
        rows.append(dict(zip(COLUMNS, values)))
    return rows


def markdown_table(rows: list[dict]) -> list[str]:
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    return lines + ["| " + " | ".join(str(row[c]).replace("|", "\\|") for c in COLUMNS) + " |" for row in rows]


def report(folder: Path) -> str:
    path = folder / "run.json"
    record = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if record.get("mode") != "modules":
        raise NotAModuleRun(f"no module mode run in {folder}")
    rows = failure_rows(folder, record)
    results = [m.get("result") for m in record["modules"]]
    lines = [f"# Failure analysis: `{record['run_id']}` ({record['approach']}, module by module)", "",
             "Generated by `scripts/module_failures.py`; only the Comment column is filled by hand.", "",
             f"- Modules: {len(results)}; skipped {results.count('skipped')}; passed after a retry "
             f"{len({r['Module'] for r in rows if r['Module result'] == RESULTS['passed']})}; "
             f"failed stopper attempts {len(rows)}."]
    skips = record.get("analyzer_skip_counts")
    if skips:
        lines.append(f"- Modules without a call: Analyzer NONE {skips['analyzer_none']}, Analyzer section missing "
                     f"{skips['analyzer_missing']} (not failures; not in the table).")
    lines += ["", *(markdown_table(rows) if rows else ["No stopper attempt failed."])]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path, help="the run folder (results/experiments/<approach>/<run-id>)")
    parser.add_argument("--out", type=Path, help="write the Markdown here instead of printing it")
    args = parser.parse_args(argv)
    try:
        text = report(args.run.resolve())
    except NotAModuleRun as exc:
        print(f"module_failures: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
