"""Design and logic rubric (docs/metrics.md, "Design and logic rubric"): sampling, code units, blind packages, LLM
judge, kappa.

    python scripts/rubric.py sample  [--modules 1-29] [--per-module 3] [--seed 20261204] [--out results/rubric]
    python scripts/rubric.py units   --sample results/rubric/sample.csv --code <folder with lms/> --label <name>
                                     [--own-module] [--tests dataset/lms/tests] [--out results/rubric/units]
    python scripts/rubric.py package --sample results/rubric/sample.csv --units <label>=<units folder> ...
                                     --out <package> --key <key.csv outside the package> [--seed ...]
    python scripts/rubric.py human   --sample results/rubric/sample.csv [--modules-csv <starting modules.csv>]
                                     [--simple 2 --medium 4 --complex 4] [--seed ...] [--out results/rubric]
    python scripts/rubric.py subset  --package <LLM package> --sample results/rubric/human_sample.csv --out <package>
    python scripts/rubric.py judge   --package <LLM package> --out <judge folder> [--model claude-opus-5-5]
                                     [--effort high] [--env-file .env] [--dry-run]
    python scripts/rubric.py kappa   <scores of rater 1.csv> <scores of rater 2.csv> [--out kappa.csv]
    python scripts/rubric.py analyze [--scores results/rubric/judge/scores.csv] [--key results/rubric/key.csv]
                                     [--second results/rubric/judge-round2/scores.csv]
                                     [--out results/analysis/week7/rubric]

1. ``sample`` draws ``--per-module`` requirement IDs at random from every module's case table with a fixed, recorded
   seed. Common requirements (LIB-TECH, LIB-COM, LIB-IF) and requirements with only static cases are not drawn. A case
   that names several requirements ("LIB-FEE-01, LIB-COM-13") counts for the first, its own (the case ID's); a case
   of a characterization table counts for its requirement's own module. ``--exclude`` leaves requirements out of the
   draw (recorded in sample-excluded.txt), for example those whose tests execute no function of their own module.
2. ``units`` finds, for one version of the code, the application code that each sampled requirement's tests execute:
   ``run_tests.py --coverage`` on the sampled cases with coverage's dynamic context ``test_function``, then every
   executed line is widened to its whole function or method. Refactoring may split, merge or rename code, so a unit is
   defined by behaviour, not by name (docs/metrics.md). Run it inside the project's Docker image, like the tests.
   The tests also call other modules to prepare their data, so a unit of the documented rule is large (460-1,255
   lines for module 9 on the starting code). ``--own-module`` keeps only the files of the requirement's module
   (files.csv of the starting measurement); the team chose it on 8 December 2026 (ADR 006, addendum of that day).
3. ``package`` mixes the units of all versions (the starting code and the results of the runs), gives every
   (requirement, version) pair a random code and writes the package: the code units under their codes, an empty
   score sheet, ``lines.csv`` (lines per unit) and the rubric with the total number of lines. The key (code ->
   version) goes to ``--key``, which must lie outside the package; it is not given to anyone who scores (blind).
4. ``human`` draws the human raters' sample from inside the LLM sample, by complexity level (levels of the starting
   measurement's modules.csv): ``--simple``, ``--medium`` and ``--complex`` modules at random, one of each chosen
   module's sampled requirements. ``subset`` copies these requirements' folders out of the LLM package under the same
   codes, so the human package is part of the LLM package, the same key applies and the shared units can be compared
   directly.
5. ``judge`` lets the LLM judge score the package: one Claude Code call per requirement (the units of all versions of
   that requirement under their codes, as a rater sees them), in the Docker image with the account's ``--env-file``
   (passed to docker, never read), no tools and an empty working folder, so the judge sees nothing but the prompt.
   The answer must be JSON with a whole score 1-5 per dimension for every code. Writes ``raw/<requirement>.json``
   (the Claude Code result), ``scores.csv`` (rater = the model), ``prompt-template.md`` and ``judge.json`` (model,
   effort, Claude Code version, prompt hash, calls). A requirement with a raw result is not asked again, so a stopped
   judge can be started again; ``--dry-run`` writes the prompts and prints the command without calling Claude Code.
6. ``kappa`` compares two score sheets: Cohen's kappa per dimension, unweighted and with quadratic weights (the
   scores 1-5 are ordered). Only units on both sheets count, so the judge's sheet can be compared with a human sheet.
7. ``analyze`` unblinds the judge's scores with the key and compares the versions: means per version, dimension and
   complexity level; the main test with the modules as blocks (each module's mean over its sampled requirements;
   Friedman over the versions, then pairwise Wilcoxon signed-rank with Holm, the tests of stats.py); the same tests
   with the requirements as blocks (exploratory, requirements of one module are not independent); the kappa between
   the judge's two rounds (its self-consistency). Writes CSV tables and a report that calls the scores LLM-judge
   scores (ADR 006, addendum of 9 December 2026).

Standard library only; ``units`` also needs pytest and coverage (Docker image), ``judge`` needs docker and the image.
Exit codes: 0 done, 2 usage error or missing input, 3 the key would be inside the package, 4 the judge left
requirements without valid scores (usage limit, error or an answer that could not be read; start it again). A unit
that contains a version label as a whole word only gets a warning (labels such as "baseline" can be ordinary words).
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import os
import random
from fractions import Fraction
import re
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cost  # noqa: E402  (summarize: tokens and model of a Claude Code result)
import run_tests  # noqa: E402  (TABLE_MODULES, COMMON_PREFIXES, CHAR_PREFIX, case_id)
import stats  # noqa: E402  (friedman, wilcoxon, holm: the tests of the analysis of the runs)

DIMENSIONS = ("responsibility", "duplication", "abstraction", "error_handling", "readability")
DIMENSION_TEXT = {
    "responsibility": ("Responsibility distribution", "Business rule in the wrong class; one class does everything",
                       "Each class and function has one clear job"),
    "duplication": ("Redundant / duplicated logic", "Same check in several places; unnecessary conditions and "
                    "conversions", "Each rule lives in one place"),
    "abstraction": ("Appropriate abstraction", "No abstraction, or needless layers", "As much abstraction as needed"),
    "error_handling": ("Error handling", "Errors swallowed or handled inconsistently",
                       "Errors handled consistently and meaningfully"),
    "readability": ("Readability and naming", "Meaningless names; flow hard to follow",
                    "Names express intent; flow easy to follow"),
}
SCORE_COLUMNS = ["rater", "requirement", "code"] + list(DIMENSIONS) + ["note"]
ROW = re.compile(r"^\|\s*(T-[^|]+?)\s*\|\s*(LIB-[^|]+?)\s*\|.*\|\s*([a-z-]+)\s*\|\s*$")
COVERAGE_RC = "[run]\ndynamic_context = test_function\n"
DEFAULT_SEED = 20261204
NL = "\n"
BASELINE = REPO / "results" / "baseline" / "final" / "v0-ai-baseline-ct"
LINES_MARK = re.compile(r"^# lines (\d+)-(\d+)$", re.M)
JUDGE_MODEL = "claude-opus-5-5"            # decision of 8 December 2026 (ADR 006); the code was written by Sonnet 5.5
JUDGE_EFFORT = "high"
JUDGE_FLAGS = ("--safe-mode", "--permission-mode", "dontAsk", "--output-format", "json", "--tools", "")
LIMIT_PATTERN = re.compile(r"usage limit|session limit|weekly limit|hit your .{0,20}limit|rate.?limit|limit reached|"
                           r"quota|too many requests|\b429\b", re.I)


# --- 1. sampling ---------------------------------------------------------------------------------------------------

def parse_modules(text: str) -> set[str] | None:
    if not text:
        return None
    chosen: set[str] = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            chosen.update(str(n) for n in range(int(lo), int(hi) + 1))
        elif part:
            chosen.add(str(int(part)))
    return chosen


def requirements_by_module(cases_dir: Path) -> dict[str, dict[str, list[str]]]:
    """module number -> requirement -> its case IDs (feedback and held-out only), from the case tables.

    A requirement belongs to the module whose own table lists it. A characterization table (``char_<table>.md``) may
    name requirements of other modules (char_reports.md: the report requirements of messaging, programs, ...); such a
    case counts for the requirement's own module, so no requirement is in two modules."""
    rows: list[tuple[str, bool, str, str]] = []
    for md in sorted(cases_dir.glob("*.md")):
        module = run_tests.TABLE_MODULES.get(md.stem.removeprefix(run_tests.CHAR_PREFIX))
        if module is None or not module.isdigit():
            continue
        for line in md.read_text(encoding="utf-8").splitlines():
            match = ROW.match(line)
            if not match:
                continue
            case, kind = match.group(1), match.group(3)
            requirement = match.group(2).split(",")[0].strip()      # "LIB-FEE-01, LIB-COM-13": the case's own ID
            if requirement.startswith(run_tests.COMMON_PREFIXES) or kind not in ("feedback", "held-out"):
                continue
            rows.append((module, md.stem.startswith(run_tests.CHAR_PREFIX), requirement, case))
    owner = {requirement: module for module, char, requirement, _ in rows if not char}
    result: dict[str, dict[str, list[str]]] = {}
    for module, _, requirement, case in rows:
        result.setdefault(owner.get(requirement, module), {}).setdefault(requirement, []).append(case)
    return result


def draw(by_module: dict[str, dict[str, list[str]]], modules: set[str] | None, per_module: int,
         seed: int, exclude: set[str] = frozenset()) -> list[dict]:
    rows = []
    for module in sorted(by_module, key=int):
        if modules is not None and module not in modules:
            continue
        rng = random.Random(f"{seed}-{module}")         # one stream per module: adding a module changes no other
        requirements = sorted(set(by_module[module]) - set(exclude))
        for requirement in sorted(rng.sample(requirements, min(per_module, len(requirements)))):
            rows.append({"module": module, "requirement": requirement,
                         "cases": " ".join(sorted(set(by_module[module][requirement]))), "seed": seed})
    return rows


def cmd_sample(args) -> int:
    by_module = requirements_by_module(Path(args.cases))
    exclude = {r.strip() for r in args.exclude.split(",") if r.strip()}
    unknown = exclude - {r for reqs in by_module.values() for r in reqs}
    if unknown:
        print(f"error: --exclude names unknown requirements: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    rows = draw(by_module, parse_modules(args.modules), args.per_module, args.seed, exclude)
    if not rows:
        print("error: no requirement found", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_rows(out / "sample.csv", ["module", "requirement", "cases", "seed"], rows)
    print(f"{len(rows)} requirements from {len({r['module'] for r in rows})} modules (seed {args.seed}"
          + (f", left out: {', '.join(sorted(exclude))}" if exclude else "") + f") -> {out / 'sample.csv'}")
    if exclude:
        (out / "sample-excluded.txt").write_text(
            "Left out of the draw (their tests execute no function of their own module, so the unit would be "
            "empty):" + NL + "".join(r + NL for r in sorted(exclude)), encoding="utf-8", newline=NL)
    return 0


# --- 2. code units -------------------------------------------------------------------------------------------------

def read_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_rows(path: Path, header: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def relative_lms_path(path: str, code: Path | None = None) -> str | None:
    """``<code>/lms/loans/service.py`` -> ``lms/loans/service.py``; without ``code`` the last ``lms`` part counts
    (the code folder itself may lie under a folder called lms, as ``dataset/lms/generated`` does)."""
    p = Path(path)
    if code is not None:
        try:
            rel = p.resolve().relative_to(code.resolve()).as_posix()
            return rel if rel.startswith("lms/") else None
        except ValueError:
            pass
    parts = p.as_posix().split("/")
    if "lms" not in parts:
        return None
    last = len(parts) - 1 - parts[::-1].index("lms")
    return "/".join(parts[last:])


def executed_lines(coverage_json: dict, case_to_requirement: dict[str, str],
                   code: Path | None = None) -> dict[str, dict[str, set[int]]]:
    """requirement -> file -> lines executed inside the requirement's test functions (dynamic context)."""
    result: dict[str, dict[str, set[int]]] = {}
    for path, data in coverage_json.get("files", {}).items():
        rel = relative_lms_path(path, code)
        if rel is None:
            continue
        for line, contexts in data.get("contexts", {}).items():
            for context in contexts:
                if not context:
                    continue
                function = context.split("|", 1)[0].rsplit(".", 1)[-1]
                requirement = case_to_requirement.get(run_tests.case_id(function))
                if requirement:
                    result.setdefault(requirement, {}).setdefault(rel, set()).add(int(line))
    return result


def enclosing_blocks(source: str, lines: set[int]) -> list[tuple[int, int, str]]:
    """The innermost function or method around every line, as (first line incl. decorators, last line, name)."""
    tree = ast.parse(source)
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    blocks: dict[tuple[int, int], str] = {}
    for line in lines:
        around = [f for f in functions if f.lineno <= line <= (f.end_lineno or f.lineno)]
        if not around:
            continue
        inner = max(around, key=lambda f: f.lineno)
        start = min([inner.lineno] + [d.lineno for d in inner.decorator_list])
        blocks[(start, inner.end_lineno or inner.lineno)] = inner.name
    merged: list[tuple[int, int, str]] = []
    for (start, end), name in sorted(blocks.items()):
        if merged and start <= merged[-1][1]:                   # a nested function inside one already taken
            continue
        merged.append((start, end, name))
    return merged


def render_unit(code: Path, files: dict[str, set[int]]) -> tuple[str, int]:
    """The functions a requirement executes, file by file in path order; returns the text and its line count."""
    parts, count = [], 0
    for rel in sorted(files):
        path = code / rel
        if not path.is_file():
            continue
        source = path.read_text(encoding="utf-8")
        text_lines = source.splitlines()
        blocks = enclosing_blocks(source, files[rel])
        if not blocks:
            continue
        parts.append(f"# ===== {rel} =====")
        for start, end, _ in blocks:
            parts.append(f"# lines {start}-{end}")
            parts.extend(text_lines[start - 1:end])
            parts.append("")
            count += end - start + 1
    return "\n".join(parts) + "\n", count


def module_paths(files_csv: Path) -> dict[str, list[str]]:
    """module number -> its paths in lms/ (a package folder ``lms/x/`` or a single file), from the analyzer's
    files.csv; the same rule as experiments/modules.py."""
    paths: dict[str, set[str]] = {}
    for row in read_rows(files_csv):
        if not str(row.get("module_no", "")).isdigit():
            continue
        parts = row["path"].split("/")
        paths.setdefault(row["module_no"], set()).add(f"lms/{parts[0]}/" if len(parts) > 1 else f"lms/{row['path']}")
    return {k: sorted(v) for k, v in paths.items()}


def in_module(rel: str, paths: list[str]) -> bool:
    return any(rel.startswith(p) if p.endswith("/") else rel == p for p in paths)


def cmd_units(args) -> int:
    sample = read_rows(Path(args.sample))
    own = module_paths(Path(args.files_csv)) if args.own_module else None
    code, tests = Path(args.code).resolve(), Path(args.tests).resolve()
    if not (code / "lms").is_dir():
        print(f"error: {code} has no lms/ folder", file=sys.stderr)
        return 2
    case_to_requirement = {c: r["requirement"] for r in sample for c in r["cases"].split()}
    out = Path(args.out) / args.label
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "cases.txt").write_text("\n".join(sorted(case_to_requirement)) + "\n", encoding="utf-8")
        (tmp_path / "coveragerc").write_text(COVERAGE_RC, encoding="utf-8")
        env = dict(os.environ, COVERAGE_RCFILE=str(tmp_path / "coveragerc"))
        run = [sys.executable, str(Path(__file__).resolve().parent / "run_tests.py"), "--code", str(code),
               "--tests", str(tests), "--set", "both", "--cases", str(tmp_path / "cases.txt"), "--coverage",
               "--out", str(tmp_path / "tests")]
        proc = subprocess.run(run, env=env, capture_output=True, text=True, check=False)
        if proc.returncode not in (0, 1):                     # 1: some case failed; its code is still a unit
            print(proc.stdout + proc.stderr, file=sys.stderr)
            print(f"error: run_tests.py exited with {proc.returncode}", file=sys.stderr)
            return 2
        lines: dict[str, dict[str, set[int]]] = {}
        for data in sorted((tmp_path / "tests").glob("coverage-*.data")):
            report = tmp_path / f"{data.stem}.json"
            subprocess.run([sys.executable, "-m", "coverage", "json", f"--data-file={data}", "--show-contexts",
                            "-o", str(report)], env=env, capture_output=True, text=True, check=True)
            for requirement, files in executed_lines(json.loads(report.read_text(encoding="utf-8")),
                                                     case_to_requirement, code).items():
                for rel, found in files.items():
                    lines.setdefault(requirement, {}).setdefault(rel, set()).update(found)
    summary = []
    for row in sample:
        files = lines.get(row["requirement"], {})
        if own is not None:
            files = {rel: found for rel, found in files.items() if in_module(rel, own.get(row["module"], []))}
        text, count = render_unit(code, files)
        (out / f"{row['requirement']}.py.txt").write_text(text, encoding="utf-8", newline="\n")
        summary.append({"module": row["module"], "requirement": row["requirement"], "files": len(files),
                        "lines": count, "scope": "own module" if own is not None else "all executed code"})
    write_rows(out / "units.csv", ["module", "requirement", "files", "lines", "scope"], summary)
    empty = [s["requirement"] for s in summary if s["lines"] == 0]
    print(f"{len(summary)} units of {args.label} -> {out}" + (f"; empty: {', '.join(empty)}" if empty else ""))
    return 0


# --- 3. blind package ----------------------------------------------------------------------------------------------

def unit_lines(text: str) -> int:
    """Lines of code in a unit file: the sum of its ``# lines a-b`` blocks (the same count as units.csv)."""
    return sum(int(b) - int(a) + 1 for a, b in LINES_MARK.findall(text))


def rubric_text(units: int | None = None, lines: int | None = None) -> str:
    lines_out = ["# Design and logic rubric: scoring instructions", ""]
    if units is not None:
        lines_out += [f"This package has {units} units with {lines:,} lines of code in total (`lines.csv`).", ""]
    return "\n".join(lines_out) + _rubric_body()


def _rubric_body() -> str:
    lines = ["Score every code unit from 1 (poor) to 5 (good) on each of the five dimensions "
             "(docs/metrics.md, \"Design and logic rubric\"). A unit is the application code that the tests of "
             "one requirement execute; the files and line numbers are shown above each function.", "",
             "You do not know which version produced a unit, and the codes are random. Do not try to find out "
             "(for example from the repository's tags), and do not discuss scores with the other rater before "
             "both sheets are handed in. Read the code yourself and ask no AI tool while you score.", "",
             "| Column | Dimension | 1 (poor) | 5 (good) |", "| --- | --- | --- | --- |"]
    lines += [f"| `{k}` | {v[0]} | {v[1]} | {v[2]} |" for k, v in DIMENSION_TEXT.items()]
    lines += ["", "Fill in `scores.csv`: your name in `rater`, one whole number 1-5 per dimension, and an optional "
              "short `note`. Leave no score empty. Units of the same requirement are in one folder, so you can "
              "compare them."]
    return "\n".join(lines) + "\n"


def write_package_texts(out: Path, rows: list[dict]) -> int:
    """lines.csv and README.md of a package; rows have requirement, code and lines. Returns the total."""
    total = sum(r["lines"] for r in rows)
    write_rows(out / "lines.csv", ["requirement", "code", "lines"], rows)
    (out / "README.md").write_text(rubric_text(len(rows), total), encoding="utf-8", newline="\n")
    return total


def cmd_package(args) -> int:
    sample = read_rows(Path(args.sample))
    out, key = Path(args.out).resolve(), Path(args.key).resolve()
    if key == out or out in key.parents:
        print("error: the key must not be inside the rater package", file=sys.stderr)
        return 3
    versions: dict[str, Path] = {}
    for item in args.units:
        label, _, folder = item.partition("=")
        if not label or not folder or not Path(folder).is_dir():
            print(f"error: --units needs <label>=<existing folder>: {item}", file=sys.stderr)
            return 2
        versions[label] = Path(folder)
    rng = random.Random(args.seed)
    used_codes: set[str] = set()
    warnings: list[str] = []
    key_rows, score_rows, line_rows = [], [], []
    (out / "units").mkdir(parents=True, exist_ok=True)
    for row in sample:
        requirement = row["requirement"]
        entries = []
        for label, folder in versions.items():
            unit = folder / f"{requirement}.py.txt"
            if not unit.is_file():
                print(f"error: {unit} is missing", file=sys.stderr)
                return 2
            text = unit.read_text(encoding="utf-8")
            if re.search(rf"(?<![\w-]){re.escape(label)}(?![\w-])", text):
                warnings.append(f"{unit} contains the word {label!r}; check that it does not reveal the version")
            entries.append((label, text))
        rng.shuffle(entries)
        for label, text in entries:
            code = None
            while code is None or code in used_codes:
                code = "U" + "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
            used_codes.add(code)
            folder = out / "units" / requirement
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{code}.py.txt").write_text(text, encoding="utf-8", newline="\n")
            key_rows.append({"code": code, "requirement": requirement, "module": row["module"], "version": label})
            score_rows.append({"rater": "", "requirement": requirement, "code": code})
            line_rows.append({"requirement": requirement, "code": code, "lines": unit_lines(text)})
    write_rows(out / "scores.csv", SCORE_COLUMNS, score_rows)
    total = write_package_texts(out, line_rows)
    key.parent.mkdir(parents=True, exist_ok=True)
    write_rows(key, ["code", "requirement", "module", "version"], key_rows)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print(f"{len(key_rows)} units ({len(sample)} requirements x {len(versions)} versions), {total:,} lines -> {out}; "
          f"key -> {key}")
    return 0


# --- 4. human sample and its package ------------------------------------------------------------------------------

def module_levels(modules_csv: Path) -> dict[str, str]:
    """module number -> complexity level, from the analyzer's modules.csv of the starting measurement."""
    return {r["module_no"]: r["level"] for r in read_rows(modules_csv) if str(r.get("module_no", "")).isdigit()}


def draw_human(sample: list[dict], levels: dict[str, str], counts: dict[str, int], seed: int) -> list[dict]:
    """``counts[level]`` modules of each level at random, then one of each chosen module's requirements in ``sample``.
    Raises ValueError if a level has fewer sampled modules than asked."""
    by_module: dict[str, list[dict]] = {}
    for row in sample:
        by_module.setdefault(row["module"], []).append(row)
    chosen: list[dict] = []
    for level, count in counts.items():
        modules = sorted((m for m in by_module if levels.get(m) == level), key=int)
        if count > len(modules):
            raise ValueError(f"{count} {level} module(s) asked, the sample has {len(modules)}")
        for module in sorted(random.Random(f"{seed}-human-{level}").sample(modules, count), key=int):
            rows = sorted(by_module[module], key=lambda r: r["requirement"])
            row = random.Random(f"{seed}-human-{module}").choice(rows)
            chosen.append({**row, "level": level, "seed": seed})
    return sorted(chosen, key=lambda r: int(r["module"]))


def cmd_human(args) -> int:
    try:
        sample = read_rows(Path(args.sample))
        rows = draw_human(sample, module_levels(Path(args.modules_csv)),
                          {"simple": args.simple, "medium": args.medium, "complex": args.complex}, args.seed)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_rows(out / "human_sample.csv", ["module", "level", "requirement", "cases", "seed"], rows)
    print(f"{len(rows)} requirements for the human raters (seed {args.seed}): "
          + ", ".join(f"{r['module']} {r['requirement']}" for r in rows) + f" -> {out / 'human_sample.csv'}")
    return 0


def cmd_subset(args) -> int:
    package, out = Path(args.package).resolve(), Path(args.out).resolve()
    if out == package or package in out.parents or out in package.parents:
        print("error: --out must be a folder of its own, not inside or around --package", file=sys.stderr)
        return 2
    try:
        wanted = [r["requirement"] for r in read_rows(Path(args.sample))]
        scores = read_rows(package / "scores.csv")
        lines = {(r["requirement"], r["code"]): int(r["lines"]) for r in read_rows(package / "lines.csv")}
    except (OSError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    missing = [r for r in wanted if not (package / "units" / r).is_dir()]
    if missing:
        print(f"error: not in the package: {', '.join(missing)}", file=sys.stderr)
        return 2
    score_rows, line_rows = [], []
    for requirement in wanted:
        target = out / "units" / requirement
        target.mkdir(parents=True, exist_ok=True)
        for unit in sorted((package / "units" / requirement).glob("*.py.txt")):
            (target / unit.name).write_text(unit.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        for row in scores:
            if row["requirement"] == requirement:
                score_rows.append({"rater": "", "requirement": requirement, "code": row["code"]})
                line_rows.append({"requirement": requirement, "code": row["code"],
                                  "lines": lines[(requirement, row["code"])]})
    write_rows(out / "scores.csv", SCORE_COLUMNS, score_rows)
    total = write_package_texts(out, line_rows)
    print(f"{len(score_rows)} units of {len(wanted)} requirements, {total:,} lines per rater -> {out} "
          "(same codes and key as the LLM package)")
    return 0


# --- 5. LLM judge --------------------------------------------------------------------------------------------------

JUDGE_PROMPT = """You are scoring the design of Python code. Below are {count} code units, each shown under its code \
name. All units implement the same requirement of the same application ({requirement}). A unit is the application \
code that the tests of this requirement execute; the file names and line numbers are shown above each function. You \
do not know where a unit comes from, and you must not guess it.

Score every unit from 1 (poor) to 5 (good) on each of the five dimensions below. Judge each unit on its own merits; \
you may compare the units with each other.

{dimensions}

Answer with JSON only, no other text, in exactly this form:

{{"units": [{{"code": "<code name>", "responsibility": <1-5>, "duplication": <1-5>, "abstraction": <1-5>, \
"error_handling": <1-5>, "readability": <1-5>, "note": "<one short sentence>"}}, ...]}}

Give exactly one entry for each of these codes: {codes}. Every score is a whole number from 1 to 5.

{units}
"""


def judge_dimensions() -> str:
    return "\n".join(f"- {k} ({v[0]}): 1 = {v[1]}; 5 = {v[2]}." for k, v in DIMENSION_TEXT.items())


def judge_prompt(requirement: str, units: list[tuple[str, str]]) -> str:
    body = "\n".join(f"===== UNIT {code} =====\n{text.rstrip()}\n===== END OF UNIT {code} =====\n"
                     for code, text in units)
    return JUDGE_PROMPT.format(count=len(units), requirement=requirement, dimensions=judge_dimensions(),
                               codes=", ".join(code for code, _ in units), units=body)


def judge_template() -> str:
    """The prompt with its placeholders; its hash is recorded in judge.json."""
    return JUDGE_PROMPT.replace("{dimensions}", judge_dimensions())


def parse_judge(text: str, codes: list[str]) -> dict[str, dict]:
    """The scores of a judge answer (JSON, possibly inside a ``` fence); raises ValueError if anything is missing."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    data = json.loads(text[start:end + 1])
    result: dict[str, dict] = {}
    for entry in data.get("units") or []:
        code = str(entry.get("code", "")).strip()
        if code not in codes or code in result:
            raise ValueError(f"unknown or repeated code {code!r}")
        values = {}
        for d in DIMENSIONS:
            value = entry.get(d)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
                raise ValueError(f"{code} / {d}: {value!r} is not a whole number 1-5")
            values[d] = value
        values["note"] = " ".join(str(entry.get("note") or "").split())
        result[code] = values
    missing = [c for c in codes if c not in result]
    if missing:
        raise ValueError(f"no scores for {', '.join(missing)}")
    return result


def judge_command(args, workdir: Path, session: Path) -> list[str]:
    claude = ["claude", "-p", "--model", args.model, "--effort", args.effort, *JUDGE_FLAGS]
    if args.claude_command:
        return [*args.claude_command.split(), *claude[1:]]
    return ["docker", "run", "--rm", "-i", "--env-file", str(Path(args.env_file).resolve()),
            "-e", "CLAUDE_CONFIG_DIR=/session", "-e", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1",
            "-v", f"{workdir}:/work", "-v", f"{session}:/session", "-w", "/work", args.image, *claude]


def claude_version(args) -> str:
    """``claude --version`` in the same image (or of --claude-command); recorded in judge.json."""
    cmd = ([*args.claude_command.split(), "--version"] if args.claude_command
           else ["docker", "run", "--rm", args.image, "claude", "--version"])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip()


def judge_call(args, prompt: str) -> tuple[dict | None, str]:
    """One Claude Code call with the prompt on stdin, in an empty working folder; returns (result JSON, stderr)."""
    with tempfile.TemporaryDirectory() as tmp:
        workdir, session = Path(tmp) / "work", Path(tmp) / "session"
        workdir.mkdir()
        session.mkdir()
        cwd = workdir if args.claude_command else None
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(session)) if args.claude_command else None
        try:
            proc = subprocess.run(judge_command(args, workdir, session), input=prompt, capture_output=True,
                                  text=True, encoding="utf-8", timeout=args.timeout, cwd=cwd, env=env, check=False)
        except subprocess.TimeoutExpired:
            return None, f"timeout after {args.timeout} s"
    try:
        return json.loads(proc.stdout), proc.stderr
    except json.JSONDecodeError:
        return None, (proc.stderr or proc.stdout)[-2000:]


def call_entry(result: dict, prompt: str, model: str, seconds: float | None, at: str | None) -> dict:
    """Record of one judge call. ``seconds`` None: the entry is rebuilt from a saved answer after an interrupted
    run; its time is then Claude Code's own duration_ms and the moment of the call is unknown."""
    summary = cost.summarize(result, expected_model=model)
    entry = {"prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(), "seconds": seconds, "at": at,
             "models": sorted(result.get("modelUsage") or {}), "problems": summary.get("note", ""),
             "output_tokens": summary.get("output_tokens"), "usd_list_price": summary.get("usd")}
    if seconds is None:
        duration = result.get("duration_ms")
        entry["seconds"] = round(duration / 1000, 1) if isinstance(duration, (int, float)) else None
        entry["recovered_from_answer"] = True
    return entry


def cmd_judge(args) -> int:
    package, out = Path(args.package).resolve(), Path(args.out).resolve()
    if out == package or package in out.parents:
        print("error: --out must lie outside the package", file=sys.stderr)
        return 2
    if not args.claude_command and not args.dry_run and not Path(args.env_file).is_file():
        print(f"error: --env-file {args.env_file} not found (it is passed to docker, never read)", file=sys.stderr)
        return 2
    try:
        rows = read_rows(package / "scores.csv")
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    codes_by_requirement: dict[str, list[str]] = {}
    for row in rows:
        codes_by_requirement.setdefault(row["requirement"], []).append(row["code"])
    only = set(args.requirements.split(",")) if args.requirements else None
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    (out / "prompt-template.md").write_text(judge_template(), encoding="utf-8", newline="\n")
    record_path = out / "judge.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.is_file() else {"calls": {}}
    record.update({"model": args.model, "effort": args.effort, "flags": list(JUDGE_FLAGS), "package": str(package),
                   "prompt_template_sha256": hashlib.sha256(judge_template().encode("utf-8")).hexdigest(),
                   "image": None if args.claude_command else args.image})
    if args.account:
        record["account"] = args.account
    if not args.dry_run:
        record["claude_code_version"] = claude_version(args)

    def save_record() -> None:
        """judge.json after every call, so an interrupted run keeps the record of the calls made so far."""
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                               newline="\n")

    scores: dict[str, dict[str, dict]] = {}
    failed: list[str] = []
    selected = [r for r in codes_by_requirement if only is None or r in only]
    for number, requirement in enumerate(selected, 1):
        codes = codes_by_requirement[requirement]
        units = [(c, (package / "units" / requirement / f"{c}.py.txt").read_text(encoding="utf-8")) for c in codes]
        prompt = judge_prompt(requirement, units)
        if args.dry_run:
            (raw / f"{requirement}.prompt.txt").write_text(prompt, encoding="utf-8", newline="\n")
            continue
        raw_file = raw / f"{requirement}.json"
        progress = f"[{number}/{len(selected)}] {requirement}"
        if raw_file.is_file():
            result = json.loads(raw_file.read_text(encoding="utf-8"))
            if "models" not in record["calls"].get(requirement, {}):
                # answer saved by a run that was interrupted before it wrote judge.json: record it from the answer
                record["calls"][requirement] = call_entry(result, prompt, args.model, None, None)
                save_record()
            print(f"{progress}: already scored", flush=True)
        else:
            print(f"{progress}: asking {args.model} ...", end=" ", flush=True)
            started = time.monotonic()
            result, stderr = judge_call(args, prompt)
            seconds = round(time.monotonic() - started, 1)
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            print(f"{seconds} s", flush=True)
            if result is None:
                entry = {"prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(), "seconds": seconds,
                         "at": at}
                entry["error"] = ("usage limit: " if LIMIT_PATTERN.search(stderr or "") else "") + stderr.strip()[-500:]
                record["calls"][requirement] = entry
                save_record()
                failed.append(requirement)
                print(f"{requirement}: no result ({entry['error'][:120]})", file=sys.stderr)
                if LIMIT_PATTERN.search(stderr or ""):
                    break
                continue
            record["calls"][requirement] = call_entry(result, prompt, args.model, seconds, at)
            if result.get("is_error") or result.get("subtype") != "success":
                save_record()
                failed.append(requirement)
                print(f"{requirement}: the call returned an error; not saved, start the judge again", file=sys.stderr)
                if result.get("api_error_status") == 429 or LIMIT_PATTERN.search(str(result.get("result") or "")):
                    break
                continue
            raw_file.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                                newline="\n")
            save_record()
        try:
            scores[requirement] = parse_judge(str(result.get("result") or ""), codes)
        except (ValueError, json.JSONDecodeError) as exc:
            failed.append(requirement)
            record["calls"].setdefault(requirement, {})["unreadable"] = str(exc)
            raw_file.replace(raw / f"{requirement}.unreadable.json")      # asked again on the next start
            print(f"{requirement}: answer not usable ({exc}); asked again on the next start", file=sys.stderr)
    if args.dry_run:
        print(f"dry run: prompts in {raw}; command: "
              + " ".join(judge_command(args, Path("<empty folder>"), Path("<empty folder>"))))
        return 0
    score_rows = [{"rater": args.model, "requirement": r, "code": c, **scores[r][c]}
                  for r in codes_by_requirement if r in scores for c in codes_by_requirement[r]]
    write_rows(out / "scores.csv", SCORE_COLUMNS, score_rows)
    record["scored_requirements"] = sorted(scores)
    record["failed_requirements"] = sorted(set(failed))
    save_record()
    todo = [r for r in selected if r not in scores]
    print(f"{len(score_rows)} units of {len(scores)} requirements scored by {args.model} -> {out / 'scores.csv'}"
          + (f"; {len(todo)} requirement(s) left, start the judge again" if todo else ""))
    return 4 if todo else 0


# --- 6. agreement --------------------------------------------------------------------------------------------------

def cohen_kappa(a: list[int], b: list[int], categories: list[int], weighted: bool) -> float | None:
    """Cohen's kappa of two raters; with ``weighted`` quadratic weights over the ordered categories. Computed with
    exact fractions, so the result does not depend on the Python version (sum() of floats changed in 3.12)."""
    n = len(a)
    if n == 0 or n != len(b):
        return None
    k = len(categories)
    index = {c: i for i, c in enumerate(categories)}
    def weight(i: int, j: int) -> Fraction:
        if weighted:
            return 1 - Fraction(i - j, k - 1) ** 2 if k > 1 else Fraction(1)
        return Fraction(1 if i == j else 0)
    observed = sum((weight(index[x], index[y]) for x, y in zip(a, b)), Fraction(0)) / n
    pa = [Fraction(sum(1 for x in a if x == c), n) for c in categories]
    pb = [Fraction(sum(1 for y in b if y == c), n) for c in categories]
    expected = sum((pa[i] * pb[j] * weight(i, j) for i in range(k) for j in range(k)), Fraction(0))
    return None if expected == 1 else float((observed - expected) / (1 - expected))


def read_scores(path: Path) -> dict[tuple[str, str], dict[str, int]]:
    scores = {}
    for row in read_rows(path):
        values = {}
        for d in DIMENSIONS:
            text = (row.get(d) or "").strip()
            if text:
                value = int(text)
                if not 1 <= value <= 5:
                    raise ValueError(f"{path}: score {value} of {row['code']} / {d} is outside 1-5")
                values[d] = value
        scores[(row["requirement"], row["code"])] = values
    return scores


KAPPA_COLUMNS = ["dimension", "units", "kappa", "kappa_quadratic", "exact_agreement"]


def cmd_kappa(args) -> int:
    try:
        first, second = read_scores(Path(args.rater1)), read_scores(Path(args.rater2))
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    rows = agreement(first, second)
    unscored = sorted(set(first) ^ set(second))
    for r in rows:
        print(f"{r['dimension']:15} n={r['units']:4}  kappa={_f(r['kappa'])}  quadratic={_f(r['kappa_quadratic'])}"
              f"  agreement={_f(r['exact_agreement'])}")
    if unscored:
        print(f"warning: {len(unscored)} unit(s) are on only one sheet", file=sys.stderr)
    if args.out:
        write_rows(Path(args.out), KAPPA_COLUMNS, rows)
    return 0


def agreement(first: dict, second: dict) -> list[dict]:
    """Cohen's kappa per dimension and pooled over the dimensions, on the units of both sheets."""
    rows = []
    pooled_a: list[int] = []
    pooled_b: list[int] = []
    for d in DIMENSIONS:
        keys = sorted(k for k in first if k in second and d in first[k] and d in second[k])
        a, b = [first[k][d] for k in keys], [second[k][d] for k in keys]
        pooled_a += a
        pooled_b += b
        rows.append({"dimension": d, "units": len(keys),
                     "kappa": cohen_kappa(a, b, [1, 2, 3, 4, 5], False),
                     "kappa_quadratic": cohen_kappa(a, b, [1, 2, 3, 4, 5], True),
                     "exact_agreement": sum(x == y for x, y in zip(a, b)) / len(a) if a else None})
    rows.append({"dimension": "all", "units": len(pooled_a),
                 "kappa": cohen_kappa(pooled_a, pooled_b, [1, 2, 3, 4, 5], False),
                 "kappa_quadratic": cohen_kappa(pooled_a, pooled_b, [1, 2, 3, 4, 5], True),
                 "exact_agreement": sum(x == y for x, y in zip(pooled_a, pooled_b)) / len(pooled_a)
                 if pooled_a else None})
    return rows


# --- 7. analysis ---------------------------------------------------------------------------------------------------

VERSION_LABELS = {"baseline": "Starting code", "sm02": "Single", "im01": "Iterative", "mm03": "Multi-Agent"}
SCORES = DIMENSIONS + ("mean",)
LEVELS = ("simple", "medium", "complex")


def unblind(scores: dict, key: list[dict], levels: dict[str, str]) -> list[dict]:
    """One row per scored unit: requirement, module, level, version, code, the five scores and their mean."""
    by_code = {r["code"]: r for r in key}
    units = []
    for (requirement, code), values in sorted(scores.items()):
        if code not in by_code:
            raise ValueError(f"code {code} is not in the key")
        if set(values) != set(DIMENSIONS):
            raise ValueError(f"{code} has no score for {', '.join(sorted(set(DIMENSIONS) - set(values)))}")
        k = by_code[code]
        if k["requirement"] != requirement:
            raise ValueError(f"code {code} belongs to {k['requirement']} in the key, not to {requirement}")
        units.append({"requirement": requirement, "module": k["module"], "level": levels.get(k["module"], ""),
                      "version": k["version"], "code": code, **values,
                      "mean": sum(values.values()) / len(DIMENSIONS)})
    return units


def _exact(units: list[dict], score: str) -> Fraction | None:
    """Mean of a score over units as an exact fraction of the integer scores. A float sum depends on the order of the
    additions and, since Python 3.12, on sum()'s compensated summation, so equal means (3.8 and 3.8000000000000003)
    and equal differences would no longer tie in the ranks of the Friedman and Wilcoxon tests."""
    if not units:
        return None
    dims = DIMENSIONS if score == "mean" else (score,)
    return Fraction(sum(u[d] for u in units for d in dims), len(units) * len(dims))


def _float(value: Fraction | None) -> float | None:
    return None if value is None else float(value)


def blocks_of(units: list[dict], field: str, versions: list[str]) -> dict[str, dict[str, dict[str, float]]]:
    """block (requirement or module) -> version -> score -> mean over the block's units of that version. Only
    blocks with units of every version are kept (complete blocks, as the Friedman test needs)."""
    groups: dict[str, dict[str, list[dict]]] = {}
    for u in units:
        groups.setdefault(u[field], {}).setdefault(u["version"], []).append(u)
    return {b: {v: {s: _exact(by_version[v], s) for s in SCORES} for v in versions}
            for b, by_version in groups.items() if all(v in by_version for v in versions)}


def block_tests(blocks: dict, versions: list[str], layer: str) -> tuple[list[dict], list[dict]]:
    """Friedman test over the versions (blocks as blocks) and pairwise Wilcoxon signed-rank tests with the Holm
    correction over the pairs of a score."""
    order = sorted(blocks, key=lambda b: (0, int(b), "") if b.isdigit() else (1, 0, b))
    friedman_rows, pair_rows = [], []
    pairs = [(a, b) for i, a in enumerate(versions) for b in versions[i + 1:]]
    for s in SCORES:
        f = stats.friedman([[blocks[b][v][s] for v in versions] for b in order])
        friedman_rows.append({"layer": layer, "score": s, "blocks": len(order), "friedman_q": f["q"], "p": f["p"],
                              "p_method": f["p_method"]})
        results = []
        for a, b in pairs:
            xa, xb = [blocks[k][a][s] for k in order], [blocks[k][b][s] for k in order]
            w = stats.wilcoxon(xa, xb)
            results.append({"layer": layer, "score": s, "a": a, "b": b, "blocks": len(order),
                            "a_higher": sum(x > y for x, y in zip(xa, xb)),
                            "b_higher": sum(y > x for x, y in zip(xa, xb)),
                            "median_b_minus_a": _float(statistics.median(y - x for x, y in zip(xa, xb))),
                            "w_plus": w["w_plus"], "p": w["p"], "p_method": w["p_method"]})
        for r, adjusted in zip(results, stats.holm([r["p"] for r in results])):
            r["p_holm"] = adjusted
        pair_rows += results
    return friedman_rows, pair_rows


def _n(value, digits: int = 2) -> str:
    if value is None or value == "":
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _p(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:.3f}" if value >= 0.001 else f"{value:.1e}"


def _table(header: list[str], rows: list[list]) -> list[str]:
    return (["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] +
            ["| " + " | ".join(_n(c) for c in row) + " |" for row in rows])


def _shown(path: str) -> str:
    """A path as the report shows it: relative to the repository when it lies inside, with forward slashes."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def cmd_analyze(args) -> int:
    versions = [v.strip() for v in args.versions.split(",") if v.strip()]
    try:
        scores = read_scores(Path(args.scores))
        key = read_rows(Path(args.key))
        levels = module_levels(Path(args.modules_csv))
        units = unblind(scores, key, levels)
        second = read_scores(Path(args.second)) if args.second else None
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    missing = sorted({u["version"] for u in units} - set(versions))
    if missing or len(versions) < 2:
        print(f"error: --versions must name every version of the key ({', '.join(missing) or 'at least two'})",
              file=sys.stderr)
        return 2
    label = {v: VERSION_LABELS.get(v, v) for v in versions}
    name = {v: f"{label[v]} ({v})" if label[v] != v else v for v in versions}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_rows(out / "unit_scores.csv", ["requirement", "module", "level", "version", "code"] + list(SCORES), units)

    version_rows = []
    for v in versions:
        us = [u for u in units if u["version"] == v]
        version_rows.append({"version": v, "approach": label[v], "units": len(us),
                             **{f"mean_{s}": _float(_exact(us, s)) for s in SCORES},
                             "median_unit_mean": statistics.median(u["mean"] for u in us) if us else None})
    write_rows(out / "versions.csv", ["version", "approach", "units"] + [f"mean_{s}" for s in SCORES] +
               ["median_unit_mean"], version_rows)

    level_rows = []
    for level in LEVELS:
        for v in versions:
            us = [u for u in units if u["version"] == v and u["level"] == level]
            if us:
                level_rows.append({"level": level, "version": v, "approach": label[v],
                                   "modules": len({u["module"] for u in us}), "units": len(us),
                                   **{f"mean_{s}": _float(_exact(us, s)) for s in SCORES}})
    write_rows(out / "levels.csv", ["level", "version", "approach", "modules", "units"] +
               [f"mean_{s}" for s in SCORES], level_rows)

    modules = blocks_of(units, "module", versions)
    module_rows = [{"module": m, "level": levels.get(m, ""), "version": v,
                    **{s: _float(x) for s, x in modules[m][v].items()}}
                   for m in sorted(modules, key=int) for v in versions]
    write_rows(out / "modules.csv", ["module", "level", "version"] + list(SCORES), module_rows)
    friedman_rows, pair_rows = block_tests(modules, versions, "module")
    requirements = blocks_of(units, "requirement", versions)
    f2, p2 = block_tests(requirements, versions, "requirement")
    friedman_rows += f2
    pair_rows += p2
    write_rows(out / "friedman.csv", ["layer", "score", "blocks", "friedman_q", "p", "p_method"], friedman_rows)
    write_rows(out / "pairwise.csv", ["layer", "score", "a", "b", "blocks", "a_higher", "b_higher",
                                      "median_b_minus_a", "w_plus", "p", "p_method", "p_holm"], pair_rows)
    kappa_rows = agreement(scores, second) if second is not None else []
    if kappa_rows:
        write_rows(out / "consistency.csv", KAPPA_COLUMNS, kappa_rows)

    record_path = Path(args.scores).parent / "judge.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.is_file() else {}
    model = record.get("model") or (read_rows(Path(args.scores))[0].get("rater") if units else "")
    pretty = {s: s.replace("_", " ") for s in SCORES}
    pretty["mean"] = "mean of the five"
    report = [
        "# Design and logic rubric: scores of the LLM judge", "",
        f"**These are scores of an LLM judge ({model}), not human scores.** The rubric was scored only by the judge "
        "(`scripts/rubric.py judge`; ADR 006, addendum of 9 December 2026); the judge is from the family of the "
        "model that wrote the code, and no human score checks it (ADR 006, threats 10 and 11).", "",
        f"Sources: scores `{_shown(args.scores)}`, key `{_shown(args.key)}`, levels `{_shown(args.modules_csv)}`"
        + (f", second round `{_shown(args.second)}`" if args.second else "") + ". "
        f"{len(units)} units = {len(requirements)} requirements × {len(versions)} versions, in {len(modules)} "
        "modules. Scale 1–5, higher is better; \"mean of the five\" is the mean of a unit's five dimensions."]
    if record:
        calls = record.get("calls", {}).values()
        usd = sum(c.get("usd_list_price") or 0 for c in calls)
        report += ["", f"Judge: `{record.get('model')}`, effort `{record.get('effort')}`, Claude Code "
                   f"{record.get('claude_code_version', '–')}, account label `{record.get('account', '–')}`; "
                   f"{len(record.get('scored_requirements', []))} requirements scored, "
                   f"{len(record.get('failed_requirements', []))} failed; {usd:.2f} USD at list price."]
    ranked = sorted(version_rows, key=lambda r: -(r["mean_mean"] or 0))
    main_pairs = [r for r in pair_rows if r["layer"] == "module" and r["score"] == "mean"]
    clear = [r for r in main_pairs if r["p_holm"] is not None and r["p_holm"] < 0.05]
    unclear = [r for r in main_pairs if r not in clear]

    def pair_text(r: dict) -> str:
        high, low = (r["b"], r["a"]) if r["b_higher"] >= r["a_higher"] else (r["a"], r["b"])
        return f"{label[high]} over {label[low]} (p Holm {_p(r['p_holm'])})"

    report += ["", "## Summary", "",
               "- Mean of the five dimensions: " + ", ".join(f"{name[r['version']]} {_n(r['mean_mean'])}"
                                                             for r in ranked) + ".",
               "- Main test (modules as blocks, mean of the five), differences with p Holm < 0.05: "
               + ("; ".join(pair_text(r) for r in clear) or "none") + "."
               + (" Not clear: " + "; ".join(f"{label[r['a']]} – {label[r['b']]} (p Holm {_p(r['p_holm'])})"
                                             for r in unclear) + "." if unclear else "")]
    if kappa_rows:
        pooled = kappa_rows[-1]
        report += [f"- Self-consistency of the judge over {pooled['units']} scores: kappa {_n(pooled['kappa'])}, "
                   f"quadratic {_n(pooled['kappa_quadratic'])}."]
    report += ["", "## Versions", ""]
    report += _table(["Version", "Units"] + [pretty[s] for s in SCORES] + ["Median (unit mean)"],
                     [[name[r["version"]], r["units"]] + [r[f"mean_{s}"] for s in SCORES] + [r["median_unit_mean"]]
                      for r in version_rows])
    report += ["", "## Complexity levels (mean of the five)", "",
               "Levels of the starting measurement's modules.csv. The simple level has two modules and is "
               "descriptive only (ADR 003, D3).", ""]
    report += _table(["Level", "Modules", "Units per version"] + [name[v] for v in versions],
                     [[level, next(r["modules"] for r in level_rows if r["level"] == level),
                       next(r["units"] for r in level_rows if r["level"] == level)] +
                      [next((r["mean_mean"] for r in level_rows if r["level"] == level and r["version"] == v), None)
                       for v in versions]
                      for level in LEVELS if any(r["level"] == level for r in level_rows)])

    def tests_section(layer: str) -> list[str]:
        lines = _table(["Score", "Blocks", "Friedman Q", "p"],
                       [[pretty[r["score"]], r["blocks"], r["friedman_q"], _p(r["p"])]
                        for r in friedman_rows if r["layer"] == layer])
        lines += ["", "Pairs (Wilcoxon signed-rank; Holm over the pairs of a score):", ""]
        lines += _table(["Score", "A – B", "A higher", "B higher", "Median B − A", "p", "p Holm"],
                        [[pretty[r["score"]], f"{label[r['a']]} – {label[r['b']]}", r["a_higher"], r["b_higher"],
                          r["median_b_minus_a"], _p(r["p"]), _p(r["p_holm"])]
                         for r in pair_rows if r["layer"] == layer])
        return lines

    report += ["", "## Main test: modules as blocks", "",
               f"Each module's value is the mean over its sampled requirements' units of a version; the {len(modules)} "
               "modules are the blocks of a Friedman test over the versions, followed by Wilcoxon signed-rank tests "
               "of each pair with the Holm correction. Modules are refactored in one run and depend on each other, "
               "so the p-values describe this sample of code, not a population of runs (one run per approach).", ""]
    report += tests_section("module")
    report += ["", "## Requirement level (exploratory)", "",
               f"The same tests with the {len(requirements)} requirements as blocks. Requirements of one module are "
               "not independent, so these p-values are exploratory and the module level is the main test.", ""]
    report += tests_section("requirement")
    if kappa_rows:
        report += ["", "## Consistency of the judge", "",
                   "Cohen's kappa between the judge's two rounds on the units scored twice (separate calls). This "
                   "is the judge's self-consistency, not agreement between raters.", ""]
        report += _table(["Dimension", "Units", "Kappa", "Quadratic kappa", "Exact agreement"],
                         [[r["dimension"].replace("_", " "), r["units"], r["kappa"], r["kappa_quadratic"],
                           r["exact_agreement"]] for r in kappa_rows])
    report += ["", "## Files", "", "`unit_scores.csv` (unblinded scores), `versions.csv`, `levels.csv`, "
               "`modules.csv` (module means), `friedman.csv` and `pairwise.csv` (layer `module` and "
               "`requirement`)" + (", `consistency.csv`" if kappa_rows else "") + "."]
    (out / args.report).write_text("\n".join(report) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(units)} units, {len(modules)} modules -> {out / args.report}")
    return 0


def _f(value: float | None) -> str:
    return "–" if value is None else f"{value:.3f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("sample", help="draw the requirements")
    p.add_argument("--cases", default=str(REPO / "dataset" / "lms" / "tests" / "cases"))
    p.add_argument("--modules", default="", help="e.g. 1-29 or 1-14 (default: every module with a case table)")
    p.add_argument("--per-module", type=int, default=3)
    p.add_argument("--exclude", default="", help="requirements not to draw, comma-separated (recorded in "
                   "sample-excluded.txt), e.g. those whose own-module unit is empty")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--out", default=str(REPO / "results" / "rubric"))
    p = sub.add_parser("units", help="extract the code units of one version")
    p.add_argument("--sample", required=True)
    p.add_argument("--code", required=True, help="folder that contains lms/")
    p.add_argument("--label", required=True, help="name of the version, for example baseline or a run ID")
    p.add_argument("--tests", default=str(REPO / "dataset" / "lms" / "tests"))
    p.add_argument("--out", default=str(REPO / "results" / "rubric" / "units"))
    p.add_argument("--own-module", action="store_true",
                   help="keep only the files of the requirement's own module (not the documented rule; see the "
                        "module docstring)")
    p.add_argument("--files-csv", default=str(REPO / "results" / "baseline" / "final" / "v0-ai-baseline-ct" /
                                              "files.csv"), help="module of every file, for --own-module")
    p = sub.add_parser("package", help="build the blind rater package and the key")
    p.add_argument("--sample", required=True)
    p.add_argument("--units", action="append", required=True, help="<label>=<units folder>, repeatable")
    p.add_argument("--out", required=True)
    p.add_argument("--key", required=True, help="key file; must be outside --out")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p = sub.add_parser("human", help="draw the human raters' requirements by level, from inside the LLM sample")
    p.add_argument("--sample", required=True, help="sample.csv of the LLM layer")
    p.add_argument("--modules-csv", default=str(BASELINE / "modules.csv"), help="level of every module")
    p.add_argument("--simple", type=int, default=2)
    p.add_argument("--medium", type=int, default=4)
    p.add_argument("--complex", type=int, default=4)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--out", default=str(REPO / "results" / "rubric"))
    p = sub.add_parser("subset", help="copy the human raters' requirements out of the LLM package")
    p.add_argument("--package", required=True, help="the LLM package (output of package)")
    p.add_argument("--sample", required=True, help="human_sample.csv")
    p.add_argument("--out", required=True)
    p = sub.add_parser("judge", help="let the LLM judge score a package")
    p.add_argument("--package", required=True)
    p.add_argument("--out", required=True, help="folder for raw results, scores.csv and judge.json")
    p.add_argument("--model", default=JUDGE_MODEL)
    p.add_argument("--effort", default=JUDGE_EFFORT)
    p.add_argument("--image", default="refactoring-env")
    p.add_argument("--env-file", default=str(REPO / ".env"), help="token file of the account, passed to docker "
                   "(never read)")
    p.add_argument("--claude-command", default="", help="run this command instead of claude in docker (tests)")
    p.add_argument("--timeout", type=int, default=1800, help="seconds per call")
    p.add_argument("--requirements", default="", help="only these requirements, comma-separated")
    p.add_argument("--account", default="", help="label of the account the judge runs with, written to judge.json "
                   "(a name, never the token)")
    p.add_argument("--dry-run", action="store_true", help="write the prompts, call nothing")
    p = sub.add_parser("kappa", help="agreement of two raters")
    p.add_argument("rater1")
    p.add_argument("rater2")
    p.add_argument("--out", default="")
    p = sub.add_parser("analyze", help="unblind the judge's scores and compare the versions")
    rubric_dir = REPO / "results" / "rubric"
    p.add_argument("--scores", default=str(rubric_dir / "judge" / "scores.csv"))
    p.add_argument("--key", default=str(rubric_dir / "key.csv"))
    p.add_argument("--second", default=str(rubric_dir / "judge-round2" / "scores.csv"),
                   help="scores of the second round, for the judge's consistency ('' for none)")
    p.add_argument("--modules-csv", default=str(BASELINE / "modules.csv"), help="level of every module")
    p.add_argument("--versions", default=",".join(VERSION_LABELS), help="versions in the order of the tables")
    p.add_argument("--out", default=str(REPO / "results" / "analysis" / "week7" / "rubric"))
    p.add_argument("--report", default="rubric-week7.md", help="file name of the report in --out")
    args = parser.parse_args(argv)
    return {"sample": cmd_sample, "units": cmd_units, "package": cmd_package, "human": cmd_human,
            "subset": cmd_subset, "judge": cmd_judge, "kappa": cmd_kappa, "analyze": cmd_analyze}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
