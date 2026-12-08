#!/bin/sh
# Mutation score (mutmut 3) of the team's tests on one module of an LMS code folder (docs/testing.md, "Mutation score").
#
# Run inside the Docker image, from the repo root, on a computer that is NOT running an experiment:
#   docker run --rm --network none -v "$PWD:/work" -w /work -e PYTHONDONTWRITEBYTECODE=1 refactoring-env \
#     sh scripts/mutation/run_mutation.sh <module> [code folder] [output folder] [tests to leave out]
#
#   <module>         package under lms/: search, reports, reservations, ...
#   [code folder]    default dataset/lms/generated (the starting code); for a run, a checkout of its final tag
#   [output folder]  default .work/mutation/<module> (gitignored)
#   [tests to leave out]  test function names separated by spaces, e.g. "test_t_ill_25_b": the confirmed
#                    regressions of a run (final/failing.txt), which fail on its code, so mutmut could not start
#
# Everything happens in a copy under /tmp, the repo is not changed. Tests: dataset/lms/tests/feedback + heldout of
# this checkout, without the UI tests (browser, threads, random timing; as for the stopper, module-tests check) and
# without T-INV-20-a, which already fails on the starting code (mutmut needs a passing suite before it starts).
#
# Output: info.txt (module, code, versions, seconds), mutmut-cicd-stats.json (counts), results.txt (one line per
# mutant), summary.json (counts and scores). Score = killed / total; score_timeout_killed counts timeouts as killed.
set -eu
M="$1"
EXTRA="${4:-}"
KEXPR="not test_t_inv_20_a"
for t in $EXTRA; do KEXPR="$KEXPR and not $t"; done
CODE="/work/${2:-dataset/lms/generated}"
OUT="/work/${3:-.work/mutation/$M}"
J="$(nproc)"
W="/tmp/mut-$M"

[ -d "$CODE/lms/$M" ] || { echo "no module folder $CODE/lms/$M" >&2; exit 2; }
rm -rf "$W"
mkdir -p "$W" "$OUT"
rm -f "$OUT/info.txt" "$OUT/run.log" "$OUT/mutmut-cicd-stats.json" "$OUT/results.txt" "$OUT/summary.json"

cp -r "$CODE/lms" "$W/lms"
if [ -d "$CODE/web" ]; then cp -r "$CODE/web" "$W/web"; else mkdir "$W/web"; fi
cp -r /work/dataset/lms/tests "$W/tests"
find "$W" -name __pycache__ -prune -exec rm -rf {} +

cat > "$W/pyproject.toml" <<EOF
[tool.mutmut]
source_paths = ["lms/"]
only_mutate = ["lms/$M/*"]
also_copy = ["tests/", "web/"]
pytest_add_cli_args_test_selection = ["tests/feedback", "tests/heldout", "-k", "$KEXPR", "--ignore-glob=*test_ui_*"]
pytest_add_cli_args = ["--import-mode=importlib", "-p", "no:cacheprovider", "-q"]
EOF

cd "$W"
{
  echo "module=$M"
  echo "code=${2:-dataset/lms/generated}"
  echo "children=$J"
  echo "left_out=test_t_inv_20_a $EXTRA"
  echo "python=$(python -c 'import platform; print(platform.python_version())')"
  echo "mutmut=$(python -c 'import importlib.metadata as m; print(m.version("mutmut"))')"
  echo "pytest=$(python -c 'import importlib.metadata as m; print(m.version("pytest"))')"
  echo "started_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} | tee "$OUT/info.txt"
start=$(date +%s)
mutmut run --max-children "$J" > "$OUT/run.log" 2>&1 || echo "mutmut_exit_code=$?" | tee -a "$OUT/info.txt"
end=$(date +%s)
echo "seconds=$((end - start))" | tee -a "$OUT/info.txt"

mutmut export-cicd-stats >> "$OUT/run.log" 2>&1 || true
cp mutants/mutmut-cicd-stats.json "$OUT/" 2>/dev/null || true
mutmut results --all true > "$OUT/results.txt" 2>&1 || true

python - "$OUT" <<'PY'
import json, pathlib, sys
out = pathlib.Path(sys.argv[1])
info = dict(line.split("=", 1) for line in (out / "info.txt").read_text().splitlines() if "=" in line)
stats = json.loads((out / "mutmut-cicd-stats.json").read_text())
total = stats["total"]
failed = "mutmut_exit_code" in info  # mutmut stopped before checking the mutants (e.g. a failing test)
summary = {
    "module": info["module"], "code": info["code"], "seconds": int(info["seconds"]), **stats,
    "score": round(stats["killed"] / total, 4) if total and not failed else None,
    "score_timeout_killed": round((stats["killed"] + stats["timeout"]) / total, 4) if total and not failed else None,
}
if failed:
    summary["error"] = f"mutmut exit code {info['mutmut_exit_code']}; see run.log"
(out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))
PY
