"""Week 7 statistics: compares Single, Iterative and Multi-Agent over their runs (docs/metrics.md, section 5).

    python scripts/stats.py [--runs-csv results/experiments/runs.csv ...] [--start-ref v0-ai-baseline]
        [--mode modules|single-piece|any] [--include ID,...] [--exclude ID,...] [--seed 20261204]
        [--bootstrap 10000] [--min-runs 5] [--out results/analysis/week7/stats]

One run is one observation (unit of analysis, docs/metrics.md 5). Of several rows of one run ID the last one counts
(``--rejudge-run`` adds a row). Only valid runs (``valid=true``) that started from ``--start-ref`` are used. Runs in
``NOT_MAIN_RUNS`` are valid but are not one of the five main runs of their approach; they are left out unless
``--include`` names them.

**Run of the analysis.** Each approach is represented by its first valid main run (lowest ``repetition``, then
``started_at``); the other runs of an approach give its range (minimum to maximum). This is the design of the decision
of 8 December 2026 (ADR 006, addendum: one run per approach). The run-level tests below need several runs per
approach: they are computed and reported only when every approach has at least ``--min-runs`` runs (default 5, the
number of K5); otherwise the report says so and gives the descriptive comparison only.

Per primary metric (the change from the start to the kept code, ``<metric>_best_delta``; in module mode the kept code
is the final code, ADR 006 M-d) and per cost measure:

- descriptive values per approach: the value of the run of the analysis, n, median, quartiles, minimum, maximum,
  95 % bootstrap interval of the median (only with ``--min-runs`` runs);
- Kruskal-Wallis test over the approaches (exact permutation p up to ``EXACT_LIMIT`` arrangements, otherwise a
  Monte Carlo permutation p with the fixed seed; the chi-square approximation is given next to it);
- pairwise Mann-Whitney U tests (exact or Monte Carlo permutation p, two-sided) with the Holm correction over the three
  pairs of a metric, and Cliff's delta with its magnitude (Romano et al. 2006 thresholds 0.147, 0.33, 0.474);
- the success rate of each approach (``run_successful``).

From the analyzer files of each run (``final/analysis``) and of its starting measurement (``baseline`` column):

- the change of mean CC, mean cognitive complexity, weighted MI and duplication per complexity level (simple, medium,
  complex; ``levels.csv``, rows "module mean"; item 2 of the Week 7 comparison list);
- a Wilcoxon signed-rank test per run on the module values before and after (``modules.csv``; exact for up to
  ``WILCOXON_EXACT`` modules, otherwise the normal approximation). Module values are not independent (docs/metrics.md
  5); the test is descriptive;
- the approaches compared on the same modules: the change of each module (final minus start) in the run of the
  analysis of each approach, a Friedman test over the modules (chi-square approximation with ties) and pairwise
  Wilcoxon signed-rank tests on the module changes with the Holm correction over the pairs. Exploratory, for the same
  reason (``module_comparison.csv``).

Quality against cost (item 6): the percent improvement of every primary metric next to the cost in USD and the Claude
time of each run.

Writes Markdown (``report.md``), CSV tables and SVG charts into ``--out``. Only reads the records; no Docker, no Claude,
no network. Standard library only, so it runs on the host. Exit codes: 0 done, 2 usage error or no run selected.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import random
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APPROACHES = ("single", "iterative", "multiagent")
# Valid runs in runs.csv that are not main runs (ADR 006, threat 5): left out unless --include names them.
NOT_MAIN_RUNS = {"sm01b": "not a main run (prompts before M-e/M-f, ADR 006 threat 5)"}
LABELS = {"single": "Single", "iterative": "Iterative", "multiagent": "Multi-Agent"}
PRIMARY = ("mean_cc", "mean_cognitive", "mi_weighted", "duplication_pct", "smell_count")
HIGHER_IS_BETTER = {"mi_weighted"}
METRIC_LABELS = {"mean_cc": "Mean CC", "mean_cognitive": "Mean cognitive complexity", "mi_weighted": "Weighted MI",
                 "duplication_pct": "Duplication", "smell_count": "Smell count"}
COST = {"usd_raw": "Cost (USD, list price)", "claude_s": "Claude time (s)", "duration_s": "Run time (s)",
        "output_tokens": "Output tokens"}
LEVELS = ("simple", "medium", "complex")
LEVEL_METRICS = ("mean_cc", "mean_cognitive", "mi_weighted", "duplication_pct")
EXACT_LIMIT = 1_000_000       # permutation arrangements enumerated exactly
MONTE_CARLO = 20_000          # permutations drawn when there are more
WILCOXON_EXACT = 20           # modules up to which the signed-rank p is exact
ALPHA = 0.05
CLIFF_THRESHOLDS = ((0.147, "negligible"), (0.33, "small"), (0.474, "medium"))
MIN_RUNS = 5                  # runs per approach before the run-level tests are reported (ADR 006, K5)
DEFAULT_RUNS = ["results/experiments/runs.csv"]
DEFAULT_OUT = "results/analysis/week7/stats"


# --- statistics ----------------------------------------------------------------------------------------------------

def ranks(values: list[float]) -> list[float]:
    """Mid-ranks (1-based); tied values get the mean of their ranks."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    result = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            result[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return result


def tie_term(values: list[float]) -> float:
    """Sum of t^3 - t over the groups of tied values."""
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return float(sum(t ** 3 - t for t in counts.values()))


def quantile(values: list[float], q: float) -> float:
    """Linear interpolation between order statistics (the default of most packages, type 7)."""
    data = sorted(values)
    if len(data) == 1:
        return data[0]
    pos = (len(data) - 1) * q
    low = math.floor(pos)
    high = min(low + 1, len(data) - 1)
    return data[low] + (data[high] - data[low]) * (pos - low)


def bootstrap_median_ci(values: list[float], samples: int, rng: random.Random,
                        level: float = 0.95) -> tuple[float, float] | None:
    """Percentile interval of the median from ``samples`` resamples; None with fewer than 2 values."""
    if len(values) < 2:
        return None
    n = len(values)
    medians = sorted(statistics.median(rng.choices(values, k=n)) for _ in range(samples))
    tail = (1 - level) / 2
    return quantile(medians, tail), quantile(medians, 1 - tail)


def kruskal_h(groups: list[list[float]]) -> float | None:
    """Kruskal-Wallis H with the tie correction; None if every value is the same."""
    pooled = [v for g in groups for v in g]
    n = len(pooled)
    r = ranks(pooled)
    h, start = 0.0, 0
    for g in groups:
        rank_sum = sum(r[start:start + len(g)])
        h += rank_sum ** 2 / len(g)
        start += len(g)
    h = 12 / (n * (n + 1)) * h - 3 * (n + 1)
    correction = 1 - tie_term(pooled) / (n ** 3 - n)
    return None if correction == 0 else h / correction


def regularized_gamma_q(a: float, x: float) -> float:
    """Q(a, x) = 1 - P(a, x), the upper regularized incomplete gamma function (series / continued fraction)."""
    if x <= 0:
        return 1.0
    if x < a + 1:
        term = total = 1 / a
        k = a
        for _ in range(10_000):
            k += 1
            term *= x / k
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return 1 - total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    b, c, d = x + 1 - a, 1 / 1e-300, 1 / (x + 1 - a)
    h = d
    for i in range(1, 10_000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_sf(x: float, df: int) -> float:
    return regularized_gamma_q(df / 2, x / 2)


def arrangements(sizes: list[int]) -> int:
    total, left = 1, sum(sizes)
    for s in sizes:
        total *= math.comb(left, s)
        left -= s
    return total


def _group_rank_sums(sizes: list[int], r: list[float]):
    """Every split of the pooled ranks into groups of ``sizes``, as a tuple of rank sums (exact enumeration)."""
    def split(indices: tuple[int, ...], rest_sizes: list[int]):
        if len(rest_sizes) == 1:
            yield (sum(r[i] for i in indices),)
            return
        for chosen in itertools.combinations(indices, rest_sizes[0]):
            taken = set(chosen)
            left = tuple(i for i in indices if i not in taken)
            head = sum(r[i] for i in chosen)
            for tail in split(left, rest_sizes[1:]):
                yield (head,) + tail
    yield from split(tuple(range(len(r))), sizes)


def kruskal_wallis(groups: list[list[float]], rng: random.Random) -> dict:
    """H, its permutation p (exact or Monte Carlo) and the chi-square approximation."""
    groups = [g for g in groups if g]
    result = {"groups": len(groups), "n": sum(len(g) for g in groups), "h": None, "p": None, "p_method": "",
              "p_chi2": None}
    if len(groups) < 2 or result["n"] <= len(groups):
        result["p_method"] = "not enough runs"
        return result
    h = kruskal_h(groups)
    if h is None:
        result["p_method"] = "all values equal"
        return result
    result["h"] = h
    result["p_chi2"] = chi2_sf(h, len(groups) - 1)
    pooled = [v for g in groups for v in g]
    n = len(pooled)
    r = ranks(pooled)
    sizes = [len(g) for g in groups]
    correction = 1 - tie_term(pooled) / (n ** 3 - n)

    def h_of(sums) -> float:
        return (12 / (n * (n + 1)) * sum(s ** 2 / k for s, k in zip(sums, sizes)) - 3 * (n + 1)) / correction

    eps = 1e-9 * max(1.0, abs(h))
    total = arrangements(sizes)
    if total <= EXACT_LIMIT:
        hits = sum(1 for sums in _group_rank_sums(sizes, r) if h_of(sums) >= h - eps)
        result["p"], result["p_method"] = hits / total, f"exact ({total} arrangements)"
    else:
        hits = 0
        values = list(r)
        for _ in range(MONTE_CARLO):
            rng.shuffle(values)
            sums, start = [], 0
            for k in sizes:
                sums.append(sum(values[start:start + k]))
                start += k
            hits += h_of(sums) >= h - eps
        result["p"], result["p_method"] = (hits + 1) / (MONTE_CARLO + 1), f"Monte Carlo ({MONTE_CARLO} permutations)"
    return result


def mann_whitney(a: list[float], b: list[float], rng: random.Random) -> dict:
    """U of ``a``, two-sided permutation p (exact or Monte Carlo); ties get mid-ranks."""
    result = {"u": None, "p": None, "p_method": ""}
    if not a or not b:
        result["p_method"] = "not enough runs"
        return result
    pooled = a + b
    r = ranks(pooled)
    n1, n = len(a), len(pooled)
    centre = n1 * (n + 1) / 2
    observed = abs(sum(r[:n1]) - centre)
    result["u"] = sum(r[:n1]) - n1 * (n1 + 1) / 2
    eps = 1e-9 * max(1.0, observed)
    total = math.comb(n, n1)
    if total <= EXACT_LIMIT:
        hits = sum(1 for c in itertools.combinations(r, n1) if abs(sum(c) - centre) >= observed - eps)
        result["p"], result["p_method"] = hits / total, f"exact ({total} arrangements)"
    else:
        values, hits = list(r), 0
        for _ in range(MONTE_CARLO):
            rng.shuffle(values)
            hits += abs(sum(values[:n1]) - centre) >= observed - eps
        result["p"], result["p_method"] = (hits + 1) / (MONTE_CARLO + 1), f"Monte Carlo ({MONTE_CARLO} permutations)"
    return result


def holm(pvalues: list[float | None]) -> list[float | None]:
    """Holm-adjusted p values (monotone, capped at 1); None stays None and does not count."""
    present = sorted((p, i) for i, p in enumerate(pvalues) if p is not None)
    m = len(present)
    adjusted: list[float | None] = [None] * len(pvalues)
    running = 0.0
    for rank, (p, i) in enumerate(present):
        running = max(running, min(1.0, (m - rank) * p))
        adjusted[i] = running
    return adjusted


def cliffs_delta(a: list[float], b: list[float]) -> float | None:
    """P(a > b) - P(a < b) over all pairs."""
    if not a or not b:
        return None
    more = sum(1 for x in a for y in b if x > y)
    less = sum(1 for x in a for y in b if x < y)
    return (more - less) / (len(a) * len(b))


def cliff_magnitude(delta: float | None) -> str:
    if delta is None:
        return ""
    for limit, name in CLIFF_THRESHOLDS:
        if abs(delta) < limit:
            return name
    return "large"


def normal_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def wilcoxon(before: list[float], after: list[float]) -> dict:
    """Wilcoxon signed-rank test on pairs; zero differences are dropped (Wilcoxon's method)."""
    diffs = [b - a for a, b in zip(before, after) if b != a]
    n = len(diffs)
    result = {"pairs": len(before), "nonzero": n, "w_plus": None, "p": None, "p_method": ""}
    if n == 0:
        result["p_method"] = "no module changed"
        return result
    r = ranks([abs(d) for d in diffs])
    w_plus = sum(rk for rk, d in zip(r, diffs) if d > 0)
    result["w_plus"] = w_plus
    total = n * (n + 1) / 2
    observed = abs(w_plus - total / 2)
    if n <= WILCOXON_EXACT:
        hits = 0
        for signs in itertools.product((0, 1), repeat=n):
            s = sum(rk for rk, keep in zip(r, signs) if keep)
            hits += abs(s - total / 2) >= observed - 1e-9
        result["p"], result["p_method"] = hits / 2 ** n, "exact"
    else:
        variance = n * (n + 1) * (2 * n + 1) / 24 - tie_term([abs(d) for d in diffs]) / 48
        z = max(0.0, observed - 0.5) / math.sqrt(variance) if variance > 0 else 0.0
        result["p"], result["p_method"] = min(1.0, 2 * normal_sf(z)), "normal approximation"
    return result


def friedman(blocks: list[list[float]]) -> dict:
    """Friedman test: one block per module, one column per approach; ranks within a block, ties get mid-ranks.

    Q = (k - 1) * (sum R_j^2 - n^2 k (k+1)^2 / 4) / (sum r_ij^2 - n k (k+1)^2 / 4), chi-square with k - 1 degrees of
    freedom (the form that corrects for ties; without ties it equals 12 / (n k (k+1)) sum R_j^2 - 3 n (k+1)).
    """
    n = len(blocks)
    k = len(blocks[0]) if blocks else 0
    result = {"modules": n, "k": k, "q": None, "p": None, "p_method": ""}
    if n < 2 or k < 2:
        result["p_method"] = "not enough modules"
        return result
    rank_rows = [ranks(b) for b in blocks]
    sums = [sum(r[j] for r in rank_rows) for j in range(k)]
    centre = n * k * (k + 1) ** 2 / 4
    denominator = sum(x * x for r in rank_rows for x in r) - centre
    if denominator <= 0:
        result["p_method"] = "all values equal"
        return result
    q = (k - 1) * (sum(x * x for x in sums) - n * centre) / denominator
    result["q"], result["p"], result["p_method"] = q, chi2_sf(q, k - 1), "chi-square approximation"
    return result


# --- reading the records -------------------------------------------------------------------------------------------

def number(text: str | None) -> float | None:
    if text is None or str(text).strip() == "":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def read_rows(paths: list[Path]) -> list[dict]:
    """Rows of every runs.csv, the last row of a run ID winning; each row remembers its file."""
    latest: dict[str, dict] = {}
    for path in paths:
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                row["_csv"] = str(path)
                latest[row["run_id"]] = row
    return list(latest.values())


def run_folder(row: dict, repo: Path) -> Path:
    """``<folder of runs.csv>/<approach>/<run id>``, the layout the engine writes."""
    return Path(row["_csv"]).parent / row["approach"] / row["run_id"]


def run_mode(row: dict, repo: Path) -> str:
    if (row.get("modules") or "").strip():
        return "modules"
    record = run_folder(row, repo) / "run.json"
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "single-piece"
    return "modules" if data.get("mode") == "modules" else "single-piece"


def select(rows: list[dict], repo: Path, start_ref: str, mode: str, include: set[str],
           exclude: set[str]) -> tuple[list[dict], list[tuple[str, str]]]:
    """The runs used, and every row left out with the reason."""
    used, left_out = [], []
    for row in rows:
        rid = row["run_id"]
        if include and rid not in include:
            continue
        reason = ""
        if rid in exclude:
            reason = "excluded by --exclude"
        elif rid in NOT_MAIN_RUNS and rid not in include:
            reason = NOT_MAIN_RUNS[rid]
        elif row.get("approach") not in APPROACHES:
            reason = f"unknown approach {row.get('approach')!r}"
        elif (row.get("valid") or "").strip().lower() != "true":
            reason = "not valid"
        elif start_ref and row.get("start_ref") != start_ref:
            reason = f"starts from {row.get('start_ref')}"
        elif mode != "any" and run_mode(row, repo) != mode:
            reason = f"not a {mode} run"
        if reason:
            left_out.append((rid, reason))
        else:
            used.append(row)
    return used, left_out


def improvement_pct(row: dict, metric: str) -> float | None:
    """Percent improvement of a primary metric (positive is better)."""
    start, delta = number(row.get(f"{metric}_start")), number(row.get(f"{metric}_best_delta"))
    if start in (None, 0) or delta is None:
        return None
    change = delta / start * 100
    return change if metric in HIGHER_IS_BETTER else -change


def analysis_folder(row: dict, repo: Path) -> Path | None:
    final = run_folder(row, repo) / "final"
    if (final / "analysis").is_dir():
        return final / "analysis"
    best = (row.get("best_round") or "").strip()
    if best and (final / f"r{best}" / "analysis").is_dir():
        return final / f"r{best}" / "analysis"
    return None


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def level_changes(row: dict, repo: Path) -> dict[str, dict[str, float]] | None:
    """level -> metric -> change (final minus start), rows "module mean" of levels.csv."""
    after_dir = analysis_folder(row, repo)
    before = repo / (row.get("baseline") or "") / "levels.csv"
    if after_dir is None or not (after_dir / "levels.csv").is_file() or not before.is_file():
        return None
    def table(path: Path) -> dict[str, dict]:
        return {r["level"]: r for r in read_csv(path) if r.get("aggregation") == "module mean"}
    b, a = table(before), table(after_dir / "levels.csv")
    out: dict[str, dict[str, float]] = {}
    for level in LEVELS:
        if level in b and level in a:
            out[level] = {}
            for m in LEVEL_METRICS:
                x, y = number(b[level].get(m)), number(a[level].get(m))
                if x is not None and y is not None:
                    out[level][m] = y - x
    return out


def module_pairs(row: dict, repo: Path, metric: str) -> tuple[list[float], list[float]] | None:
    after_dir = analysis_folder(row, repo)
    before = repo / (row.get("baseline") or "") / "modules.csv"
    if after_dir is None or not (after_dir / "modules.csv").is_file() or not before.is_file():
        return None
    b = {r["module_no"]: number(r.get(metric)) for r in read_csv(before)}
    a = {r["module_no"]: number(r.get(metric)) for r in read_csv(after_dir / "modules.csv")}
    keys = sorted((k for k in b if k.isdigit() and k in a and b[k] is not None and a[k] is not None), key=int)
    return [b[k] for k in keys], [a[k] for k in keys]


def analysis_run(rows: list[dict]) -> dict | None:
    """The run of the analysis of an approach: its first valid main run (lowest repetition, then start time, then ID)."""
    def key(row: dict):
        rep = number(row.get("repetition"))
        return (rep if rep is not None else math.inf, row.get("started_at") or "", row["run_id"])
    return min(rows, key=key) if rows else None


def module_changes(row: dict, repo: Path, metric: str) -> dict[str, float] | None:
    """module number -> change of the metric (final minus start), from modules.csv of the run and of its start."""
    after_dir = analysis_folder(row, repo)
    before = repo / (row.get("baseline") or "") / "modules.csv"
    if after_dir is None or not (after_dir / "modules.csv").is_file() or not before.is_file():
        return None
    b = {r["module_no"]: number(r.get(metric)) for r in read_csv(before)}
    a = {r["module_no"]: number(r.get(metric)) for r in read_csv(after_dir / "modules.csv")}
    return {k: a[k] - b[k] for k in b if k.isdigit() and k in a and b[k] is not None and a[k] is not None}


# --- output --------------------------------------------------------------------------------------------------------

def fmt(value, digits: int = 4) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        if value != 0 and abs(value) < 10 ** -digits:
            return f"{value:.1e}"
        text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    return str(value)


def write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for r in rows:
            writer.writerow(["" if v is None else v for v in r])


def md_table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(fmt(v) for v in r) + " |" for r in rows]
    return lines


SVG_STYLE = ("<style>text{font-family:Segoe UI,Arial,sans-serif;font-size:12px;fill:#222}"
             ".axis{stroke:#888;stroke-width:1}.grid{stroke:#ddd;stroke-width:1}"
             ".dot{fill:#24507f;fill-opacity:.75}.median{stroke:#c0392b;stroke-width:2}"
             ".zero{stroke:#555;stroke-dasharray:4 3}</style>")


def _scale(lo: float, hi: float) -> tuple[float, float]:
    if lo == hi:
        pad = abs(lo) * 0.1 or 1.0
        return lo - pad, hi + pad
    pad = (hi - lo) * 0.08
    return lo - pad, hi + pad


def svg_dot_plot(title: str, unit: str, groups: dict[str, list[float]]) -> str:
    """One column per approach: every run as a dot, the median as a line, zero as a dashed line."""
    width, height, left, right, top, bottom = 520, 320, 70, 20, 40, 50
    values = [v for g in groups.values() for v in g] + [0.0]
    lo, hi = _scale(min(values), max(values))
    def y(v: float) -> float:
        return top + (hi - v) / (hi - lo) * (height - top - bottom)
    col = (width - left - right) / max(1, len(groups))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="{title}">', SVG_STYLE,
             f'<text x="{width / 2}" y="20" text-anchor="middle" font-weight="bold">{title}</text>']
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        parts.append(f'<line class="grid" x1="{left}" x2="{width - right}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>')
        parts.append(f'<text x="{left - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{fmt(v, 3)}</text>')
    parts.append(f'<line class="zero" x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    parts.append(f'<line class="axis" x1="{left}" x2="{left}" y1="{top}" y2="{height - bottom}"/>')
    parts.append(f'<text x="14" y="{(top + height - bottom) / 2}" transform="rotate(-90 14 '
                 f'{(top + height - bottom) / 2})" text-anchor="middle">{unit}</text>')
    for i, (name, vals) in enumerate(groups.items()):
        cx = left + col * (i + 0.5)
        parts.append(f'<text x="{cx:.1f}" y="{height - bottom + 20}" text-anchor="middle">{name} (n={len(vals)})'
                     f'</text>')
        for j, v in enumerate(sorted(vals)):
            offset = (j - (len(vals) - 1) / 2) * 7
            parts.append(f'<circle class="dot" cx="{cx + offset:.1f}" cy="{y(v):.1f}" r="5"/>')
        if vals:
            m = statistics.median(vals)
            parts.append(f'<line class="median" x1="{cx - col * 0.3:.1f}" x2="{cx + col * 0.3:.1f}" '
                         f'y1="{y(m):.1f}" y2="{y(m):.1f}"/>')
    parts.append("</svg>")
    return "\n".join(parts)


def svg_scatter(title: str, x_label: str, y_label: str, points: list[tuple[float, float, str]]) -> str:
    """Quality against cost: one point per run, labelled with the approach's first letter."""
    width, height, left, right, top, bottom = 520, 320, 70, 20, 40, 50
    xs = [p[0] for p in points] or [0.0]
    ys = [p[1] for p in points] + [0.0]
    xlo, xhi = _scale(min(0.0, min(xs)), max(xs))
    ylo, yhi = _scale(min(ys), max(ys))
    def x(v: float) -> float:
        return left + (v - xlo) / (xhi - xlo) * (width - left - right)
    def y(v: float) -> float:
        return top + (yhi - v) / (yhi - ylo) * (height - top - bottom)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="{title}">', SVG_STYLE,
             f'<text x="{width / 2}" y="20" text-anchor="middle" font-weight="bold">{title}</text>',
             f'<line class="axis" x1="{left}" x2="{width - right}" y1="{height - bottom}" y2="{height - bottom}"/>',
             f'<line class="axis" x1="{left}" x2="{left}" y1="{top}" y2="{height - bottom}"/>',
             f'<line class="zero" x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>',
             f'<text x="{(left + width - right) / 2}" y="{height - 12}" text-anchor="middle">{x_label}</text>',
             f'<text x="14" y="{(top + height - bottom) / 2}" transform="rotate(-90 14 '
             f'{(top + height - bottom) / 2})" text-anchor="middle">{y_label}</text>']
    for i in range(5):
        xv, yv = xlo + (xhi - xlo) * i / 4, ylo + (yhi - ylo) * i / 4
        parts.append(f'<text x="{x(xv):.1f}" y="{height - bottom + 16}" text-anchor="middle">{fmt(xv, 2)}</text>')
        parts.append(f'<text x="{left - 6}" y="{y(yv) + 4:.1f}" text-anchor="end">{fmt(yv, 2)}</text>')
    for px, py, label in points:
        parts.append(f'<circle class="dot" cx="{x(px):.1f}" cy="{y(py):.1f}" r="5"/>')
        parts.append(f'<text x="{x(px) + 8:.1f}" y="{y(py) + 4:.1f}">{label}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


# --- the analysis --------------------------------------------------------------------------------------------------

def analyse(used: list[dict], left_out: list[tuple[str, str]], repo: Path, out: Path, seed: int,
            boot: int, settings: dict, min_runs: int = MIN_RUNS) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    (out / "charts").mkdir(exist_ok=True)
    by_approach = {a: [r for r in used if r["approach"] == a] for a in APPROACHES}
    present = [a for a in APPROACHES if by_approach[a]]
    pairs = list(itertools.combinations(present, 2))
    primary = {a: analysis_run(by_approach[a]) for a in present}
    run_tests = len(present) >= 2 and all(len(by_approach[a]) >= min_runs for a in present)
    measures = [(f"{m}_best_delta", METRIC_LABELS[m] + " (change)", m) for m in PRIMARY] + \
               [(c, label, None) for c, label in COST.items()]

    descriptive, tests, pairwise = [], [], []
    report = ["# Week 7 statistics", "",
              f"Selection: start `{settings['start_ref'] or 'any'}`, mode `{settings['mode']}`, valid runs only; "
              f"seed {seed}, {boot} bootstrap resamples. Sources: " +
              ", ".join(f"`{p}`" for p in settings["runs_csv"]) + ".", "",
              "Changes are final (kept) code minus start: lower is better for every metric except weighted MI. "
              "Each approach is represented by its run of the analysis (its first valid main run); its other runs "
              "give a range.", ""]
    if run_tests:
        report += ["With few runs per approach the tests have little power; effect sizes and descriptive values "
                   "come first (docs/metrics.md, section 5). Pairwise tests are reported for every metric; they are "
                   "confirmatory only where the Kruskal-Wallis test of that metric is below 0.05.", ""]
    else:
        report += [f"**No run-level test.** At least one approach has fewer than {min_runs} runs, so the "
                   "Kruskal-Wallis and Mann-Whitney tests, the bootstrap intervals and Cliff's delta between "
                   "approaches are not computed (ADR 006, addendum of 8 December: one run per approach). The "
                   "comparison is descriptive; the module-level tests below are exploratory.", ""]

    report += ["## Runs", ""]
    report += md_table(["Approach", "Run of the analysis", "Runs", "Successful"],
                       [[LABELS[a], primary[a]["run_id"] if primary.get(a) else "–",
                         ", ".join(r["run_id"] for r in by_approach[a]) or "–",
                         f"{sum(1 for r in by_approach[a] if r.get('run_successful') == 'true')} of "
                         f"{len(by_approach[a])}"] for a in APPROACHES])
    if left_out:
        report += ["", "Left out: " + "; ".join(f"`{rid}` ({why})" for rid, why in left_out) + "."]

    for column, label, metric in measures:
        rng = random.Random(f"{seed}-{column}")
        groups = {a: [v for v in (number(r.get(column)) for r in by_approach[a]) if v is not None] for a in present}
        for a in present:
            vals = groups[a]
            ci = bootstrap_median_ci(vals, boot, rng) if run_tests else None
            descriptive.append([column, LABELS[a], primary[a]["run_id"], number(primary[a].get(column)), len(vals),
                                statistics.median(vals) if vals else None,
                                quantile(vals, 0.25) if vals else None, quantile(vals, 0.75) if vals else None,
                                min(vals) if vals else None, max(vals) if vals else None,
                                ci[0] if ci else None, ci[1] if ci else None])
        if run_tests:
            kw = kruskal_wallis([groups[a] for a in present], rng)
            tests.append([column, kw["n"], kw["h"], kw["p"], kw["p_method"], kw["p_chi2"]])
            mw = [mann_whitney(groups[a], groups[b], rng) for a, b in pairs]
            adjusted = holm([m["p"] for m in mw])
            for (a, b), m, adj in zip(pairs, mw, adjusted):
                d = cliffs_delta(groups[a], groups[b])
                pairwise.append([column, LABELS[a], LABELS[b], len(groups[a]), len(groups[b]), m["u"], m["p"],
                                 m["p_method"], adj, d, cliff_magnitude(d)])
        if any(groups.values()):
            unit = "change" if metric else label
            (out / "charts" / f"{column}.svg").write_text(
                svg_dot_plot(label, unit, {LABELS[a]: groups[a] for a in present}), encoding="utf-8", newline="\n")

    d_header = ["measure", "approach", "analysis_run", "analysis_value", "n", "median", "q1", "q3", "min", "max",
                "ci95_low", "ci95_high"]
    t_header = ["measure", "n", "kruskal_h", "p", "p_method", "p_chi2"]
    p_header = ["measure", "a", "b", "n_a", "n_b", "u_a", "p", "p_method", "p_holm", "cliffs_delta", "magnitude"]
    write_csv(out / "descriptive.csv", d_header, descriptive)
    for name, header, rows_ in (("kruskal_wallis.csv", t_header, tests), ("pairwise.csv", p_header, pairwise)):
        if run_tests:
            write_csv(out / name, header, rows_)
        elif (out / name).exists():
            (out / name).unlink()          # an older output with tests must not stay next to this one

    if run_tests:
        report += ["", "## Primary metrics and cost per approach", "",
                   "Median [95 % bootstrap interval of the median] and the range of the runs.", ""]
    else:
        report += ["", "## Primary metrics and cost per approach", "",
                   "The value of the run of the analysis; for an approach with more runs, the range of its runs "
                   "(minimum … maximum, n).", ""]
    rows = []
    for column, label, _ in measures:
        row = [label]
        for a in present:
            d = next(x for x in descriptive if x[0] == column and x[1] == LABELS[a])
            if d[4] == 0:
                row.append("–")
            elif run_tests:
                ci = f" [{fmt(d[10])}, {fmt(d[11])}]" if d[10] is not None else ""
                row.append(f"{fmt(d[5])}{ci}, {fmt(d[8])} … {fmt(d[9])}")
            else:
                spread = f" ({fmt(d[8])} … {fmt(d[9])}, n={d[4]})" if d[4] > 1 else ""
                row.append(f"{fmt(d[3])}{spread}")
        rows.append(row)
    report += md_table(["Measure"] + [f"{LABELS[a]} ({primary[a]['run_id']})" for a in present], rows)

    if run_tests:
        report += ["", "## Kruskal-Wallis", ""]
        report += md_table(["Measure", "n", "H", "p", "p method", "p (chi-square)"],
                           [[next(l for c, l, _ in measures if c == t[0])] + t[1:] for t in tests])
        report += ["", "## Pairwise Mann-Whitney U (Holm over the pairs of a measure) and Cliff's delta", "",
                   "Cliff's delta > 0: the first approach has the larger values (for a change of a lower-is-better "
                   "metric that means less improvement).", ""]
        report += md_table(["Measure", "Pair", "n", "U", "p", "p Holm", "Cliff's delta", "Magnitude"],
                           [[next(l for c, l, _ in measures if c == p[0]), f"{p[1]} – {p[2]}", f"{p[3]} / {p[4]}",
                             p[5], p[6], p[8], p[9], p[10]] for p in pairwise])

    # item 2: complexity levels
    level_rows = []
    for row in used:
        changes = level_changes(row, repo)
        if not changes:
            continue
        for level, values in changes.items():
            level_rows.append([row["run_id"], LABELS[row["approach"]], level] + [values.get(m) for m in LEVEL_METRICS])
    write_csv(out / "levels.csv", ["run_id", "approach", "level"] + [f"{m}_change" for m in LEVEL_METRICS],
              level_rows)
    if run_tests:
        report += ["", "## Change per complexity level (median over the runs, rows \"module mean\" of levels.csv)",
                   ""]
    else:
        report += ["", "## Change per complexity level (run of the analysis, rows \"module mean\" of levels.csv)",
                   ""]
    if level_rows:
        rows = []
        for level in LEVELS:
            for a in present:
                vals = [r for r in level_rows if r[2] == level and r[1] == LABELS[a]
                        and (run_tests or r[0] == primary[a]["run_id"])]
                if vals:
                    rows.append([level, LABELS[a], len(vals)] +
                                [statistics.median([v[3 + i] for v in vals if v[3 + i] is not None])
                                 if any(v[3 + i] is not None for v in vals) else None
                                 for i in range(len(LEVEL_METRICS))])
        report += md_table(["Level", "Approach", "Runs"] + [METRIC_LABELS[m] for m in LEVEL_METRICS], rows)
        report += ["", "The simple level has two modules and is descriptive only (ADR 003, D3)."]
    else:
        report += ["No run has its analyzer files and starting measurement in the repository."]

    # Wilcoxon per run on module values
    wil_rows = []
    for row in used:
        for m in PRIMARY:
            column = "smells" if m == "smell_count" else m
            pair = module_pairs(row, repo, column)
            if pair is None:
                continue
            w = wilcoxon(*pair)
            wil_rows.append([row["run_id"], LABELS[row["approach"]], m, w["pairs"], w["nonzero"], w["w_plus"],
                             w["p"], w["p_method"]])
    write_csv(out / "wilcoxon_modules.csv",
              ["run_id", "approach", "metric", "modules", "changed", "w_plus", "p", "p_method"], wil_rows)
    report += ["", "## Before and after per run (Wilcoxon signed-rank on module values, descriptive)", ""]
    report += (md_table(["Run", "Approach", "Metric", "Modules", "Changed", "W+", "p", "Method"], wil_rows)
               if wil_rows else ["No run has its module files in the repository."])

    # the approaches on the same modules (runs of the analysis)
    comp_rows, comp_pairs = [], []
    for m in PRIMARY:
        column = "smells" if m == "smell_count" else m
        changes = {a: module_changes(primary[a], repo, column) for a in present}
        have = [a for a in present if changes[a]]
        if len(have) < 2:
            continue
        common = sorted(set.intersection(*(set(changes[a]) for a in have)), key=int)
        blocks = [[changes[a][k] for a in have] for k in common]
        fr = friedman(blocks)
        comp_rows.append([m, " / ".join(primary[a]["run_id"] for a in have), len(common)] +
                         [statistics.median([changes[a][k] for k in common]) if common else None for a in have] +
                         [None] * (len(APPROACHES) - len(have)) + [fr["q"], fr["p"], fr["p_method"]])
        tests_ = [(a, b, wilcoxon([changes[a][k] for k in common], [changes[b][k] for k in common]))
                  for a, b in itertools.combinations(have, 2)]
        adjusted = holm([w["p"] for _, _, w in tests_])
        sign = 1 if m in HIGHER_IS_BETTER else -1          # a better change: larger MI, smaller everything else
        for (a, b, w), adj in zip(tests_, adjusted):
            a_better = sum(1 for k in common if sign * (changes[a][k] - changes[b][k]) > 0)
            b_better = sum(1 for k in common if sign * (changes[b][k] - changes[a][k]) > 0)
            comp_pairs.append([m, LABELS[a], LABELS[b], w["pairs"], w["nonzero"], a_better, b_better, w["w_plus"],
                               w["p"], w["p_method"], adj])
    write_csv(out / "module_comparison.csv",
              ["metric", "runs", "modules"] + [f"median_change_{i + 1}" for i in range(len(APPROACHES))] +
              ["friedman_q", "p", "p_method"], comp_rows)
    write_csv(out / "module_comparison_pairs.csv",
              ["metric", "a", "b", "modules", "differ", "a_better", "b_better", "w_plus", "p", "p_method", "p_holm"],
              comp_pairs)
    report += ["", "## The approaches on the same modules (runs of the analysis, exploratory)", "",
               "Change of each module (final minus start) in the run of the analysis of each approach. Friedman test "
               "over the modules and pairwise Wilcoxon signed-rank tests on the module changes, Holm over the pairs "
               "of a metric. \"A better\" and \"B better\" count the modules where that approach improved the metric "
               "more (a larger MI, a smaller value of every other metric); W+ is the signed-rank sum of the modules "
               "where the second approach's change is larger. Modules depend on "
               "each other and are refactored in one run, so they are not independent observations "
               "(docs/metrics.md, section 5): the tests describe the pattern over the modules, they do not "
               "generalise to new runs.", ""]
    if comp_rows:
        names = [LABELS[a] for a in present]
        report += md_table(["Metric", "Runs", "Modules"] + [f"Median change, {n}" for n in names] +
                           ["Friedman Q", "p", "Method"],
                           [r[:3 + len(names)] + r[3 + len(APPROACHES):] for r in comp_rows])
        report += [""] + md_table(["Metric", "Pair (A – B)", "Modules", "Differ", "A better", "B better", "W+", "p",
                                   "p Holm"],
                                  [[p[0], f"{p[1]} – {p[2]}", p[3], p[4], p[5], p[6], p[7], p[8], p[10]]
                                   for p in comp_pairs])
    else:
        report += ["Fewer than two approaches have module files for their run of the analysis."]

    # item 6: quality against cost
    qc_rows = []
    for row in used:
        usd = number(row.get("usd_raw"))
        qc_rows.append([row["run_id"], LABELS[row["approach"]], row.get("run_successful"), usd,
                        number(row.get("claude_s"))] + [improvement_pct(row, m) for m in PRIMARY])
    write_csv(out / "quality_cost.csv", ["run_id", "approach", "run_successful", "usd_raw", "claude_s"] +
              [f"{m}_improvement_pct" for m in PRIMARY], qc_rows)
    report += ["", "## Quality against cost (item 6)", "",
               "Improvement in percent of the starting value (positive is better) next to the cost of the run. "
               "No combined score is formed: the five metrics are reported separately (docs/metrics.md, section 3).",
               ""]
    report += md_table(["Run", "Approach", "Successful", "USD", "Claude s"] + [METRIC_LABELS[m] + " %"
                                                                             for m in PRIMARY], qc_rows)
    for i, m in enumerate(PRIMARY):
        points = [(r[3], r[5 + i], r[0]) for r in qc_rows if r[3] is not None and r[5 + i] is not None]
        if points:
            (out / "charts" / f"quality_cost_{m}.svg").write_text(
                svg_scatter(f"{METRIC_LABELS[m]}: improvement against cost", "USD (list price)",
                            "improvement %", points), encoding="utf-8", newline="\n")

    charts = sorted(p.name for p in (out / "charts").glob("*.svg"))
    report += ["", "## Charts", ""] + [f"![{c}](charts/{c})" for c in charts]
    (out / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8", newline="\n")
    return {"runs": len(used), "left_out": len(left_out), "charts": len(charts)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs-csv", action="append", help="runs.csv to read (repeatable; default: "
                        + ", ".join(DEFAULT_RUNS) + ")")
    parser.add_argument("--start-ref", default="v0-ai-baseline", help="only runs from this start ('' for any)")
    parser.add_argument("--mode", choices=("modules", "single-piece", "any"), default="modules")
    parser.add_argument("--include", default="", help="comma-separated run IDs; only these are considered")
    parser.add_argument("--exclude", default="", help="comma-separated run IDs to leave out")
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--bootstrap", type=int, default=10_000)
    parser.add_argument("--min-runs", type=int, default=MIN_RUNS,
                        help="runs per approach needed for the run-level tests (default: %(default)s, ADR 006 K5)")
    parser.add_argument("--repo", default=str(REPO))
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    paths = [Path(p) if Path(p).is_absolute() else repo / p for p in (args.runs_csv or DEFAULT_RUNS)]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        print(f"error: runs.csv not found: {', '.join(missing)}", file=sys.stderr)
        return 2
    split = lambda text: {x.strip() for x in text.split(",") if x.strip()}  # noqa: E731
    used, left_out = select(read_rows(paths), repo, args.start_ref, args.mode, split(args.include),
                            split(args.exclude))
    if not used:
        print("error: no run matches the selection", file=sys.stderr)
        for rid, why in left_out:
            print(f"  {rid}: {why}", file=sys.stderr)
        return 2
    out = Path(args.out) if Path(args.out).is_absolute() else repo / args.out
    settings = {"start_ref": args.start_ref, "mode": args.mode,
                "runs_csv": [p.relative_to(repo).as_posix() if p.is_relative_to(repo) else str(p) for p in paths]}
    summary = analyse(used, left_out, repo, out, args.seed, args.bootstrap, settings, args.min_runs)
    print(f"{summary['runs']} runs used, {summary['left_out']} left out, {summary['charts']} charts -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
