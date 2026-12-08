"""scripts/stats.py: the statistical tests against values known by hand, and a whole analysis on made-up runs."""

from __future__ import annotations

import csv
import math
import random
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import stats  # noqa: E402


# --- the statistics ------------------------------------------------------------------------------------------------

def test_ranks_give_ties_the_mean_rank():
    assert stats.ranks([10, 20, 20, 30]) == [1, 2.5, 2.5, 4]


@pytest.mark.parametrize("n, expected", [(3, 2 / 20), (4, 2 / 70), (5, 2 / 252)])
def test_mann_whitney_smallest_p_matches_adr_006_k5(n, expected):
    a, b = list(range(n)), list(range(10, 10 + n))
    result = stats.mann_whitney(a, b, random.Random(1))
    assert result["p"] == pytest.approx(expected)
    assert result["u"] == 0
    assert result["p_method"].startswith("exact")


def test_mann_whitney_identical_groups_give_p_one():
    assert stats.mann_whitney([1, 2, 3], [1, 2, 3], random.Random(1))["p"] == pytest.approx(1.0)


def test_mann_whitney_monte_carlo_above_the_limit(monkeypatch):
    monkeypatch.setattr(stats, "EXACT_LIMIT", 10)
    monkeypatch.setattr(stats, "MONTE_CARLO", 2000)
    result = stats.mann_whitney([1, 2, 3, 4, 5], [6, 7, 8, 9, 10], random.Random(7))
    assert result["p_method"].startswith("Monte Carlo")
    assert result["p"] < 0.02


def test_kruskal_wallis_h_by_hand():
    # three separated groups of 3: rank sums 6, 15, 24 -> H = 12/90 * (12+75+192) - 30 = 7.2
    groups = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
    assert stats.kruskal_h(groups) == pytest.approx(7.2)
    result = stats.kruskal_wallis(groups, random.Random(1))
    assert result["p_method"] == "exact (1680 arrangements)"
    # 3! of the 1680 splits put the three blocks into separate groups, all of them with H = 7.2
    assert result["p"] == pytest.approx(6 / 1680)
    assert result["p_chi2"] == pytest.approx(math.exp(-7.2 / 2))


def test_kruskal_wallis_with_too_few_or_equal_values():
    assert stats.kruskal_wallis([[1], [2], [3]], random.Random(1))["p_method"] == "not enough runs"
    assert stats.kruskal_wallis([[1, 1], [1, 1]], random.Random(1))["p_method"] == "all values equal"


def test_chi2_sf_against_closed_forms():
    for x in (0.5, 2.0, 7.2, 15.0):
        assert stats.chi2_sf(x, 2) == pytest.approx(math.exp(-x / 2), rel=1e-9)
        assert stats.chi2_sf(x, 1) == pytest.approx(math.erfc(math.sqrt(x / 2)), rel=1e-9)


def test_holm_adjustment():
    assert stats.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert stats.holm([0.5, None, 0.9]) == [pytest.approx(1.0), None, pytest.approx(1.0)]


def test_cliffs_delta_and_magnitude():
    assert stats.cliffs_delta([5, 6], [1, 2]) == 1
    assert stats.cliffs_delta([1, 2], [1, 2]) == 0
    assert stats.cliffs_delta([1, 3], [2, 2]) == 0
    assert [stats.cliff_magnitude(d) for d in (0.1, -0.2, 0.4, -0.9)] == ["negligible", "small", "medium",
                                                                           "large"]


def test_bootstrap_interval_is_reproducible_and_inside_the_range():
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    one = stats.bootstrap_median_ci(values, 2000, random.Random("s"))
    two = stats.bootstrap_median_ci(values, 2000, random.Random("s"))
    assert one == two
    assert 1 <= one[0] <= 3 <= one[1] <= 5
    assert stats.bootstrap_median_ci([1.0], 100, random.Random(1)) is None


def test_wilcoxon_exact_and_zero_differences():
    result = stats.wilcoxon([5, 5, 5, 5, 5, 5], [4, 3, 2, 1, 0, 5])
    assert result["nonzero"] == 5 and result["w_plus"] == 0
    assert result["p"] == pytest.approx(2 / 32)
    assert stats.wilcoxon([1, 2], [1, 2])["p_method"] == "no module changed"


def test_wilcoxon_normal_approximation_for_many_modules(monkeypatch):
    monkeypatch.setattr(stats, "WILCOXON_EXACT", 5)
    before = list(range(30))
    after = [v - 1 for v in before]
    result = stats.wilcoxon(before, after)
    assert result["p_method"] == "normal approximation"
    assert result["p"] < 1e-4


# --- a whole analysis on made-up records ---------------------------------------------------------------------------

HEADER = ["run_id", "approach", "start_ref", "baseline", "valid", "run_successful", "modules", "usd_raw",
          "claude_s", "duration_s", "output_tokens", "best_round"] + \
         [f"{m}_{k}" for m in stats.PRIMARY for k in ("start", "best_delta")]


def make_row(run_id, approach, cc_delta, smell_delta, valid="true", start="v0", usd=5.0):
    row = {"run_id": run_id, "approach": approach, "start_ref": start, "baseline": "base", "valid": valid,
           "run_successful": "true" if smell_delta <= 0 else "false", "modules": "3", "usd_raw": usd,
           "claude_s": 100, "duration_s": 200, "output_tokens": 1000, "best_round": ""}
    for m in stats.PRIMARY:
        row[f"{m}_start"] = 100 if m == "smell_count" else 3
        row[f"{m}_best_delta"] = 0.1
    row["mean_cc_best_delta"] = cc_delta
    row["smell_count_best_delta"] = smell_delta
    return row


def write(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def analyzer_files(folder: Path, cc: float) -> None:
    write(folder / "levels.csv", ["level", "aggregation", "mean_cc", "mean_cognitive", "mi_weighted",
                                  "duplication_pct"],
          [{"level": lv, "aggregation": "module mean", "mean_cc": cc, "mean_cognitive": 2, "mi_weighted": 40,
            "duplication_pct": 1} for lv in stats.LEVELS])
    write(folder / "modules.csv", ["module_no", "mean_cc", "mean_cognitive", "mi_weighted", "duplication_pct",
                                   "smells"],
          [{"module_no": n, "mean_cc": cc + n, "mean_cognitive": 2, "mi_weighted": 40, "duplication_pct": 1,
            "smells": 5} for n in (1, 2, 3)] +
          [{"module_no": "unassigned", "mean_cc": "", "mean_cognitive": "", "mi_weighted": "",
            "duplication_pct": "", "smells": ""}])


@pytest.fixture()
def records(tmp_path: Path) -> Path:
    rows = []
    for i in range(5):
        rows.append(make_row(f"s{i}", "single", -0.1 - i * 0.01, 2))
        rows.append(make_row(f"i{i}", "iterative", -0.3 - i * 0.01, -1))
        rows.append(make_row(f"m{i}", "multiagent", -0.5 - i * 0.01, 3, usd=15.0))
    rows.append(make_row("s0", "single", -0.9, 2))                      # a later row of s0 wins
    rows.append(make_row("bad", "single", -9, 0, valid="false"))
    rows.append(make_row("other", "iterative", -9, 0, start="ce03f54"))
    write(tmp_path / "results" / "runs.csv", HEADER, rows)
    analyzer_files(tmp_path / "base", 3.0)
    analyzer_files(tmp_path / "results" / "iterative" / "i0" / "final" / "analysis", 2.5)
    return tmp_path


def test_analysis_end_to_end(records: Path):
    out = records / "out"
    code = stats.main(["--repo", str(records), "--runs-csv", "results/runs.csv", "--start-ref", "v0",
                       "--bootstrap", "500", "--out", str(out)])
    assert code == 0
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "`bad` (not valid)" in report and "`other` (starts from ce03f54)" in report

    with (out / "descriptive.csv").open(encoding="utf-8") as handle:
        desc = {(r["measure"], r["approach"]): r for r in csv.DictReader(handle)}
    assert desc[("mean_cc_best_delta", "Single")]["n"] == "5"
    assert float(desc[("mean_cc_best_delta", "Single")]["min"]) == pytest.approx(-0.9)   # the later row of s0

    with (out / "kruskal_wallis.csv").open(encoding="utf-8") as handle:
        kw = {r["measure"]: r for r in csv.DictReader(handle)}
    assert kw["mean_cc_best_delta"]["p_method"].startswith("exact")
    assert 0 < float(kw["mean_cc_best_delta"]["p"]) < 0.05      # s0 (-0.9) overlaps Multi-Agent, so not minimal

    with (out / "pairwise.csv").open(encoding="utf-8") as handle:
        pw = [r for r in csv.DictReader(handle) if r["measure"] == "mean_cc_best_delta"]
    iterative_multi = next(r for r in pw if (r["a"], r["b"]) == ("Iterative", "Multi-Agent"))
    assert float(iterative_multi["p"]) == pytest.approx(2 / 252)
    assert float(iterative_multi["p_holm"]) >= float(iterative_multi["p"])
    assert float(iterative_multi["cliffs_delta"]) == 1 and iterative_multi["magnitude"] == "large"

    with (out / "levels.csv").open(encoding="utf-8") as handle:
        levels = list(csv.DictReader(handle))
    assert {r["run_id"] for r in levels} == {"i0"}
    assert float(levels[0]["mean_cc_change"]) == pytest.approx(-0.5)

    with (out / "wilcoxon_modules.csv").open(encoding="utf-8") as handle:
        wil = {r["metric"]: r for r in csv.DictReader(handle)}
    assert wil["mean_cc"]["modules"] == "3" and wil["mean_cc"]["changed"] == "3"
    assert wil["smell_count"]["p_method"] == "no module changed"

    with (out / "quality_cost.csv").open(encoding="utf-8") as handle:
        qc = {r["run_id"]: r for r in csv.DictReader(handle)}
    assert float(qc["i0"]["smell_count_improvement_pct"]) == pytest.approx(1.0)
    assert float(qc["i0"]["mi_weighted_improvement_pct"]) == pytest.approx(0.1 / 3 * 100)

    charts = {p.name for p in (out / "charts").glob("*.svg")}
    assert "mean_cc_best_delta.svg" in charts and "quality_cost_smell_count.svg" in charts
    assert (out / "charts" / "usd_raw.svg").read_text(encoding="utf-8").startswith("<svg")


def test_no_run_selected_exits_with_2(records: Path, capsys):
    code = stats.main(["--repo", str(records), "--runs-csv", "results/runs.csv", "--start-ref", "nothing",
                       "--out", str(records / "out")])
    assert code == 2
    assert "no run matches" in capsys.readouterr().err


def test_pilot_records_of_the_repository(tmp_path: Path):
    """The committed module-mode pilots on ce03f54: one valid run each for Single and Iterative, two for Multi-Agent
    (pilot-mm01, and pilot-mm02 since #214); the first one is the run of the analysis."""
    code = stats.main(["--runs-csv", "results/experiments/pilot/runs.csv", "--start-ref", "ce03f54",
                       "--bootstrap", "200", "--out", str(tmp_path)])
    assert code == 0
    with (tmp_path / "descriptive.csv").open(encoding="utf-8") as handle:
        smells = {r["approach"]: r for r in csv.DictReader(handle) if r["measure"] == "smell_count_best_delta"}
    assert {a: float(r["analysis_value"]) for a, r in smells.items()} == {"Single": 12, "Iterative": -5,
                                                                          "Multi-Agent": 21}
    assert smells["Multi-Agent"]["analysis_run"] == "pilot-mm01" and smells["Multi-Agent"]["n"] == "2"
    assert not (tmp_path / "kruskal_wallis.csv").exists()       # fewer than 5 runs per approach


# --- one run per approach (ADR 006, addendum of 8 December) --------------------------------------------------------

def test_friedman_by_hand():
    blocks = [[1, 2, 3]] * 4                       # every module ranks the three approaches the same way
    result = stats.friedman(blocks)
    assert result["q"] == pytest.approx(8.0)      # 12 / (n k (k+1)) * sum R^2 - 3 n (k+1) = 56 - 48
    assert result["p"] == pytest.approx(math.exp(-8.0 / 2))
    assert stats.friedman([[1, 1, 1], [2, 2, 2]])["p_method"] == "all values equal"
    assert stats.friedman([[1, 2]])["p_method"] == "not enough modules"


def test_analysis_run_is_the_lowest_repetition():
    rows = [{"run_id": "sm03", "repetition": "2", "started_at": "2026-12-05T17"},
            {"run_id": "sm02", "repetition": "1", "started_at": "2026-12-05T04"},
            {"run_id": "x", "repetition": "", "started_at": "2026-12-01"}]
    assert stats.analysis_run(rows)["run_id"] == "sm02"
    assert stats.analysis_run([]) is None


def test_one_run_per_approach_reports_no_run_level_test(records: Path):
    """Single keeps its five runs (a range); Iterative and Multi-Agent have one run each."""
    out = records / "out"
    code = stats.main(["--repo", str(records), "--runs-csv", "results/runs.csv", "--start-ref", "v0",
                       "--exclude", "i1,i2,i3,i4,m1,m2,m3,m4", "--bootstrap", "200", "--out", str(out)])
    assert code == 0
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "**No run-level test.**" in report and "## Kruskal-Wallis" not in report
    assert not (out / "kruskal_wallis.csv").exists() and not (out / "pairwise.csv").exists()
    with (out / "descriptive.csv").open(encoding="utf-8") as handle:
        desc = {(r["measure"], r["approach"]): r for r in csv.DictReader(handle)}
    single = desc[("mean_cc_best_delta", "Single")]
    assert single["analysis_run"] == "s0" and float(single["analysis_value"]) == pytest.approx(-0.9)
    assert single["n"] == "5" and single["ci95_low"] == ""
    row = next(line for line in report.splitlines() if line.startswith("| Mean CC (change)"))
    assert row.split(" | ")[1].startswith("-0.9 (-0.9 … ") and "n=5" in row     # Single: run s0, then its range
    with (out / "module_comparison.csv").open(encoding="utf-8") as handle:
        comp = list(csv.DictReader(handle))
    assert comp == []                              # only i0 has module files in these records
    assert "Fewer than two approaches have module files" in report


def test_module_comparison_on_three_runs(records: Path):
    analyzer_files(records / "results" / "single" / "s0" / "final" / "analysis", 2.8)
    analyzer_files(records / "results" / "multiagent" / "m0" / "final" / "analysis", 2.0)
    out = records / "out"
    stats.main(["--repo", str(records), "--runs-csv", "results/runs.csv", "--start-ref", "v0",
                "--include", "s0,i0,m0", "--bootstrap", "200", "--out", str(out)])
    with (out / "module_comparison.csv").open(encoding="utf-8") as handle:
        cc = next(r for r in csv.DictReader(handle) if r["metric"] == "mean_cc")
    assert cc["runs"] == "s0 / i0 / m0" and cc["modules"] == "3"
    assert [float(cc[f"median_change_{i}"]) for i in (1, 2, 3)] == pytest.approx([-0.2, -0.5, -1.0])
    assert float(cc["friedman_q"]) == pytest.approx(6.0)     # the same order in every module: n=3, k=3
    with (out / "module_comparison_pairs.csv").open(encoding="utf-8") as handle:
        pairs = [r for r in csv.DictReader(handle) if r["metric"] == "mean_cc"]
    assert len(pairs) == 3 and all(float(r["p_holm"]) >= float(r["p"]) for r in pairs)
    single_multi = next(r for r in pairs if (r["a"], r["b"]) == ("Single", "Multi-Agent"))
    assert (single_multi["a_better"], single_multi["b_better"]) == ("0", "3")    # Multi-Agent lowers CC more
