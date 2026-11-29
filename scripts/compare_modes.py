"""Week 7: the single-piece runs next to the module-by-module runs (primary metrics, test regressions, time, cost).

    python scripts/compare_modes.py [--module single=<run folder>] [--module iterative=...] [--module multiagent=...]
        [--repo <repository>] [--out <file.md>]

The single-piece columns are the scale trials on ``v0-ai-baseline`` listed in ``SINGLE_PIECE``; a module mode column
stays empty until its run folder (``<out-root>/<approach>/<run-id>``, ``runs.csv`` in ``<out-root>``) is given. Of
several rows of one run ID in ``runs.csv`` the last one counts (``--rejudge-run`` adds a row). Differences of the run
settings and the runs that are not in the table are listed below it. Only reads; no Docker, no Claude, no network.
Standard library only. Exit codes: 0 done, 2 a run or its record is missing.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SINGLE_PIECE = {  # column: (runs.csv, run ID, run folder)
    "Single": ("results/experiments/pilot/runs.csv", "scale-s01", "results/experiments/pilot/single/scale-s01"),
    "Iterative": ("results/experiments/scale/runs.csv", "scale-i01",
                  "results/experiments/scale/iterative/scale-i01"),
    "Multi-Agent": ("results/experiments/runs.csv", "m01c", "results/experiments/multiagent/m01c"),
}
MODULE_COLUMNS = {"single": "Single (modules)", "iterative": "Iterative (modules)",
                  "multiagent": "Multi-Agent (modules)"}
START_REF = "v0-ai-baseline"
METRICS = {"mean_cc": "Mean CC (lower is better)", "mean_cognitive": "Mean cognitive (lower is better)",
           "mi_weighted": "Weighted MI (higher is better)", "duplication_pct": "Duplication % (lower is better)",
           "smell_count": "Smell count (lower is better)"}
SETTINGS = {"start_sha": "Starting code", "baseline": "Starting measurement", "effort": "Effort", "model": "Model",
            "version": "Claude Code version", "compact_window": "Compaction window", "image_id": "Docker image",
            "host": "Host"}
MODULE_ROWS = ("Modules passed / skipped / no change", "Failed stopper attempts",
               "No call: Analyzer NONE / section missing (part of no change)", "Usage-limit pauses")


class MissingRun(Exception):
    """A run row or a run record is not there."""


def rows_of(path: Path) -> list[dict]:
    if not path.is_file():
        raise MissingRun(f"not found: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load(runs_csv: Path, run_id: str, folder: Path) -> dict:
    rows = [r for r in rows_of(runs_csv) if r["run_id"] == run_id]
    if not rows or not (folder / "run.json").is_file():
        raise MissingRun(f"run {run_id}: no row in {runs_csv} or no run.json in {folder}")
    return {"row": rows[-1], "record": json.loads((folder / "run.json").read_text(encoding="utf-8"))}


def number(text: str | None) -> float | None:
    return float(text) if text not in ("", None) else None


def metric(row: dict, name: str) -> str:
    start, best = number(row.get(f"{name}_start")), number(row.get(f"{name}_best"))
    if start is None or best is None:
        return "—"
    change = f" ({(best - start) / start * 100:+.1f} %)" if start else ""
    return f"{start:g} → {best:g}{change}"


def minutes(row: dict, key: str) -> str:
    value = number(row.get(key))
    return "—" if value is None else f"{value / 60:.1f}"


def measurements(record: dict) -> str:
    """The number of measurements of the run (one folder can be a round, the best and the last at the same time)."""
    facts = [r.get("facts") or {} for r in record.get("rounds", [])] + list((record.get("final") or {}).values())
    return str(len({f["folder"].replace("\\", "/") for f in facts if f.get("folder")}))


def module_values(record: dict) -> dict[str, str]:
    if record.get("mode") != "modules":
        return {}
    results, skips = record.get("module_results") or {}, record.get("analyzer_skip_counts")
    values = (f"{results.get('passed', '—')} / {results.get('skipped', '—')} / {results.get('no_change', '—')}",
              str(sum(1 for r in record.get("rounds", []) if r.get("accepted") is False)),
              f"{skips['analyzer_none']} / {skips['analyzer_missing']}" if skips else "—",
              str(record.get("pauses", 0)))
    return dict(zip(MODULE_ROWS, values))


def table(columns: dict[str, dict | None]) -> list[str]:
    names = list(columns)
    lines = ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]

    def add(label: str, value) -> None:
        lines.append(f"| {label} | " + " | ".join("" if columns[n] is None else value(columns[n]) for n in names) + " |")

    add("Run", lambda d: f"`{d['row']['run_id']}`")
    add("Outcome", lambda d: d["row"]["outcome"] + ("" if d["row"]["valid"] == "true" else " (invalid)"))
    for key, label in METRICS.items():
        add(label, lambda d, k=key: metric(d["row"], k))
    add("Test regressions: feedback / held-out",
        lambda d: f"{d['row']['regressions_feedback'] or '—'} / {d['row']['regressions_heldout'] or '—'}")
    add("API changed", lambda d: {"true": "yes", "false": "no"}.get(d["row"]["api_changed"], "—"))
    add("Claude time (min)", lambda d: minutes(d["row"], "claude_s"))
    add("Measurement time (min)", lambda d: minutes(d["row"], "measure_s"))
    add("Measurements", lambda d: measurements(d["record"]))
    add("Cost (list price, USD)", lambda d: f"{number(d['row']['usd_diff']) or 0:.2f}")
    add("of which lost in usage-limit cuts (USD)", lambda d: f"{number(d['row']['usd_lost']) or 0:.2f}")
    add("Claude calls", lambda d: d["row"]["calls"])
    add("Output tokens", lambda d: f"{int(d['row']['output_tokens'] or 0):,}")
    add("Cache read tokens", lambda d: f"{int(d['row']['cache_read_tokens'] or 0):,}")
    for label in MODULE_ROWS:
        add(label, lambda d, k=label: module_values(d["record"]).get(k, "—"))
    return lines


def setting(data: dict, key: str) -> str:
    record = data["record"]
    if key == "version":
        return ", ".join(sorted({c.get("claude_code_version") or "?" for c in record["calls"]}))
    if key == "host":
        return str((record.get("host") or {}).get("os") or "?")
    value = record.get(key)
    if value is None:
        return "not set" if key == "compact_window" else "?"
    text = str(value)
    return text.replace("sha256:", "")[:12] if key in ("start_sha", "image_id") else text


def settings_table(columns: dict[str, dict | None]) -> tuple[list[str], list[str]]:
    """The settings of the filled columns and the names of those that are not the same everywhere."""
    filled = {n: d for n, d in columns.items() if d is not None}
    lines = ["| Setting | " + " | ".join(filled) + " |", "|---|" + "---|" * len(filled)]
    different = []
    for key, label in SETTINGS.items():
        values = [setting(d, key) for d in filled.values()]
        lines.append(f"| {label} | " + " | ".join(values) + " |")
        if len(set(values)) > 1:
            different.append(label)
    return lines, different


def not_shown(repo: Path, columns: dict[str, dict | None]) -> list[str]:
    """Rows of the same starting code in the three runs.csv files that are not a column of the table."""
    shown = {(d["row"]["run_id"], d["row"]["finished_at"]) for d in columns.values() if d is not None}
    out = []
    for runs_csv in dict.fromkeys(c for c, _, _ in SINGLE_PIECE.values()):
        for row in rows_of(repo / runs_csv):
            if row["start_ref"] == START_REF and (row["run_id"], row["finished_at"]) not in shown:
                lost = number(row.get("usd_lost")) or 0
                out.append(f"- `{row['run_id']}` (finished {row['finished_at']}): {row['outcome']}"
                           + (f", {lost:.2f} USD lost" if lost else "") + f". {row['reasons']}".rstrip(". ") + ".")
    return out


def report(repo: Path, module_runs: dict[str, Path]) -> str:
    columns: dict[str, dict | None] = {n: load(repo / c, r, repo / f) for n, (c, r, f) in SINGLE_PIECE.items()}
    columns.update({name: None for name in MODULE_COLUMNS.values()})
    for approach, folder in module_runs.items():
        # <out-root>/<approach>/<run-id>; runs.csv is in <out-root>
        columns[MODULE_COLUMNS[approach]] = load(folder.parents[1] / "runs.csv", folder.name, folder)
    settings, different = settings_table(columns)
    lines = ["# Single-piece and module-by-module runs (Week 7)", "",
             "Generated by `scripts/compare_modes.py`; do not edit by hand. Code: `v0-ai-baseline`. An empty column has "
             "no run yet.", "", *table(columns), "", "## How to read it", "",
             "- The single-piece columns are **single trial runs** (one per approach), not counted runs: they show the "
             "form of the comparison and support no conclusion about the approaches.",
             "- Measurement time depends on the host and on the number of measurements of a run; do not compare it "
             "between columns without both.",
             "- `duration_s` of `runs.csv` is not shown: for a run judged again it also covers the wait until then.",
             "- Cost is the list price reported by Claude Code, not an amount paid.",
             "- A module that got no call is counted in \"no change\"; the \"No call\" row says how many of those the "
             "Analyzer caused.", "", "## Settings", "", *settings, ""]
    lines.append("**Not the same in all filled columns:** " + ", ".join(different) + "." if different else
                 "All settings shown are the same in the filled columns.")
    notes = [f"- `{d['row']['run_id']}`: {d['row']['note']}" for d in columns.values()
             if d is not None and d["row"].get("note")]
    if notes:
        lines += ["", "## Notes of the runs (`runs.csv`)", "", *notes]
    others = not_shown(repo, columns)
    if others:
        lines += ["", f"## Rows on `{START_REF}` that are not in the table", "", *others]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=REPO)
    parser.add_argument("--module", action="append", default=[], metavar="APPROACH=RUN_FOLDER",
                        help=f"a module mode run; APPROACH: {', '.join(MODULE_COLUMNS)}")
    parser.add_argument("--out", type=Path, help="write the Markdown here instead of printing it")
    args = parser.parse_args(argv)
    module_runs = {}
    for item in args.module:
        approach, _, folder = item.partition("=")
        if approach not in MODULE_COLUMNS or not folder or approach in module_runs:
            parser.error(f"--module {item}: give each of {', '.join(MODULE_COLUMNS)} at most once, as APPROACH=FOLDER")
        module_runs[approach] = Path(folder).resolve()
    try:
        text = report(args.repo.resolve(), module_runs)
    except MissingRun as exc:
        print(f"compare_modes: {exc}", file=sys.stderr)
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
