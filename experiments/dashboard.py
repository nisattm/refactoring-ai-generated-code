"""Experiment dashboard: a local, read-only web page that shows the Single, Iterative and Multi-Agent runs while
they run and after they finish.

    python experiments/dashboard.py [--root results/experiments] [--port 8765]

Then open http://localhost:8765. The page reloads its data every few seconds. It only reads what the engine writes
(``run.json``, the ``stream.jsonl`` of a running call, the round folders, ``.run.lock``); it never changes a file and
never talks to Claude. It listens on 127.0.0.1 only. Standard library only, so it runs on the host (Windows, macOS,
Linux) without Docker.
"""

from __future__ import annotations

import argparse
import ast
import csv
import datetime as dt
import importlib.util
import json
import os
import re
import sys
import threading
import webbrowser
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parents[1]
APPROACHES = ("single", "iterative", "multiagent")
PRIMARY = ("mean_cc", "mean_cognitive", "mi_weighted", "duplication_pct", "smell_count")
HIGHER_IS_BETTER = {"mi_weighted"}
TESTS_DIR = REPO / "dataset" / "lms" / "tests"
CASES_DIR = TESTS_DIR / "cases"
CASE_ID = re.compile(r"T-[A-Z0-9]+(?:-[A-Za-z0-9]+)+")
SETS = ("feedback", "heldout")
MESSAGE_CHARS = 1500
SKIP_DIRS = {"calls", "rounds", "final", "analysis", "tests", "compare", "raw", "openapi", "repeat1", "repeat2"}
TAIL_BYTES = 400_000


# --- reading the engine's files ----------------------------------------------------------------------------------

def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_runs(root: Path) -> dict[str, Path]:
    """``key -> run folder`` for every run.json the engine wrote under ``root`` (key: path relative to root)."""
    runs: dict[str, Path] = {}
    if not root.is_dir():
        return runs
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        if "run.json" in files:
            record = read_json(Path(folder) / "run.json")
            if isinstance(record, dict) and "approach" in record and "run_id" in record:
                runs[Path(folder).relative_to(root).as_posix()] = Path(folder)
    return runs


def group_of(key: str, approach: str) -> str:
    """``pilot`` for results/experiments/pilot/<approach>/<run>, empty for the real runs."""
    parts = PurePosixPath(key).parts
    return "/".join(parts[:parts.index(approach)]) if approach in parts else ""


def tail_events(stream: Path, limit: int = 25) -> dict:
    """The last tool uses and text of a stream-json log that is still being written."""
    try:
        with stream.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return {"actions": [], "text": "", "bytes": 0}
    actions, last_text = [], ""
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") != "assistant":
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if block.get("type") == "tool_use":
                data = block.get("input") or {}
                target = data.get("file_path") or data.get("path") or data.get("pattern") or ""
                actions.append({"tool": block.get("name"), "target": short_path(str(target))})
            elif block.get("type") == "text" and (block.get("text") or "").strip():
                last_text = block["text"].strip()
    return {"actions": actions[-limit:], "text": last_text[-600:], "bytes": size}


def short_path(path: str) -> str:
    return re.sub(r"^/work/", "", path)


def rel_folder(value: str | None) -> str:
    """A measurement folder of run.json (``final\\r1`` on Windows) as a POSIX path relative to the run folder."""
    return str(value or "").replace("\\", "/").strip("/")


def repo_path(value: str | None) -> Path | None:
    """A path recorded in run.json: relative to the repository, or absolute on the computer that ran the run (early
    pilot runs). An absolute path that does not exist here is mapped to the repository from its ``results/`` part."""
    if not value:
        return None
    path = Path(str(value).replace("\\", "/"))
    if not path.is_absolute() and not re.match(r"^[A-Za-z]:/", path.as_posix()):
        return REPO / path
    if path.exists():
        return path
    parts = PurePosixPath(path.as_posix()).parts
    return REPO.joinpath(*parts[parts.index("results"):]) if "results" in parts else None


def test_modules(folder: Path) -> dict[str, str]:
    """Case ID -> module, from the tests.csv of a measurement folder."""
    path = folder / "tests" / "tests.csv"
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            return {row["case"]: row.get("module", "") for row in csv.DictReader(handle)}
    except (OSError, KeyError, csv.Error):
        return {}


def read_cases_csv(path: Path) -> dict[str, dict]:
    """Case ID -> row of a tests.csv written by run_tests.py (case, module, table, type, set, result)."""
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            return {row["case"]: row for row in csv.DictReader(handle) if row.get("case")}
    except (OSError, KeyError, csv.Error):
        return {}


_CATALOG: dict[str, dict] = {}


def case_catalog(cases_dir: Path = CASES_DIR) -> dict[str, dict]:
    """Case ID -> what the test checks, from the case tables ``dataset/lms/tests/cases/*.md`` (title, requirement,
    type, input, expected). Read once per folder."""
    key = str(cases_dir)
    if key in _CATALOG:
        return _CATALOG[key]
    catalog: dict[str, dict] = {}
    for md in sorted(cases_dir.glob("*.md")) if cases_dir.is_dir() else []:
        try:
            lines = md.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        title = next((line.lstrip("# ").removeprefix("Test cases: ").strip() for line in lines if line.startswith("# ")),
                     md.stem)
        for line in lines:
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
            if len(cells) >= 6 and CASE_ID.fullmatch(cells[0]):
                catalog[cells[0]] = {"area": title, "requirement": cells[1], "type": cells[2], "input": cells[3],
                                     "expected": cells[4]}
    _CATALOG[key] = catalog
    return catalog


def junit_messages(folder: Path) -> dict[str, str]:
    """Case ID -> failure or error text from the JUnit reports in ``folder`` (``<set>.junit.xml``). These reports are
    not committed, so they exist only on the computer that ran the measurement."""
    messages: dict[str, str] = {}
    for name in SETS:
        path = folder / f"{name}.junit.xml"
        if not path.is_file():
            continue
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError):
            continue
        for case in root.iter("testcase"):
            for child in case:
                if child.tag in ("failure", "error"):
                    cid = case_id_of(case.get("name") or "")
                    text = (child.get("message") or "").strip()
                    body = (child.text or "").strip()
                    if body and body not in text:
                        text = (text + "\n\n" + body).strip()
                    if cid and cid not in messages:
                        messages[cid] = text[:MESSAGE_CHARS]
                    break
    return messages


def log_messages(folder: Path) -> dict[str, str]:
    """Case ID -> the failure section of the pytest output ``<set>.log`` (fallback when there is no JUnit report)."""
    messages: dict[str, str] = {}
    for name in SETS:
        text = read_text(folder / f"{name}.log", 2_000_000)
        for match in re.finditer(r"^_{3,} (test_\S+?)(?:\[[^\]]*\])? _{3,}$\n(.*?)(?=^_{3,} test_|^={3,}|\Z)", text,
                                 re.M | re.S):
            messages.setdefault(case_id_of(match.group(1)), match.group(2).strip()[-MESSAGE_CHARS:])
    return messages


_SOURCES: dict[str, dict] = {}


def test_source(case: str, test_set: str, tests_dir: Path = TESTS_DIR) -> dict | None:
    """The code of the test function of a case (``T-INV-20-a`` -> ``test_t_inv_20_a``) in the feedback or held-out
    folder, with its file and line. These files are in the repository, so this works on every computer."""
    if not CASE_ID.fullmatch(case or "") or test_set not in SETS:
        return None
    key = f"{tests_dir}|{test_set}"
    if key not in _SOURCES:
        index: dict[str, dict] = {}
        for path in sorted((tests_dir / test_set).glob("test_*.py")):
            try:
                text = path.read_text(encoding="utf-8")
                tree = ast.parse(text)
            except (OSError, SyntaxError, ValueError):
                continue
            lines = text.splitlines()
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test_t_"):
                    first = min([d.lineno for d in node.decorator_list] + [node.lineno])
                    index[node.name] = {"file": path.relative_to(tests_dir.parent.parent.parent).as_posix()
                                        if tests_dir.parent.parent.parent in path.parents else path.name,
                                        "line": first, "code": "\n".join(lines[first - 1:node.end_lineno])}
        _SOURCES[key] = index
    name = "test_" + case.lower().replace("-", "_")
    return _SOURCES[key].get(name)


def case_id_of(test_name: str) -> str:
    """``test_t_loan_05_c[x]`` -> ``T-LOAN-05-c`` (same rule as scripts/run_tests.py)."""
    name = test_name.split("[", 1)[0]
    if not name.startswith("test_t_"):
        return name
    parts = name[len("test_t_"):].split("_")
    if parts and len(parts[-1]) == 1 and parts[-1].isalpha() and len(parts) >= 3:
        return "T-" + "-".join(p.upper() for p in parts[:-1]) + "-" + parts[-1]
    return "T-" + "-".join(p.upper() for p in parts)


def read_text(path: Path, limit: int = 4000) -> str:
    try:
        return path.read_text(encoding="utf-8")[:limit]
    except OSError:
        return ""


def window_used(record: dict) -> dict:
    """5-hour window at the start (given by the operator) and after the last call (rate_limit_event)."""
    end = None
    for call in record.get("calls", []):
        info = ((call.get("rate_limit") or {}).get("rate_limit_info") or {})
        five = ((info.get("unifiedWindows") or {}).get("five_hour") or {}).get("utilization")
        if isinstance(five, (int, float)):
            end = round(five * 100, 1)
    start = record.get("window_pct_start")
    return {"start": start, "end": end,
            "used": round(end - start, 1) if isinstance(end, (int, float)) and isinstance(start, (int, float)) else None}


def metrics_of(facts: dict | None) -> dict:
    """``metric -> {after, delta, status}``; status is compare.py's verdict with its thresholds (D17)."""
    return {m: {k: (v or {}).get(k) for k in ("after", "delta", "status")}
            for m, v in ((facts or {}).get("primary") or {}).items()}


# --- one run -----------------------------------------------------------------------------------------------------

def summary(key: str, folder: Path) -> dict | None:
    record = read_json(folder / "run.json")
    if not isinstance(record, dict):
        return None
    calls, rounds = record.get("calls", []), record.get("rounds", [])
    best = record.get("best_facts") or {}
    start = record.get("baseline_primary") or {}
    deltas = {m: (best.get("primary", {}).get(m) or {}).get("delta") for m in PRIMARY}
    events = record.get("events", [])
    status = {m: (best.get("primary", {}).get(m) or {}).get("status") for m in PRIMARY}
    return {
        "key": key, "run_id": record["run_id"], "approach": record["approach"], "group": group_of(key, record["approach"]),
        "status": record.get("status"), "outcome": record.get("outcome"), "valid": record.get("valid"),
        "reasons": record.get("reasons", []), "started_at": record.get("started_at"),
        "finished_at": record.get("finished_at"), "start_ref": record.get("start_ref"),
        "start_sha": (record.get("start_sha") or "")[:12],
        "account": record.get("account"), "calls": sum(1 for c in calls if c.get("status") != "limit"),
        "rounds": len(rounds), "accepted": sum(1 for r in rounds if r.get("accepted") is True),
        "usd": round(sum(c.get("usd_diff") or 0 for c in calls), 4),
        "claude_s": round(sum(c.get("wall_s") or 0 for c in calls), 1),
        "window": window_used(record), "start_metrics": {m: start.get(m) for m in PRIMARY},
        "best_metrics": {m: (best.get("primary", {}).get(m) or {}).get("after") for m in PRIMARY},
        "deltas": deltas, "metric_status": status, "current": events[-1]["text"] if events else "",
        "regressions": best.get("regressions"), "tests_modules": record.get("tests_modules"),
        "last_event_at": events[-1].get("at") if events else None,
        **structure(record, folder),
    }


# --- what kind of run, how far it got, what it kept (fields added for the clearer page; none replaces another) ---

CODES = {"v0-ai-baseline": ("full", "Full code"), "ce03f54": ("pilot", "Pilot code")}


def code_of(record: dict) -> dict:
    """The starting code: the full code (tag v0-ai-baseline, 29 modules) or the pilot code (commit ce03f54)."""
    ref, sha = record.get("start_ref") or "", record.get("start_sha") or ""
    found = CODES.get(ref) or next((v for k, v in CODES.items() if sha.startswith(k)), (None, None))
    return {"id": found[0], "label": found[1] or f"Code {sha[:12] or ref or '?'}", "ref": ref, "sha": sha[:12]}


def series_of(code_id: str | None, mode: str) -> str:
    """Main runs (full code, module by module, ADR 006), whole-project runs on the full code (Weeks 5-6), pilot runs.
    From the code and the mode, not the folder: scale-s01 lies in the pilot folder but starts from the full code."""
    if code_id == "pilot":
        return "pilot"
    if code_id == "full":
        return "main" if mode == "modules" else "whole_project"
    return "other"


def module_progress(record: dict) -> dict:
    """Module mode: results per module in the processing order. ``module_results`` of run.json is kept as written;
    this also counts the modules passed after a retry, the unfinished one and those never reached (mm01, sm01)."""
    order, modules = record.get("order") or [], record.get("modules") or []
    results = {"passed": 0, "passed_after_retry": 0, "no_change": 0, "skipped": 0, "unfinished": 0,
               "not_reached": max(len(order) - len(modules), 0)}
    for module in modules:
        result = module.get("result")
        if result in ("passed", "no_change", "skipped"):
            results[result] += 1
            if result == "passed" and len(module.get("attempts") or []) > 1:
                results["passed_after_retry"] += 1
        else:
            results["unfinished"] += 1
    return {"modules_total": len(order), "module_results": results,
            "progress": {"reached": len(modules), "of": len(order)}}


def discarded_calls(record: dict) -> list[int]:
    """Calls cut by the usage limit (their attempt started again) or dropped with a crashed attempt."""
    numbers = {c.get("number") for c in record.get("calls", []) if c.get("status") == "limit"}
    for cut in (record.get("limit_cuts") or []) + (record.get("network_retries") or []) + (
            record.get("resumed_after_crash") or []):
        numbers.update(cut.get("discarded_calls") or [])
    return sorted(n for n in numbers if isinstance(n, int))


def duration_s(record: dict) -> float | None:
    try:
        start = dt.datetime.fromisoformat(record["started_at"])
        return round((dt.datetime.fromisoformat(record["finished_at"]) - start).total_seconds(), 1)
    except (KeyError, TypeError, ValueError):
        return None


def kept(record: dict, mode: str) -> tuple[dict | None, str | None]:
    """The metrics of the code the run kept and where they come from (D15). Module mode: the final code, i.e. the last
    accepted module check (ADR 006 M-d). Whole project: the best round, or the starting code when no round was kept."""
    if record.get("status") != "finished" or record.get("valid") is False:
        return None, None
    best = {m: ((record.get("best_facts") or {}).get("primary", {}).get(m) or {}).get("after") for m in PRIMARY}
    if mode == "modules":
        return (best, "final code (module mode)") if any(v is not None for v in best.values()) else (None, None)
    if not any(r.get("accepted") is True for r in record.get("rounds", [])):
        start = record.get("baseline_primary") or {}
        return {m: start.get(m) for m in PRIMARY}, "start: no round kept"
    return best, f"best round {record.get('best_round')}"


def improvement_pct(start: dict, after: dict | None) -> dict:
    """Percent improvement against the start, positive is better (MI sign flipped): scripts/stats.py's formula."""
    out = {}
    for m in PRIMARY:
        s, a = start.get(m), (after or {}).get(m)
        if not isinstance(s, (int, float)) or not isinstance(a, (int, float)) or s == 0:
            out[m] = None
            continue
        change = (a - s) / s * 100
        out[m] = round(change if m in HIGHER_IS_BETTER else -change, 2) + 0.0   # + 0.0: no "-0.0"
    return out


def last_measured(record: dict) -> dict | None:
    """The newest measured state of a run that did not end with a counted result (running, stopped, invalid)."""
    if record.get("status") == "finished" and record.get("valid") is not False:
        return None
    for r in reversed(record.get("rounds", [])):
        primary = (r.get("facts") or {}).get("primary")
        if primary:
            return {"round": r.get("round"), "module": r.get("module"), "attempt": r.get("attempt"),
                    "accepted": r.get("accepted"), "metrics": {m: (primary.get(m) or {}).get("after") for m in PRIMARY}}
    return None


def csv_rows(folder: Path, run_id: str) -> list[dict]:
    """Every row of this run in the runs.csv beside its approach folder (m01c has two: invalid, then rejudged)."""
    path = folder.parent.parent / "runs.csv"
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            return [row for row in csv.DictReader(handle) if row.get("run_id") == run_id]
    except OSError:
        return []


def structure(record: dict, folder: Path) -> dict:
    mode = "modules" if record.get("mode") == "modules" else "whole_project"
    code = code_of(record)
    numbers = discarded_calls(record)
    kept_metrics, kept_source = kept(record, mode)
    out = {
        "mode": mode, "code": code, "series": series_of(code["id"], mode),
        "repetition": record.get("repetition") or None,
        "modules_total": None, "module_results": None, "progress": None,
        "duration_s": duration_s(record), "wait_s": record.get("wait_s"),
        "limit_cuts": len(record.get("limit_cuts") or []), "calls_discarded": numbers,
        "usd_lost": round(sum(c.get("usd_diff") or 0 for c in record.get("calls", []) if c.get("number") in numbers), 4),
        "kept_metrics": kept_metrics, "kept_source": kept_source,
        "improvement_pct": improvement_pct(record.get("baseline_primary") or {}, kept_metrics),
        "last_measured": last_measured(record),
        "csv_rows": csv_rows(folder, record["run_id"]),
        "has_notes": any(folder.glob("*.md")) or bool(record.get("note") or record.get("notes")),
    }
    if mode == "modules":
        out.update(module_progress(record))
    return out


def detail(key: str, folder: Path) -> dict | None:
    record = read_json(folder / "run.json")
    if not isinstance(record, dict):
        return None
    out = summary(key, folder) or {}
    calls = record.get("calls", [])
    info = module_levels(folder, record) if record.get("mode") == "modules" else {}
    rounds = []
    for entry in record.get("rounds", []):
        facts = entry.get("facts") or {}
        mfolder = folder / (rel_folder(facts.get("folder")) or f"rounds/r{entry.get('round')}")
        modules = test_modules(mfolder) if facts.get("regression_cases") else {}
        no = entry.get("module")
        name = (info.get(no) or {}).get("name")
        rounds.append({
            "round": entry.get("round"), "call": entry.get("call"), "tag": entry.get("tag"),
            "source": entry.get("source"),
            "accepted": entry.get("accepted"), "status": facts.get("status"), "problems": facts.get("problems", []),
            "regressions": [{"case": c, "module": modules.get(c, "")} for c in facts.get("regression_cases", [])],
            "accept_reasons": facts.get("accept_reasons", []), "api_changed": facts.get("api_changed"),
            "api_change_kind": facts.get("api_change_kind"),
            "metrics": {m: {k: v for k, v in (val or {}).items()} for m, val in (facts.get("primary") or {}).items()},
            "feedback": read_text(mfolder / "feedback.txt"), "wall_s": facts.get("wall_s"),
            "module": no, "module_name": name, "level": (info.get(no) or {}).get("level"),
            "attempt": entry.get("attempt"), "diff_lines": entry.get("diff_lines"),
            "stopper_reasons": entry.get("stopper_reasons"), "code_sha": entry.get("code_sha"),
            "label": (f"Module {no} · {name}, attempt {entry.get('attempt')}" if no is not None
                      else f"Round {entry.get('round')}"),
        })
    final = {}
    for name, facts in (record.get("final") or {}).items():
        mfolder = folder / rel_folder(facts.get("folder"))
        modules = test_modules(mfolder) if facts.get("regression_cases") else {}
        compared = read_json(mfolder / "compare" / "compare.json") or {}
        final[name] = {"round": facts.get("round"), "run_successful": facts.get("run_successful"),
                       "reasons": facts.get("reasons", []), "metrics": metrics_of(facts),
                       "regressions": [{"case": c, "module": modules.get(c, "")} for c in facts.get("regression_cases", [])],
                       "regressions_by_set": facts.get("regressions_by_set"), "api_changed": facts.get("api_changed"),
                       "warnings": compared.get("warnings") or [], "openapi": compared.get("openapi")}
    places = call_places(record)
    live = None
    if record.get("status") in ("running", "limit_cut"):
        started = [int(m.group(1)) for e in record.get("events", [])
                   if (m := re.match(r"call (\d+) \(.*\) started", e.get("text", "")))]
        running_call = max(started) if started else None
        if running_call and running_call > len(calls):
            live = {"call": running_call, **tail_events(folder / "calls" / f"call-{running_call}" / "stream.jsonl")}
        else:
            live = {"call": None, "actions": [], "text": "", "bytes": 0}
    out.update({
        "calls_detail": [{
            "number": c.get("number"), "kind": c.get("kind"), "status": c.get("status"), "invalid": c.get("invalid", []),
            "wall_s": c.get("wall_s"), "usd": c.get("usd_diff"), "turns": c.get("num_turns"),
            "files_read": len(c.get("files_read") or []), "files_written": len(c.get("files_written") or []),
            "written": [short_path(p) for p in (c.get("files_written") or [])],
            "done_marker": c.get("done_marker"), "denials": c.get("permission_denials") or [],
            "subagents": c.get("subagents_spawned"), "outside": c.get("outside_lms_changes"),
            "written_total": len(c.get("files_written") or []),
            "module": (places.get(c.get("number")) or {}).get("module"),
            "module_name": (info.get((places.get(c.get("number")) or {}).get("module")) or {}).get("name"),
            "attempt": (places.get(c.get("number")) or {}).get("attempt"),
            "discarded": (places.get(c.get("number")) or {}).get("discarded"),
            "role_label": role_label(c.get("kind")), "tokens": c.get("tokens"), "tool_counts": c.get("tool_counts"),
            "terminal_reason": c.get("terminal_reason"), "claude_code_version": c.get("claude_code_version"),
            "started_at": c.get("started_at"), "lock_wait_s": c.get("lock_wait_s"),
            "prompt_file": f"calls/call-{c.get('number')}/prompt.md"
            if (folder / "calls" / f"call-{c.get('number')}" / "prompt.md").is_file() else None,
        } for c in calls],
        "rounds_detail": rounds, "final": final, "events": record.get("events", []),
        "events_total": len(record.get("events", [])),
        "modules": modules_detail(folder, record),
        "analyzer_call": None if not record.get("findings") else {
            **{k: v for k, v in record["findings"].items() if k != "modules"},
            "modules": [{k: v for k, v in m.items() if k != "text"} for m in record["findings"].get("modules") or []],
            "analyzer_skips": record.get("analyzer_skips"), "analyzer_skip_counts": record.get("analyzer_skip_counts")},
        "settings": {k: record.get(k) for k in SETTINGS if k in record},
        "history": history_of(record),
        "stop_reason": record.get("stop_reason"), "best_round": record.get("best_round"),
        "best_tag": record.get("best_tag"), "tests_modules": record.get("tests_modules"),
        "model": record.get("model"), "effort": record.get("effort"), "live": live,
        "roles": record.get("roles"), "budget": record.get("budget"), "changes": changes_of(folder, record),
    })
    return out


def changes_of(folder: Path, record: dict) -> dict | None:
    """What the refactoring changed, from compare.json of the result that is shown: the final check (best, else last
    round), else, for a run without one, its last accepted round (the code it stands at: D18), else its last round.
    Files and lines, size, every function and class added or removed, and every smell type before and after."""
    final = record.get("final") or {}
    facts, kept, source = None, False, ""
    for name, label in (("best", "final check of the kept result"), ("last", "final check of the last round"),
                        ("round1", "final check of round 1")):
        if final.get(name):
            facts, kept, source = final[name], name == "best", label
            break
    if not facts and record.get("rounds"):
        accepted = [r for r in record["rounds"] if r.get("accepted") is True]
        entry = accepted[-1] if accepted else record["rounds"][-1]
        facts, kept = entry.get("facts") or {}, bool(accepted)
        where = (f"module {entry['module']}, attempt {entry.get('attempt')}" if entry.get("module") is not None
                 else f"round {entry.get('round')}")
        source = f"last accepted check ({where})" if accepted else f"last measured check, not kept ({where})"
    if not facts:
        return None
    data = read_json(folder / rel_folder(facts.get("folder")) / "compare" / "compare.json")
    if not isinstance(data, dict):
        return None
    inv = data.get("inventory") or {}
    return {"kept": kept, "source": source, "size": data.get("change_size"), "sloc": data.get("sloc"),
            "added": len(inv.get("added") or []), "removed": len(inv.get("removed") or []),
            "added_names": inv.get("added") or [], "removed_names": inv.get("removed") or [],
            "units_before": inv.get("units_before"), "units_after": inv.get("units_after"),
            "smells": data.get("smell_counts") or {}}


# --- module mode: modules, attempts, inner rounds, calls by module (data the page did not read before) ------------

MODULE_COLUMNS = {"mean_cc": "mean_cc", "mean_cognitive": "mean_cognitive", "mi_weighted": "mi_weighted",
                  "duplication_pct": "duplication_pct", "smell_count": "smells"}
FEEDBACK_CHARS = 20_000


def module_rows(path: Path) -> dict[int, dict]:
    """``module number -> its row`` of an analyzer modules.csv (the five metrics of one module)."""
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    except OSError:
        return {}
    out = {}
    for row in rows:
        try:
            out[int(row["module_no"])] = row
        except (KeyError, ValueError):
            pass
    return out


def own_metrics(row: dict | None) -> dict | None:
    if not row:
        return None
    values = {}
    for metric, column in MODULE_COLUMNS.items():
        try:
            values[metric] = float(row[column]) if row.get(column) not in (None, "") else None
        except ValueError:
            values[metric] = None
    return values


def module_levels(folder: Path, record: dict) -> dict[int, dict]:
    """``module number -> {name, level, paths}``: state.json of the run, else the modules.csv of its baseline, else the
    module list of the analyzer."""
    state = read_json(folder / "state.json") or {}
    out = {m["no"]: {"name": m.get("name"), "level": m.get("level"), "paths": m.get("paths")}
           for m in state.get("modules") or [] if isinstance(m, dict) and "no" in m}
    baseline = module_rows(REPO / (record.get("baseline") or "missing") / "modules.csv")
    for no, row in baseline.items():
        out.setdefault(no, {"name": row.get("module_name"), "level": row.get("level"), "paths": None})
        out[no]["level"] = out[no]["level"] or row.get("level")
    for no, row in module_rows(REPO / "scripts" / "analyzer" / "modules.csv").items():
        out.setdefault(no, {"name": row.get("module_name"), "level": row.get("level"), "paths": None})
    return out


def read_feedback(path: Path) -> dict:
    text = read_text(path, FEEDBACK_CHARS + 1)
    return {"text": text[:FEEDBACK_CHARS], "truncated": len(text) > FEEDBACK_CHARS}


def existing(folder: Path, *names: str) -> dict:
    return {name: (folder / path).relative_to(folder.parents[2]).as_posix()
            for name, path in zip(("retry", "feedback", "openapi_diff", "diff_patch"), names) if (folder / path).is_file()}


def modules_detail(folder: Path, record: dict) -> list[dict] | None:
    """One entry per module of the processing order (ADR 006): result, attempts with their module check, files, the
    inner rounds of Iterative and the Multi-Agent data of each module call; modules never reached are listed too."""
    if record.get("mode") != "modules":
        return None
    info = module_levels(folder, record)
    start = module_rows(REPO / (record.get("baseline") or "missing") / "modules.csv")
    final_dir = None
    for facts in (record.get("final") or {}).values():
        final_dir = folder / rel_folder(facts.get("folder")) / "analysis"
        break
    after = module_rows(final_dir / "modules.csv") if final_dir else {}
    checks = {(r.get("module"), r.get("attempt")): r for r in record.get("rounds", []) if r.get("module") is not None}
    ma = {}
    for entry in record.get("module_calls") or []:
        ma.setdefault((entry.get("module"), entry.get("attempt")), []).append(entry)
    skips = {s.get("module"): s for s in record.get("analyzer_skips") or []}
    reached = {m.get("no"): m for m in record.get("modules") or []}
    out = []
    for position, no in enumerate(record.get("order") or [], 1):
        module, meta = reached.get(no), info.get(no, {})
        attempts = []
        for a in (module or {}).get("attempts") or []:
            k = a.get("attempt")
            afolder = folder / "modules" / f"m{no:02d}" / f"a{k}"
            check = checks.get((no, k))
            facts = (check or {}).get("facts") or {}
            rounds = []
            for r in a.get("rounds") or []:
                rfolder = folder / rel_folder(r.get("folder"))
                rounds.append({**{key: r.get(key) for key in ("round", "call", "tag", "accepted", "regressions",
                                                             "reasons", "metric_rule", "wall_s", "feedback_lines")},
                               "feedback": read_feedback(rfolder / "feedback.txt")})
            attempts.append({
                **{key: a.get(key) for key in ("attempt", "passed", "reasons", "changed", "outside_module_changes",
                                               "tag", "calls", "best_round")},
                "check": None if check is None else {
                    "index": check.get("round"), "accepted": check.get("accepted"),
                    "stopper_reasons": check.get("stopper_reasons"), "diff_lines": check.get("diff_lines"),
                    "code_sha": check.get("code_sha"),
                    "metrics_total": {m: (facts.get("primary", {}).get(m) or {}).get("after") for m in PRIMARY},
                    "metrics_own": own_metrics(module_rows(afolder / "analysis" / "modules.csv").get(no))},
                "files": existing(afolder, "retry.txt", "feedback.txt", "openapi/diff.txt", "diff.patch"),
                "rounds": rounds, "ma": ma.get((no, k), []),
            })
        result = (module or {}).get("result") or ("unfinished" if module else "not_reached")
        findings = folder / "findings" / f"m{no:02d}.md"
        out.append({
            "no": no, "name": (module or {}).get("name") or meta.get("name"), "level": meta.get("level"),
            "position": position, "paths": (module or {}).get("paths") or meta.get("paths"),
            "tag": (module or {}).get("tag"), "result": result,
            "skip_kind": (skips.get(no) or {}).get("reason"), "skip_note": (skips.get(no) or {}).get("note"),
            "tests": (module or {}).get("tests"),
            "module_metrics": {"start": own_metrics(start.get(no)), "final": own_metrics(after.get(no))},
            "findings_file": findings.relative_to(folder).as_posix() if findings.is_file() else None,
            "attempts": attempts,
        })
    return out


def call_places(record: dict) -> dict[int, dict]:
    """``call number -> {module, attempt, discarded}``: from the attempts, the Multi-Agent module calls, the
    usage-limit cuts, network retries and crash resumes; the kind of the call (``multiagent-m09-a1``) fills gaps."""
    places: dict[int, dict] = {}
    for module in record.get("modules") or []:
        for a in module.get("attempts") or []:
            for n in a.get("calls") or []:
                places.setdefault(n, {}).update(module=module.get("no"), attempt=a.get("attempt"))
    for entry in record.get("module_calls") or []:
        places.setdefault(entry.get("call"), {}).update(module=entry.get("module"), attempt=entry.get("attempt"))
    for by, key in (("usage limit", "limit_cuts"), ("network", "network_retries"), ("crash", "resumed_after_crash")):
        for cut in record.get(key) or []:
            for n in cut.get("discarded_calls") or []:
                places.setdefault(n, {}).update(discarded={"by": by, "module": cut.get("module"),
                                                           "attempt": cut.get("attempt")})
    for call in record.get("calls", []):
        m = re.search(r"-m(\d+)(?:-a(\d+))?", call.get("kind") or "")
        place = places.setdefault(call.get("number"), {})
        if m and place.get("module") is None:
            place.update(module=int(m[1]), attempt=int(m[2]) if m[2] else (place.get("discarded") or {}).get("attempt"))
        if call.get("status") == "limit" and "discarded" not in place:
            place["discarded"] = {"by": "usage limit", "module": place.get("module"), "attempt": place.get("attempt")}
    return places


def role_label(kind: str | None) -> str:
    kind = kind or ""
    for pattern, label in ((r"^analyzer-prep$", "Analyzer call"), (r"^analyzer-retry", "Analyzer retry"),
                           (r"^single", "Single call"), (r"^iterative-m\d+-c(\d+)$", "Iterative call {0}"),
                           (r"^multiagent-m", "Orchestrator call"), (r"^round-1$", "First prompt"),
                           (r"^round-n$", "Follow-up with test feedback"), (r"^orchestrator$", "Orchestrator call")):
        m = re.match(pattern, kind)
        if m:
            return label.format(*m.groups())
    return kind


def epoch_iso(value) -> str | None:
    return dt.datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds") if isinstance(value, (int, float)) else value


SETTINGS = ("order", "max_attempts", "compact_window", "image", "image_id", "host", "expected_version", "flags", "env",
            "test_command", "prompts_sha256", "retry_prompt_sha256", "agents_sha256", "interface_sha256",
            "test_hashes_sha256", "module_paths_from", "start_state_commit", "roles_allowed", "budget", "auto_resume",
            "limit_kinds")


def history_of(record: dict) -> dict:
    """Everything that happened to the run besides its calls: notes, decisions, cuts, waits, resumes, restores."""
    cuts = [{**c, "cut_at": epoch_iso(c.get("cut_at")), "resets_at": epoch_iso(c.get("resets_at"))}
            for c in record.get("limit_cuts") or []]
    return {"note": record.get("note"), "notes": record.get("notes"), "decisions": record.get("decisions"),
            "limit_cuts": cuts, "wait_s": record.get("wait_s"), "pauses": record.get("pauses"),
            "resumes": record.get("resumes"), "resumed_after_crash": record.get("resumed_after_crash"),
            "start_restored": record.get("start_restored"), "network_retries": record.get("network_retries"),
            "accounts_used": record.get("accounts_used")}


def measurements(record: dict, folder: Path | None = None) -> list[dict]:
    """The measurement folders of a run, newest decision first: the final checks (feedback and held-out tests) and
    the round checks (feedback tests only). Module mode: the final check of the whole project, then every module check
    in processing order with the module and its test scope, each followed by Iterative's inner rounds."""
    if record.get("mode") == "modules" and folder is not None:
        return module_measurements(record, folder)
    found: dict[str, dict] = {}
    names = {"best": "best result", "round1": "round 1", "last": "last round"}
    for name, facts in (record.get("final") or {}).items():
        folder = rel_folder(facts.get("folder"))
        if not folder:
            continue
        entry = found.setdefault(folder, {"folder": folder, "kind": "final", "round": facts.get("round"),
                                          "roles": [], "regressions": facts.get("regression_cases") or []})
        entry["roles"].append(names.get(name, name))
    for entry in record.get("rounds") or []:
        facts = entry.get("facts") or {}
        folder = rel_folder(facts.get("folder")) or f"rounds/r{entry.get('round')}"
        found.setdefault(folder, {"folder": folder, "kind": "round", "round": entry.get("round"), "roles": [],
                                  "regressions": facts.get("regression_cases") or [], "accepted": entry.get("accepted")})
    for entry in found.values():
        sets = "feedback and held-out tests" if entry["kind"] == "final" else "feedback tests"
        if entry["kind"] == "final":
            what = f"Final check of round {entry['round']}" if entry["round"] else "Final check"
        else:
            what = f"Round {entry['round']}"
        roles = f" ({', '.join(entry['roles'])})" if entry["roles"] else ""
        entry["label"] = f"{what}{roles}: {sets}"
    return sorted(found.values(), key=lambda e: (e["kind"] != "final", "best result" not in e["roles"],
                                                 -(e["round"] or 0)))


def module_measurements(record: dict, folder: Path) -> list[dict]:
    names = {"best": "kept result", "round1": "round 1", "last": "last check"}
    out, finals = [], {}
    for name, facts in (record.get("final") or {}).items():
        path = rel_folder(facts.get("folder"))
        if path:
            entry = finals.setdefault(path, {"folder": path, "kind": "final", "group": "final", "round": facts.get("round"),
                                             "roles": [], "regressions": facts.get("regression_cases") or []})
            entry["roles"].append(names.get(name, name))
    for entry in finals.values():
        entry["label"] = "Final check of the whole project, after all modules: all feedback and held-out tests"
        out.append(entry)
    checks = {(r.get("module"), r.get("attempt")): r for r in record.get("rounds") or [] if r.get("module") is not None}
    info = module_levels(folder, record)
    for position, no in enumerate(record.get("order") or [], 1):
        module = next((m for m in record.get("modules") or [] if m.get("no") == no), None)
        if not module:
            continue
        name, tests = module.get("name") or (info.get(no) or {}).get("name") or "", module.get("tests") or {}
        scope = {"cases": tests.get("cases"), "source": tests.get("source"), "modules": tests.get("modules"),
                 "note": tests.get("note")}
        for a in module.get("attempts") or []:
            k, check = a.get("attempt"), checks.get((no, a.get("attempt")))
            facts = (check or {}).get("facts") or {}
            path = rel_folder(facts.get("folder")) or f"modules/m{no:02d}/a{k}"
            where = f"{position}. Module {no} · {name}, attempt {k}"
            if (folder / path / "tests").is_dir():
                out.append({"folder": path, "kind": "round", "group": "module", "round": (check or {}).get("round"),
                            "module": no, "module_name": name, "position": position, "attempt": k, "roles": [],
                            "accepted": (check or {}).get("accepted"), "regressions": facts.get("regression_cases") or [],
                            "scope": scope, "label": f"{where} — module check ({tests.get('cases', '?')} module tests)"})
            for r in a.get("rounds") or []:
                rpath = rel_folder(r.get("folder"))
                if rpath and (folder / rpath / "tests").is_dir():
                    out.append({"folder": rpath, "kind": "round", "group": "inner_round", "round": r.get("round"),
                                "module": no, "module_name": name, "position": position, "attempt": k, "roles": [],
                                "accepted": r.get("accepted"), "regressions": [], "scope": scope,
                                "label": f"{where}, round {r.get('round')} — module tests"})
    return out


STATUS_ORDER = ("regression", "failed_unconfirmed", "missing", "still_failing", "fixed", "passed", "skipped")


def tests_view(folder: Path, measurement: str | None = None, cases_dir: Path = CASES_DIR) -> dict | None:
    """Every test case of one measurement of a run: its result at the start and after refactoring, what it checks
    and, where the JUnit report is on this computer, why it failed."""
    record = read_json(folder / "run.json")
    if not isinstance(record, dict):
        return None
    options = measurements(record, folder)
    chosen = next((m for m in options if m["folder"] == measurement), options[0] if options else None)
    out = {"measurements": options, "selected": chosen["folder"] if chosen else None, "cases": [], "counts": {},
           "messages_here": False, "start_known": False}
    if not chosen:
        return out
    mfolder = (folder / chosen["folder"]).resolve()
    if folder.resolve() not in mfolder.parents:
        return None
    after = read_cases_csv(mfolder / "tests" / "tests.csv")
    baseline = repo_path(record.get("baseline"))
    start = read_cases_csv(baseline / "tests.csv") if baseline else {}
    flaky = set()
    if baseline and (baseline / "flaky.txt").is_file():
        flaky = {line.split()[0] for line in read_text(baseline / "flaky.txt", 200_000).splitlines()
                 if line.strip() and not line.startswith("#")}
    messages: dict[str, str] = {}
    for name in ("tests", "repeat1", "repeat2"):
        for source in (junit_messages, log_messages):
            for cid, text in source(mfolder / name).items():
                messages.setdefault(cid, text)
    regressions = set(chosen.get("regressions") or [])
    catalog = case_catalog(cases_dir)
    cases = []
    for cid, row in after.items():
        before = (start.get(cid) or {}).get("result")
        result = row.get("result") or ""
        ok_now = result == "passed"
        if cid in regressions:
            status = "regression"
        elif result == "missing":
            status = "missing"
        elif result == "skipped":
            status = "skipped"
        elif ok_now:
            status = "fixed" if before and before != "passed" else "passed"
        elif before == "passed":
            status = "failed_unconfirmed"
        else:
            status = "still_failing"
        info = catalog.get(cid, {})
        cases.append({"case": cid, "module": row.get("module", ""), "table": row.get("table", ""),
                      "type": row.get("type", ""), "set": row.get("set", ""), "start": before, "after": result,
                      "status": status, "flaky": cid in flaky, "message": messages.get(cid, ""), **info})
    cases.sort(key=lambda c: (STATUS_ORDER.index(c["status"]), c["set"], c["case"]))
    counts: dict[str, dict] = {}
    for c in cases:
        bucket = counts.setdefault(c["set"], {"total": 0, **{k: 0 for k in STATUS_ORDER}})
        bucket["total"] += 1
        bucket[c["status"]] += 1
    out.update({"cases": cases, "counts": counts, "messages_here": bool(messages) or not any(
        c["status"] in ("regression", "failed_unconfirmed", "still_failing") for c in cases), "start_known": bool(start)})
    # how many tests this measurement ran out of the starting set: a module check runs a subset (D16)
    at_start = {s: sum(1 for row in start.values() if row.get("set") == s) for s in SETS}
    ran = {s: sum(1 for c in cases if c["set"] == s) for s in SETS}
    out["scope"] = {"group": chosen.get("group", chosen["kind"]), "label": chosen["label"], "ran": ran, "of": at_start,
                    **(chosen.get("scope") or {})}
    return out


def read_csv_rows(path: Path, limit: int = 100_000) -> list[dict]:
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            return [row for _, row in zip(range(limit), csv.DictReader(handle))]
    except (OSError, csv.Error):
        return []


def baselines(root: Path) -> list[dict]:
    """The measurements of the starting code: the final baselines, the trial baselines and every baseline a run used,
    with the runs that started from each."""
    found: dict[str, Path] = {}
    for kind in ("final", "trial"):
        base = REPO / "results" / "baseline" / kind
        for summary_file in sorted(base.glob("*/summary.json")) if base.is_dir() else []:
            found[summary_file.parent.resolve().as_posix()] = summary_file.parent
    used: dict[str, list[str]] = {}
    for folder in find_runs(root).values():
        record = read_json(folder / "run.json") or {}
        path = repo_path(record.get("baseline"))
        if path and (path / "summary.json").is_file():
            found.setdefault(path.resolve().as_posix(), path)
            used.setdefault(path.resolve().as_posix(), []).append(record.get("run_id"))
    out = []
    for key, path in found.items():
        summary = read_json(path / "summary.json") or {}
        try:
            name = path.resolve().relative_to(REPO.resolve()).as_posix()
        except ValueError:
            name = path.as_posix()
        rows = read_csv_rows(path / "tests.csv")
        tests = {s: sum(1 for r in rows if r.get("set") == s) for s in SETS}
        chars = {s: sum(1 for r in rows if r.get("set") == s and r.get("type") == "Characterization") for s in SETS}
        modules = [r for r in read_csv_rows(path / "modules.csv") if r.get("status", "generated") == "generated"]
        out.append({"id": name, "label": summary.get("label") or path.name, "code_sha": (summary.get("code_sha") or "")[:12],
                    "sloc": (summary.get("secondary") or {}).get("sloc"), "final": "/final/" in f"/{name}/",
                    "trial": "/trial/" in f"/{name}/", "modules": len(modules), "tests": tests, "characterization": chars,
                    "runs": sorted(used.get(key, [])), "measured_at": summary.get("started_at")})
    return sorted(out, key=lambda b: (not b["final"], b["trial"], b["label"]))


def smell_types(counts: dict, not_measured: list) -> list[dict]:
    """All 23 smell types of docs/smell-catalog.md with their status in this measurement: counted (with the count),
    measured as its own metric (S06, duplication) or not measured, with the tool or the reason from the catalog."""
    out = []
    for line in read_text(REPO / "docs" / "smell-catalog.md", 400_000).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and re.fullmatch(r"S\d\d", cells[0]) and not any(o["id"] == cells[0] for o in out):
            sid = cells[0]
            status = ("counted" if sid in (counts or {}) else "metric" if sid == "S06"
                      else "not_measured" if sid in (not_measured or []) else "other")
            out.append({"id": sid, "name": cells[1], "category": cells[2], "level": cells[3],
                        "tool": re.sub(r"\*\*|`", "", cells[5]), "status": status, "count": (counts or {}).get(sid)})
    return out


def baseline_facts(baseline_id: str) -> dict:
    """Size, the five metrics, smells, modules and tests of one starting code (for the pilot → full comparison)."""
    path = (REPO / baseline_id) if not Path(baseline_id).is_absolute() else Path(baseline_id)
    summary = read_json(path / "summary.json") or {}
    sec = summary.get("secondary") or {}
    tests = read_csv_rows(path / "tests.csv")
    modules = [r for r in read_csv_rows(path / "modules.csv") if r.get("status", "generated") == "generated"]
    return {"label": summary.get("label"), "sloc": sec.get("sloc"), "files": sec.get("files"), "functions": sec.get("cc_units"),
            "classes": sec.get("classes"), "clones": sec.get("clones"), "modules": len(modules), "tests": len(tests),
            "primary": summary.get("primary") or {}}


def growth(options: list[dict]) -> dict | None:
    """The pilot code (commit ce03f54) next to the full code (v0-ai-baseline): how the starting code grew."""
    pilot = next((b for b in options if b["code_sha"].startswith("ce03f54")), None)
    full = next((b for b in options if b["final"] and not b["label"].endswith("-ct")), None)
    if not pilot or not full:
        return None
    return {"pilot": baseline_facts(pilot["id"]), "full": baseline_facts(full["id"])}


def analyzer_view(root: Path, baseline_id: str | None) -> dict:
    """What the code quality analyzer measured on a starting code: size, the five metrics, smells by type and where
    they are, every module, the tests at the start and the tool versions."""
    options = baselines(root)
    # by default the starting code the most runs used (the full code with characterization tests), not the first one
    usual = max(options, key=lambda b: (len(b["runs"]), b["final"]), default=None)
    chosen = next((b for b in options if b["id"] == baseline_id), usual)
    if not chosen:
        return {"baselines": [], "selected": None}
    path = (REPO / chosen["id"]).resolve() if not Path(chosen["id"]).is_absolute() else Path(chosen["id"])
    summary = read_json(path / "summary.json") or {}
    sec = summary.get("secondary") or {}
    tests: dict[str, dict] = {}
    failing = []
    for row in read_csv_rows(path / "tests.csv"):
        bucket = tests.setdefault(row.get("set", ""), {"total": 0})
        bucket["total"] += 1
        bucket[row.get("result", "")] = bucket.get(row.get("result", ""), 0) + 1
        if row.get("result") not in ("passed", "skipped"):
            failing.append({"case": row.get("case"), "set": row.get("set"), "result": row.get("result"),
                            **case_catalog().get(row.get("case") or "", {})})
    smells = [{k: row.get(k) for k in ("s_id", "rule", "path", "unit", "line", "module_name")}
              for row in read_csv_rows(path / "smells.csv") if row.get("counted", "1") == "1"]
    modules = [{k: row.get(k) for k in ("module_no", "module_name", "level", "files", "sloc", "units", "mean_cc",
                                        "mean_cognitive", "mi_weighted", "smells", "smells_per_ksloc",
                                        "duplication_pct")}
               for row in read_csv_rows(path / "modules.csv") if row.get("status", "generated") == "generated"]
    # the processing order of the module runs from this code, and each module's change in those runs (final code)
    order, changes = [], {}
    runs = find_runs(root)
    for rid in chosen["runs"]:
        folder = next((f for f in runs.values() if f.name == rid), None)
        record = read_json(folder / "run.json") if folder else None
        if not record or record.get("mode") != "modules":
            continue
        order = order or record.get("order") or []
        if record.get("status") != "finished" or not record.get("valid"):
            continue
        final = (record.get("final") or {}).get("best") or {}
        after = module_rows(folder / rel_folder(final.get("folder")) / "analysis" / "modules.csv") if final.get("folder") else {}
        for no, row in after.items():
            before = next((m for m in modules if m["module_no"] == str(no)), None)
            if before:
                own_b, own_a = own_metrics({**before, "smells": before.get("smells")}), own_metrics(row)
                changes.setdefault(str(no), []).append({"run_id": rid, **{m: (own_a[m] - own_b[m]) if own_a.get(m) is not None
                                                        and own_b.get(m) is not None else None for m in PRIMARY}})
    def shown(p: Path) -> str:
        try:
            return p.resolve().relative_to(REPO.resolve()).as_posix()
        except ValueError:            # a baseline outside the repository (tests): its absolute path
            return p.as_posix()
    files = sorted(({"path": shown(p), "size": p.stat().st_size} for p in path.iterdir() if p.is_file()),
                   key=lambda f: f["path"]) if path.is_dir() else []
    return {"baselines": options, "selected": chosen["id"], "label": summary.get("label"), "growth": growth(options),
            "code_sha": summary.get("code_sha"), "measured_at": summary.get("started_at"),
            "primary": summary.get("primary"), "smell_counts": summary.get("smell_counts"),
            "size": {k: sec.get(k) for k in ("files", "sloc", "loc", "cc_units", "classes", "clones")},
            "not_measured": sec.get("not_measured"), "tools": summary.get("tool_versions"),
            "modules": modules, "smells": smells, "smells_total": len(smells), "tests": tests, "failing": failing,
            "smell_types": smell_types(summary.get("smell_counts") or {}, sec.get("not_measured") or []),
            "characterization": chosen["characterization"], "runs_from_here": chosen["runs"],
            "coverage": {k: v for k, v in (read_json(path / "coverage_summary.json") or {}).items() if k != "by_package"} or None,
            "flaky": [line for line in read_text(path / "flaky.txt", 200_000).splitlines() if line.strip() and not line.startswith("#")],
            "order": order, "module_changes": changes, "files": files}


def compare_approaches(summaries: list[dict]) -> dict:
    """Per approach: runs, valid runs, successes, mean change of the primary metrics, cost, time, window."""
    table = {}
    for approach in APPROACHES:
        runs = [s for s in summaries if s["approach"] == approach and s["status"] == "finished"]
        valid = [s for s in runs if s["valid"]]
        mean = lambda values: round(sum(values) / len(values), 4) if values else None  # noqa: E731
        table[approach] = {
            "runs": len(runs), "valid": len(valid),
            "success": sum(1 for s in valid if s["outcome"] == "success"),
            "outcomes": {o: sum(1 for s in runs if s["outcome"] == o) for o in
                         ("success", "no_improvement", "no_change", "failed", "invalid", "discarded_limit")},
            # a valid run that kept no round keeps the starting code: its change is 0, not "unknown"
            "deltas": {m: mean([s["deltas"][m] if isinstance(s["deltas"].get(m), (int, float)) else 0.0
                                for s in valid if s["status"] == "finished" and (
                                    isinstance(s["deltas"].get(m), (int, float)) or not s["accepted"])])
                       for m in PRIMARY},
            "usd": mean([s["usd"] for s in valid]), "claude_min": mean([s["claude_s"] / 60 for s in valid]),
            "window_used": mean([s["window"]["used"] for s in valid if isinstance(s["window"]["used"], (int, float))]),
        }
    return table


# --- comparison by scope (added keys only: compare_approaches above stays as it is) -------------------------------

SCOPES = {"analysis": "Analysis selection (ADR 006, same rule as scripts/stats.py)", "full": "All runs on the full code",
          "pilot_code": "Runs on the pilot code", "all": "All runs", "real": "Study runs only",
          "pilot": "Trial runs only"}
STATS_DIR = REPO / "results" / "analysis" / "week7" / "stats"


def in_scope(scope: str, s: dict, used: set[str]) -> bool:
    return {"analysis": lambda: s["run_id"] in used, "full": lambda: s["code"]["id"] == "full",
            "pilot_code": lambda: s["code"]["id"] == "pilot", "all": lambda: True, "real": lambda: not s["group"],
            "pilot": lambda: bool(s["group"])}[scope]()


def run_entry(s: dict, analysis_id: str | None) -> dict:
    return {"run_id": s["run_id"], "key": s["key"], "role": s["role"], "status": s["status"], "outcome": s["outcome"],
            "valid": s["valid"], "counted": s["status"] == "finished" and bool(s["valid"]),
            "success": s["outcome"] == "success", "analysis": s["run_id"] == analysis_id, "mode": s["mode"],
            "series": s["series"], "improvement_pct": s["improvement_pct"], "deltas": s["deltas"],
            "kept_metrics": s["kept_metrics"], "kept_source": s["kept_source"], "start_metrics": s["start_metrics"],
            "usd": s["usd"], "usd_lost": s["usd_lost"], "claude_s": s["claude_s"], "duration_s": s["duration_s"],
            "wait_s": s["wait_s"], "limit_cuts": s["limit_cuts"], "repetition": s["repetition"]}


def cost_log_totals() -> dict:
    """metrics/cost-log.csv by stage (generation, checks, pilots, the three approaches) and in total."""
    stages: dict[str, dict] = {}
    for row in read_csv_rows(REPO / "metrics" / "cost-log.csv"):
        entry = stages.setdefault(row.get("stage") or "?", {"usd": 0.0, "rows": 0})
        try:
            entry["usd"] += float(row.get("usd") or 0)
        except ValueError:
            pass
        entry["rows"] += 1
    return {"stages": {k: {"usd": round(v["usd"], 4), "rows": v["rows"]} for k, v in stages.items()},
            "total": round(sum(v["usd"] for v in stages.values()), 4), "source": "metrics/cost-log.csv"}


def week7_files(analysis_runs: dict) -> dict:
    """The committed Week 7 analysis (scripts/stats.py output): its tables, report, charts, and whether it was made
    from the same runs of the analysis as the live selection."""
    label = {"Single": "single", "Iterative": "iterative", "Multi-Agent": "multiagent"}
    committed = {label.get(r["approach"], r["approach"]): r["analysis_run"]
                 for r in read_csv_rows(STATS_DIR / "descriptive.csv") if r.get("analysis_run")}
    rel = lambda p: p.relative_to(REPO).as_posix()  # noqa: E731
    return {"report": rel(STATS_DIR / "report.md") if (STATS_DIR / "report.md").is_file() else None,
            "charts": [rel(p) for p in sorted((STATS_DIR / "charts").glob("*.svg"))],
            "other_reports": [rel(p) for p in (STATS_DIR.parent / "functional" / "report.md",
                                               STATS_DIR.parent / "stats-pilot" / "report.md") if p.is_file()],
            "analysis_runs": committed, "mismatch": bool(committed) and committed != analysis_runs,
            "levels": read_csv_rows(STATS_DIR / "levels.csv"),
            "module_comparison": read_csv_rows(STATS_DIR / "module_comparison.csv"),
            "module_pairs": read_csv_rows(STATS_DIR / "module_comparison_pairs.csv"),
            "wilcoxon_modules": read_csv_rows(STATS_DIR / "wilcoxon_modules.csv"),
            "quality_cost": read_csv_rows(STATS_DIR / "quality_cost.csv")}


def compare_view(summaries: list[dict], selection: dict, scope: str) -> dict:
    scope = scope if scope in SCOPES else "analysis"
    used = set(selection["used"])
    chosen = [s for s in summaries if in_scope(scope, s, used)]
    table = compare_approaches(chosen)               # today's numbers for the "Old view", unchanged
    for approach in APPROACHES:
        aid = selection["analysis_runs"].get(approach)
        rows = [run_entry(s, aid) for s in sorted(chosen, key=lambda s: s["run_id"]) if s["approach"] == approach]
        counted = [r for r in rows if r["counted"]]
        rng = {}
        for m in PRIMARY:
            vals = [r["improvement_pct"][m] for r in counted if r["improvement_pct"].get(m) is not None]
            rng[m] = {"min": min(vals), "max": max(vals), "n": len(vals)} if vals else {"min": None, "max": None, "n": 0}
        kept = [r for r in counted if r["kept_metrics"]]
        mean = lambda v: round(sum(v) / len(v), 4) if v else None  # noqa: E731
        # D15: the change of the kept result (a run that kept no round changed nothing), next to today's mean
        deltas_kept = {m: mean([r["kept_metrics"][m] - r["start_metrics"][m] for r in kept
                                if r["kept_metrics"].get(m) is not None and r["start_metrics"].get(m) is not None])
                       for m in PRIMARY}
        full = [s for s in summaries if s["approach"] == approach and s["code"]["id"] == "full"]
        spent = round(sum(s["usd"] or 0 for s in full), 4)
        successes = sum(1 for s in full if s["outcome"] == "success")
        table[approach].update({
            "runs_list": rows, "range": rng, "analysis": next((r for r in rows if r["analysis"]), None),
            "deltas_kept": deltas_kept,
            "effort": {"spent_full_code_usd": spent, "runs_full_code": len(full), "successful_full_code": successes,
                       "cost_per_success_usd": round(spent / successes, 4) if successes else None,
                       "limit_cuts_full_code": sum(s["limit_cuts"] for s in full),
                       "lost_full_code_usd": round(sum(s["usd_lost"] or 0 for s in full), 4),
                       "runs": [{"run_id": s["run_id"], "usd": s["usd"], "status": s["status"], "outcome": s["outcome"],
                                 "valid": s["valid"]} for s in sorted(full, key=lambda s: s["run_id"])]},
        })
    return {"scope": scope, "label": SCOPES[scope], "scopes": SCOPES, "n": len(chosen), "total": len(summaries),
            "left_out": [[s["run_id"], s["approach"], s["role"]["reason"] or s["role"]["label"]]
                         for s in summaries if not in_scope(scope, s, used)],
            "compare": table, "selection": selection, "cost_log": cost_log_totals(),
            "week7": week7_files(selection["analysis_runs"])}


def lock_info(lock: Path) -> dict | None:
    try:
        text = lock.read_text(encoding="utf-8")
    except OSError:
        return None
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return {"what": fields.get("what", ""), "start": fields.get("start", "")}


QUIET_S = 5 * 3600   # longer than any silence of a live engine: a Claude call (--call-timeout 4 h) and a wait


def last_sign_of_life(data: dict, folder: Path) -> dt.datetime | None:
    """The newest thing the engine wrote: its last event in run.json, or the stream of a Claude call (the engine
    writes no event while a call runs, but Claude Code writes its stream)."""
    times = []
    if data.get("last_event_at"):
        try:
            times.append(dt.datetime.fromisoformat(data["last_event_at"]))
        except ValueError:
            pass
    for stream in folder.glob("calls/*/stream.jsonl"):
        try:
            times.append(dt.datetime.fromtimestamp(stream.stat().st_mtime, dt.timezone.utc))
        except OSError:
            pass
    return max(times) if times else None


def mark_stopped(data: dict, lock: dict | None, folder: Path, now: dt.datetime | None = None) -> dict:
    """A run whose run.json still says ``running`` but whose engine was stopped from outside (by hand or a crash) will
    not finish: it is shown as ``stopped``. The engine is taken as alive while ``.run.lock`` names the run (last word
    of ``what``: ``run_modules.py multiagent mm01``) or while it wrote something in the last ``QUIET_S``; the lock
    alone is not enough, because the engine frees it during every Claude call and every wait (W13)."""
    if data.get("status") != "running" or (lock and lock["what"].split()[-1:] == [data["run_id"]]):
        return data
    last = last_sign_of_life(data, folder)
    now = now or dt.datetime.now(dt.timezone.utc)
    if last is not None and (now - last).total_seconds() <= QUIET_S:
        return data
    since = f"since {last.astimezone().strftime('%Y-%m-%d %H:%M')} " if last else ""
    data.update({"status": "stopped", "stop_reason": data.get("stop_reason") or (
        f"the engine has written nothing {since}(more than {QUIET_S // 3600} h), so it was stopped by hand or crashed "
        "and could not write the end of the run")})
    if "live" in data:
        data["live"] = None
    return data


# --- role in the analysis and relations between runs ---------------------------------------------------------------

def load_stats():
    """scripts/stats.py (standard library only): the dashboard selects the runs of the analysis with its functions."""
    spec = importlib.util.spec_from_file_location("experiment_stats", REPO / "scripts" / "stats.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STATS = load_stats()
ANALYSIS_SOURCE = "scripts/stats.py selection (ADR 006, addendum of 8 December)"
RELATIONS_FILE = "run-relations.csv"   # facts about runs that the records cannot give (copied from the ADRs)


def analysis_roles(root: Path) -> tuple[dict[str, dict], dict]:
    """Role of each run in the analysis, by the rule and defaults of scripts/stats.py: the rows of <root>/runs.csv are
    selected (start v0-ai-baseline, module mode, valid, not in NOT_MAIN_RUNS); each approach's first valid main run is
    its run of the analysis, its other runs give the range. Rows of the other runs.csv files (pilot, scale) are
    never used; they only get the reason why."""
    top = root / "runs.csv"
    used, left_out = STATS.select(STATS.read_rows([top]) if top.is_file() else [], REPO, "v0-ai-baseline", "modules",
                                  set(), set())
    other_used, other_left = STATS.select(STATS.read_rows(sorted(root.glob("*/runs.csv"))), REPO, "v0-ai-baseline",
                                          "modules", set(), set())
    left_out = left_out + other_left + [(r["run_id"], "not in the runs.csv of the analysis") for r in other_used]
    roles = {rid: {"kind": "left_out", "label": f"Not in the analysis: {reason}", "reason": reason,
                   "source": ANALYSIS_SOURCE} for rid, reason in left_out}
    analysis_runs = {}
    for approach in APPROACHES:
        members = [r for r in used if r["approach"] == approach]
        first = STATS.analysis_run(members)
        if first is None:
            continue
        analysis_runs[approach] = first["run_id"]
        for row in members:
            if row is first:
                role = {"kind": "analysis", "label": "Run of the analysis"}
            else:
                role = {"kind": "range", "label": f"{STATS.LABELS[approach]} range"}
            roles[row["run_id"]] = {**role, "reason": "", "source": ANALYSIS_SOURCE}
    selection = {"source": ANALYSIS_SOURCE, "used": [r["run_id"] for r in used], "analysis_runs": analysis_runs,
                 "left_out": [[rid, reason] for rid, reason in left_out]}
    return roles, selection


def role_of(run_id: str, status: str | None, roles: dict[str, dict]) -> dict:
    return roles.get(run_id) or {"kind": "no_row", "label": "Not in the analysis: no row in runs.csv",
                                 "reason": f"no row in runs.csv (status {status})", "source": ANALYSIS_SOURCE}


def read_relations(root: Path) -> dict[str, dict]:
    try:
        with (root / RELATIONS_FILE).open(newline="", encoding="utf-8") as handle:
            return {row["run_id"]: row for row in csv.DictReader(handle)}
    except OSError:
        return {}


def suffix_redo(run_id: str) -> str | None:
    """``m01c`` -> ``m01b``, ``sm01b`` -> ``sm01``: a letter after the number marks a run started again."""
    m = re.match(r"(.*\d)([b-z])$", run_id)
    if not m:
        return None
    return m[1] if m[2] == "b" else m[1] + chr(ord(m[2]) - 1)


def relations(ids: set[str], table: dict[str, dict]) -> dict[str, dict]:
    """``run_id -> {redo_of, redone_as, note, source}`` from run-relations.csv, else from the letter suffix."""
    redo_of = {}
    for rid in ids:
        given = (table.get(rid) or {}).get("redo_of") or ""
        redo_of[rid] = given or (suffix_redo(rid) if suffix_redo(rid) in ids else None)
    return {rid: {"redo_of": redo_of[rid], "redone_as": sorted(o for o in ids if redo_of[o] == rid),
                  "note": (table.get(rid) or {}).get("note") or "", "source": (table.get(rid) or {}).get("source") or ""}
            for rid in ids}


def placeholders(table: dict[str, dict], found_ids: set[str]) -> list[dict]:
    """Runs recorded only in the ADRs (mm02): no folder, no run.json, no runs.csv row."""
    return [{"key": f"{row['approach']}/{rid}", "run_id": rid, "approach": row["approach"], "group": "",
             "placeholder": True, "status": "recorded", "outcome": "invalid", "valid": False}
            for rid, row in table.items() if row.get("record") == "placeholder" and rid not in found_ids]


# --- notes, reports and files of a run (read-only; every path is checked to stay inside its folder) ----------------

PREVIEW_BYTES = 200_000
DOC_ROOTS = ("results/analysis/week7/", "results/check/week7/", "results/experiments/", "docs/",
             "metrics/cost-log.csv", "results/baseline/")
DOC_KINDS = {".md", ".csv", ".json", ".txt", ".svg", ".log", ".patch", ".diff"}


def inside(base: Path, relative: str) -> Path | None:
    """``base / relative`` when it is a file inside ``base`` after resolving ``..`` and links, else None."""
    if not relative or relative.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", relative):
        return None
    target = (base / relative).resolve()
    root = base.resolve()
    return target if root in target.parents and target.is_file() else None


def file_payload(path: Path, shown_as: str, raw: bool = False) -> dict:
    data = path.read_bytes()
    text = data[:None if raw else PREVIEW_BYTES].decode("utf-8", errors="replace")
    return {"path": shown_as, "size": len(data), "truncated": not raw and len(data) > PREVIEW_BYTES, "text": text}


def notes_of(folder: Path, root: Path) -> list[dict]:
    """Hand-written notes: the markdown files of the run folder and of the folders above it up to the experiment
    root (mm01/NOTE.md, im01/tur-analizi.md, pilot/pilot-ozeti.md)."""
    out, here = [], folder
    while True:
        for md in sorted(here.glob("*.md")):
            out.append(file_payload(md, md.relative_to(REPO).as_posix() if REPO in md.parents else md.name))
        if here == root or root not in here.parents:
            break
        here = here.parent
    return out


def reports_of(run_id: str) -> list[dict]:
    """Committed Week 7 reports that name this run: their path, title and how often the run is named."""
    pattern = re.compile(rf"(?<![\w-]){re.escape(run_id)}(?![\w-])")
    out = []
    for base in ("results/analysis/week7", "results/check/week7"):
        for path in sorted((REPO / base).rglob("*.md")):
            text = read_text(path, 2_000_000)
            hits = len(pattern.findall(text))
            if hits:
                title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")), path.name)
                out.append({"path": path.relative_to(REPO).as_posix(), "title": title, "mentions": hits})
    rows = [r for r in read_csv_rows(REPO / "results/analysis/week7/functional/runs.csv") if r.get("run_id") == run_id]
    if rows:
        out.append({"path": "results/analysis/week7/functional/runs.csv", "title": "Functional analysis, row of this run",
                    "mentions": len(rows), "rows": rows})
    return out


# --- web server --------------------------------------------------------------------------------------------------

class Dashboard:
    def __init__(self, root: Path, lock: Path, cases_dir: Path = CASES_DIR, tests_dir: Path = TESTS_DIR):
        self.root, self.lock, self.cases_dir, self.tests_dir = root, lock, cases_dir, tests_dir

    def context(self, found: dict[str, Path]) -> tuple[dict, dict, list[dict], dict]:
        """Roles, the selection, the placeholder runs and the relations of every run (folders and placeholders)."""
        roles, selection = analysis_roles(self.root)
        table = read_relations(self.root)
        found_ids = {PurePosixPath(key).name for key in found}
        held = placeholders(table, found_ids)
        links = relations(found_ids | {p["run_id"] for p in held}, table)
        for p in held:
            p.update({"role": role_of(p["run_id"], p["status"], roles), "relations": links[p["run_id"]]})
        return roles, selection, held, links

    @staticmethod
    def place(data: dict, roles: dict, links: dict) -> dict:
        data.update({"role": role_of(data["run_id"], data.get("status"), roles), "relations": links[data["run_id"]],
                     "placeholder": False})
        return data

    def runs(self, include: str) -> dict:
        found = find_runs(self.root)
        lock = lock_info(self.lock)
        roles, selection, held, links = self.context(found)
        summaries = [self.place(mark_stopped(s, lock, folder), roles, links)
                     for key, folder in found.items() if (s := summary(key, folder))]
        total = len(summaries)
        series = {s["run_id"]: s["series"] for s in summaries}
        for p in held:   # a run recorded only in the ADRs belongs where the run it redoes belongs (mm02: main)
            p["series"] = series.get(p["relations"]["redo_of"] or "", "main")
        if include == "real":
            summaries = [s for s in summaries if not s["group"]]
        elif include == "pilot":
            summaries = [s for s in summaries if s["group"]]
            held = []
        summaries.sort(key=lambda s: s.get("started_at") or "", reverse=True)
        return {"runs": summaries, "compare": compare_approaches(summaries), "lock": lock,
                "root": str(self.root), "placeholders": held, "selection": selection, "total": total}

    def run(self, key: str) -> dict | None:
        found = find_runs(self.root)
        folder = found.get(key)
        data = detail(key, folder) if folder else None
        if not data:
            return None
        roles, _, _, links = self.context(found)
        return self.place(mark_stopped(data, lock_info(self.lock), folder), roles, links)

    def analyzer(self, baseline_id: str | None) -> dict:
        return analyzer_view(self.root, baseline_id)

    def code(self, case: str, test_set: str) -> dict | None:
        return test_source(case, test_set, self.tests_dir)

    def tests(self, key: str, measurement: str | None) -> dict | None:
        folder = find_runs(self.root).get(key)
        return tests_view(folder, measurement, self.cases_dir) if folder else None

    def compare(self, scope: str) -> dict:
        """The comparison of the approaches over one scope of runs (default: the analysis selection)."""
        found = find_runs(self.root)
        lock = lock_info(self.lock)
        roles, selection, _, links = self.context(found)
        summaries = [self.place(mark_stopped(s, lock, folder), roles, links)
                     for key, folder in found.items() if (s := summary(key, folder))]
        return compare_view(summaries, selection, scope)

    def glossary(self) -> dict:
        """For the Guide: which module the tests of each test-ID prefix belong to (T-LOAN → module 5), counted in the
        starting code the most runs used, and the 29 modules with their level."""
        options = baselines(self.root)
        usual = max(options, key=lambda b: (len(b["runs"]), b["final"]), default=None)
        path = repo_path(usual["id"]) if usual else None
        prefixes: dict[str, dict] = {}
        for row in read_csv_rows(path / "tests.csv") if path else []:
            parts = (row.get("case") or "").split("-")
            if len(parts) > 2:
                entry = prefixes.setdefault(parts[1], {"prefix": parts[1], "cases": 0, "modules": {}})
                entry["cases"] += 1
                module = row.get("module") or "?"
                entry["modules"][module] = entry["modules"].get(module, 0) + 1
        modules = [{"no": r.get("module_no"), "name": r.get("module_name"), "level": r.get("level")}
                   for r in (read_csv_rows(path / "modules.csv") if path else []) if r.get("status", "generated") == "generated"]
        return {"baseline": usual["id"] if usual else None, "prefixes": sorted(prefixes.values(), key=lambda p: p["prefix"]),
                "modules": modules}

    def notes(self, key: str) -> dict | None:
        """The run's hand-written notes, the Week 7 reports that name it, and every file of its folder."""
        folder = find_runs(self.root).get(key)
        if not folder:
            return None
        record = read_json(folder / "run.json") or {}
        files = sorted(({"path": p.relative_to(folder).as_posix(), "size": p.stat().st_size}
                        for p in folder.rglob("*") if p.is_file()), key=lambda f: f["path"])
        return {"notes": notes_of(folder, self.root), "reports": reports_of(record.get("run_id", "")), "files": files}

    def file(self, key: str, path: str, raw: bool = False) -> dict | None:
        """One file of a run folder; None when the path leaves the folder or is not a file."""
        folder = find_runs(self.root).get(key)
        target = inside(folder, path) if folder else None
        return file_payload(target, path, raw) if target else None

    @staticmethod
    def doc(path: str, raw: bool = False) -> dict | None:
        """A committed report or decision record from the allow-list (DOC_ROOTS), read-only."""
        target = inside(REPO, path)
        if target is None:
            return None
        # the allow-list is checked on the resolved path, so "allowed/../other" cannot leave it
        shown = target.relative_to(REPO.resolve()).as_posix()
        if not shown.startswith(DOC_ROOTS) or target.suffix.lower() not in DOC_KINDS:
            return None
        return file_payload(target, shown, raw)


def handler_for(board: Dashboard):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # quiet
            pass

        def send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path == "/":
                self.send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif url.path == "/graph":
                self.send(200, GRAPH.encode("utf-8"), "text/html; charset=utf-8")
            elif url.path == "/api/runs":
                data = board.runs((query.get("include") or ["all"])[0])
                self.send(200, json.dumps(data).encode("utf-8"), "application/json")
            elif url.path == "/api/analyzer":
                data = board.analyzer((query.get("b") or [None])[0])
                self.send(200, json.dumps(data).encode("utf-8"), "application/json")
            elif url.path == "/api/testcode":
                data = board.code((query.get("case") or [""])[0], (query.get("set") or [""])[0])
                self.send(200 if data else 404, json.dumps(data or {"error": "no test code"}).encode("utf-8"),
                          "application/json")
            elif url.path == "/api/tests":
                data = board.tests((query.get("key") or [""])[0], (query.get("m") or [None])[0])
                if data is None:
                    self.send(404, b'{"error": "unknown run"}', "application/json")
                else:
                    self.send(200, json.dumps(data).encode("utf-8"), "application/json")
            elif url.path == "/api/glossary":
                self.send(200, json.dumps(board.glossary()).encode("utf-8"), "application/json")
            elif url.path == "/api/compare":
                data = board.compare((query.get("scope") or ["analysis"])[0])
                self.send(200, json.dumps(data).encode("utf-8"), "application/json")
            elif url.path in ("/api/notes", "/api/file", "/api/doc"):
                key, path = (query.get("key") or [""])[0], (query.get("path") or [""])[0]
                raw = (query.get("raw") or [""])[0] == "1"
                data = (board.notes(key) if url.path == "/api/notes" else board.file(key, path, raw)
                        if url.path == "/api/file" else board.doc(path, raw))
                if data is None:
                    self.send(404, b'{"error": "not found or not allowed"}', "application/json")
                elif raw and url.path != "/api/notes":
                    # the whole file, to read or save; never rendered by the page
                    name = PurePosixPath(data["path"]).name.replace('"', "")
                    body = data["text"].encode("utf-8")
                    svg = name.lower().endswith(".svg") and url.path == "/api/doc"
                    self.send_response(200)
                    # a committed chart is shown as an image; it may not run scripts or load anything
                    self.send_header("Content-Type", "image/svg+xml" if svg else "text/plain; charset=utf-8")
                    if svg:
                        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
                    self.send_header("Content-Disposition", f'inline; filename="{name}"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send(200, json.dumps(data).encode("utf-8"), "application/json")
            elif url.path == "/api/run":
                data = board.run((query.get("key") or [""])[0])
                if data is None:
                    self.send(404, b'{"error": "unknown run"}', "application/json")
                else:
                    self.send(200, json.dumps(data).encode("utf-8"), "application/json")
            else:
                self.send(404, b"not found", "text/plain")

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=str(REPO / "results" / "experiments"), help="folder the engine writes to")
    parser.add_argument("--lock-file", default=str(REPO / ".run.lock"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="do not open the page in the browser")
    args = parser.parse_args(argv)
    board = Dashboard(Path(args.root).resolve(), Path(args.lock_file).resolve())
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(board))
    url = f"http://localhost:{args.port}"
    print(f"Experiment dashboard on {url} (reading {board.root}); stop with Ctrl+C")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


PAGE = (Path(__file__).resolve().parent / "dashboard.html").read_text(encoding="utf-8") \
    if (Path(__file__).resolve().parent / "dashboard.html").is_file() else "<p>dashboard.html is missing</p>"
GRAPH = (Path(__file__).resolve().parent / "pipeline-graph.html").read_text(encoding="utf-8")     if (Path(__file__).resolve().parent / "pipeline-graph.html").is_file() else "<p>pipeline-graph.html is missing</p>"

if __name__ == "__main__":
    sys.exit(main())
