"""Design and logic rubric (docs/metrics.md, "Design and logic rubric"): sampling, code units, blind package, kappa.

    python scripts/rubric.py sample  [--modules 1-29] [--per-module 3] [--seed 20261204] [--out results/rubric]
    python scripts/rubric.py units   --sample results/rubric/sample.csv --code <folder with lms/> --label <name>
                                     [--tests dataset/lms/tests] [--out results/rubric/units]
    python scripts/rubric.py package --sample results/rubric/sample.csv --units <label>=<units folder> ...
                                     --out <rater package> --key <key.csv outside the package> [--seed ...]
    python scripts/rubric.py kappa   <scores of rater 1.csv> <scores of rater 2.csv> [--out kappa.csv]

1. ``sample`` draws ``--per-module`` requirement IDs at random from every module's case table with a fixed, recorded
   seed. Common requirements (LIB-TECH, LIB-COM, LIB-IF) and requirements with only static cases are not drawn.
2. ``units`` finds, for one version of the code, the application code that each sampled requirement's tests execute:
   ``run_tests.py --coverage`` on the sampled cases with coverage's dynamic context ``test_function``, then every
   executed line is widened to its whole function or method. Refactoring may split, merge or rename code, so a unit is
   defined by behaviour, not by name (docs/metrics.md). Run it inside the project's Docker image, like the tests.
   The tests also call other modules to prepare their data, so a unit of the documented rule is large (460-1,255
   lines for module 9 on the starting code). ``--own-module`` keeps only the files of the requirement's module
   (files.csv of the starting measurement); whether to use it is a team decision and must be recorded with the sample.
3. ``package`` mixes the units of all versions (the starting code and the results of the runs), gives every
   (requirement, version) pair a random code and writes the rater package: the code units under their codes, an empty
   score sheet and the rubric. The key (code -> version) goes to ``--key``, which must lie outside the package; it is
   not given to the raters until both have scored (blind scoring).
4. ``kappa`` compares the score sheets of the two raters: Cohen's kappa per dimension, unweighted and with quadratic
   weights (the scores 1-5 are ordered).

Standard library only; ``units`` also needs pytest and coverage (Docker image). Exit codes: 0 done, 2 usage error or
missing input, 3 the key would be inside the package. A unit that contains a version label as a whole word only gets a
warning (labels such as "baseline" can be ordinary words in the code).
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_tests  # noqa: E402  (TABLE_MODULES, COMMON_PREFIXES, CHAR_PREFIX, case_id)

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
    """module number -> requirement -> its case IDs (feedback and held-out only), from the case tables."""
    result: dict[str, dict[str, list[str]]] = {}
    for md in sorted(cases_dir.glob("*.md")):
        module = run_tests.TABLE_MODULES.get(md.stem.removeprefix(run_tests.CHAR_PREFIX))
        if module is None or not module.isdigit():
            continue
        for line in md.read_text(encoding="utf-8").splitlines():
            match = ROW.match(line)
            if not match:
                continue
            case, requirement, kind = match.group(1), match.group(2), match.group(3)
            if requirement.startswith(run_tests.COMMON_PREFIXES) or kind not in ("feedback", "held-out"):
                continue
            result.setdefault(module, {}).setdefault(requirement, []).append(case)
    return result


def draw(by_module: dict[str, dict[str, list[str]]], modules: set[str] | None, per_module: int,
         seed: int) -> list[dict]:
    rows = []
    for module in sorted(by_module, key=int):
        if modules is not None and module not in modules:
            continue
        rng = random.Random(f"{seed}-{module}")         # one stream per module: adding a module changes no other
        requirements = sorted(by_module[module])
        for requirement in sorted(rng.sample(requirements, min(per_module, len(requirements)))):
            rows.append({"module": module, "requirement": requirement,
                         "cases": " ".join(sorted(set(by_module[module][requirement]))), "seed": seed})
    return rows


def cmd_sample(args) -> int:
    by_module = requirements_by_module(Path(args.cases))
    rows = draw(by_module, parse_modules(args.modules), args.per_module, args.seed)
    if not rows:
        print("error: no requirement found", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_rows(out / "sample.csv", ["module", "requirement", "cases", "seed"], rows)
    print(f"{len(rows)} requirements from {len({r['module'] for r in rows})} modules (seed {args.seed}) "
          f"-> {out / 'sample.csv'}")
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

def rubric_text() -> str:
    lines = ["# Design and logic rubric: scoring instructions", "",
             "Score every code unit from 1 (poor) to 5 (good) on each of the five dimensions "
             "(docs/metrics.md, \"Design and logic rubric\"). A unit is the application code that the tests of "
             "one requirement execute; the files and line numbers are shown above each function.", "",
             "You do not know which version produced a unit, and the codes are random. Do not try to find out "
             "(for example from the repository's tags), and do not discuss scores with the other rater before "
             "both sheets are handed in.", "",
             "| Column | Dimension | 1 (poor) | 5 (good) |", "| --- | --- | --- | --- |"]
    lines += [f"| `{k}` | {v[0]} | {v[1]} | {v[2]} |" for k, v in DIMENSION_TEXT.items()]
    lines += ["", "Fill in `scores.csv`: your name in `rater`, one whole number 1-5 per dimension, and an optional "
              "short `note`. Leave no score empty. Units of the same requirement are in one folder, so you can "
              "compare them."]
    return "\n".join(lines) + "\n"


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
    key_rows, score_rows = [], []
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
    write_rows(out / "scores.csv", SCORE_COLUMNS, score_rows)
    (out / "README.md").write_text(rubric_text(), encoding="utf-8", newline="\n")
    key.parent.mkdir(parents=True, exist_ok=True)
    write_rows(key, ["code", "requirement", "module", "version"], key_rows)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print(f"{len(key_rows)} units ({len(sample)} requirements x {len(versions)} versions) -> {out}; key -> {key}")
    return 0


# --- 4. agreement --------------------------------------------------------------------------------------------------

def cohen_kappa(a: list[int], b: list[int], categories: list[int], weighted: bool) -> float | None:
    """Cohen's kappa of two raters; with ``weighted`` quadratic weights over the ordered categories."""
    n = len(a)
    if n == 0 or n != len(b):
        return None
    k = len(categories)
    index = {c: i for i, c in enumerate(categories)}
    def weight(i: int, j: int) -> float:
        if weighted:
            return 1 - ((i - j) / (k - 1)) ** 2 if k > 1 else 1.0
        return 1.0 if i == j else 0.0
    observed = sum(weight(index[x], index[y]) for x, y in zip(a, b)) / n
    pa = [sum(1 for x in a if x == c) / n for c in categories]
    pb = [sum(1 for y in b if y == c) / n for c in categories]
    expected = sum(pa[i] * pb[j] * weight(i, j) for i in range(k) for j in range(k))
    return None if expected == 1 else (observed - expected) / (1 - expected)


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


def cmd_kappa(args) -> int:
    try:
        first, second = read_scores(Path(args.rater1)), read_scores(Path(args.rater2))
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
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
    unscored = sorted(set(first) ^ set(second))
    for r in rows:
        print(f"{r['dimension']:15} n={r['units']:4}  kappa={_f(r['kappa'])}  quadratic={_f(r['kappa_quadratic'])}"
              f"  agreement={_f(r['exact_agreement'])}")
    if unscored:
        print(f"warning: {len(unscored)} unit(s) are on only one sheet", file=sys.stderr)
    if args.out:
        write_rows(Path(args.out), ["dimension", "units", "kappa", "kappa_quadratic", "exact_agreement"], rows)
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
    p = sub.add_parser("kappa", help="agreement of two raters")
    p.add_argument("rater1")
    p.add_argument("rater2")
    p.add_argument("--out", default="")
    args = parser.parse_args(argv)
    return {"sample": cmd_sample, "units": cmd_units, "package": cmd_package, "kappa": cmd_kappa}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
