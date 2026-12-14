#!/bin/sh
# Characterization tests for one module: Pynguin first, then Claude for the
# functions Pynguin's stable tests leave uncovered (plan B: Claude for every
# public function if Pynguin fails). All tests pass stabilize.py; the result is
# the stable tests of both and their combined coverage.
#
# Usage: sh tool/testgen/generate.sh <code folder> <module name> <output folder> [pynguin seconds]
# Needs: images refactoring-pynguin (generation) and refactoring-env (Claude, tests); the token file .env (or ENV_FILE=...).
# Claude runs with network (model calls only; tools Read and Write, no shell),
# the tests always run without network.
#
# Output: <out>/stable/ (Pynguin), <out>/claude/stable/ (Claude), <out>/summary.json
set -eu
# Windows (Git's sh): pwd -W gives C:/Users/... for the Docker mounts; /c/Users/... mounts an empty folder
# with MSYS_NO_PATHCONV=1 on some machines (13 December). Elsewhere pwd -W fails and pwd is used.
export MSYS_NO_PATHCONV=1

CODE=$(cd "$1" && { pwd -W 2>/dev/null || pwd; })
MODULE=$2
mkdir -p "$3"
OUT=$(cd "$3" && { pwd -W 2>/dev/null || pwd; })
SECONDS_MAX=${4:-60}
TOOL=$(cd "$(dirname "$0")" && { pwd -W 2>/dev/null || pwd; })
PYNGUIN_IMAGE=${PYNGUIN_IMAGE:-refactoring-pynguin}
CLAUDE_IMAGE=${CLAUDE_IMAGE:-refactoring-env}
TEST_IMAGE=${TEST_IMAGE:-refactoring-env}   # tests and helper scripts: Python 3.14, as the refactored code
ENV_FILE=${ENV_FILE:-.env}
MODEL=${MODEL:-claude-sonnet-5-5}
BATCH=${BATCH:-5}                     # functions per Claude call
MAX_TESTS=${MAX_TESTS:-4}             # tests per function asked of Claude (output tokens = time and cost)
CLAUDE_MAX=${CLAUDE_MAX:-3}           # Claude calls of the whole job at once (Işıl, 13 December)
CLAUDE_TIMEOUT=${CLAUDE_TIMEOUT:-150} # seconds per call
COVERAGE_WARNING=${COVERAGE_WARNING:-60}  # line coverage below this: coverage_warning (docs/tool-api.md 3.3)
NAME=$(echo "$MODULE" | tr . _)
nonet() {   # helper scripts and tests: no network, read-only code; a function, so paths with spaces stay whole
  docker run --rm -i --network none --read-only --tmpfs /tmp --tmpfs /home/gen:rw,mode=1777 \
    -v "$TOOL:/tool:ro" -v "$CODE:/code:ro" -v "$OUT:/out" -w /tmp "$TEST_IMAGE" "$@"
}

rm -f "$OUT/summary.json"   # the engine takes a parsing summary.json as "tests ready"
start=$(date +%s)
# Whatever happens, there is a summary at the end: a failed one if the script stops early (Fatima, 13 Dec)
finish() {
  [ -s "$OUT/summary.json" ] && return 0
  printf '{"status": "failed", "plan": null, "kept": {"pynguin": 0, "claude": 0}, "dropped": 0, "line_coverage": null, "coverage_warning": true, "seconds": %s, "total_seconds": %s, "error": "generate.sh stopped before the end; see the log of %s"}\n' \
    "$(( $(date +%s) - start ))" "$(( $(date +%s) - start ))" "$MODULE" > "$OUT/summary.json"
}
trap finish EXIT
trap 'exit 143' TERM INT   # stopped by the engine or Ctrl+C: still write the failed summary
[ -f "$ENV_FILE" ] || { echo "token file $ENV_FILE not found (docs/environment.md, 4a)"; exit 2; }
if [ -z "${CLAUDE_SLOTS:-}" ]; then   # run alone: own slots, cleared from an earlier interrupted run
  CLAUDE_SLOTS=$OUT/.claude-slots
  rm -rf "$CLAUDE_SLOTS"
fi

# 1. Pynguin + stable tests
sh "$TOOL/run_pynguin.sh" "$CODE" "$MODULE" "$OUT" "$SECONDS_MAX" > "$OUT/run_pynguin.out" 2>&1 || true
t1=$(date +%s)

# 2. Targets for Claude (uncovered functions, or all of them: plan B)
rm -rf "$OUT/claude"
mkdir -p "$OUT/claude"
if [ -s "$OUT/stable/test_$NAME.py" ] && [ -f "$OUT/stable/coverage.json" ]; then
  plan=pynguin+claude
  n=$(nonet python /tool/claude_tests.py --code /code --module "$MODULE" --out /out/claude --batch "$BATCH" --max-tests "$MAX_TESTS" \
      --coverage /out/stable/coverage.json)
else
  plan=claude-only
  n=$(nonet python /tool/claude_tests.py --code /code --module "$MODULE" --out /out/claude --batch "$BATCH" --max-tests "$MAX_TESTS" --all)
fi

# 3. Claude writes tests (separate calls, never see the refactoring): one call per batch of at most
#    BATCH functions, in parallel, but at most CLAUDE_MAX calls of the whole job at once. The slots are
#    folders in CLAUDE_SLOTS (mkdir is atomic); generate_many.sh gives all modules the same folder.
claude_call() {
  while :; do
    slot=1
    while [ "$slot" -le "$CLAUDE_MAX" ]; do
      if mkdir "$CLAUDE_SLOTS/$slot" 2>/dev/null; then
        docker run --rm --env-file "$ENV_FILE" -e DISABLE_AUTOUPDATER=1 \
          -v "$CODE:/work/code:ro" -v "$OUT/claude:/work/out" -w /work "$CLAUDE_IMAGE" \
          timeout "$CLAUDE_TIMEOUT" claude -p "$(cat "$OUT/claude/prompt_$1.txt")" --model "$MODEL" \
            --tools Read,Write --allowedTools Read,Write --permission-mode dontAsk --output-format json \
          > "$OUT/claude/claude_$1.json" 2> "$OUT/claude/claude_$1.err"
        echo $? > "$OUT/claude/status_$1"
        rmdir "$CLAUDE_SLOTS/$slot"
        return 0
      fi
      slot=$((slot + 1))
    done
    sleep 1
  done
}

if [ "$n" -gt 0 ]; then
  set +e
  mkdir -p "$CLAUDE_SLOTS"
  i=1
  while [ "$i" -le "$n" ]; do claude_call "$i" & i=$((i + 1)); done
  wait
  nonet python /tool/claude_tests.py --code /code --module "$MODULE" --out /out/claude --merge > /dev/null
  set -e
  if [ -s "$OUT/claude/test_${NAME}_claude.py" ]; then
    nonet python /tool/stabilize.py "/out/claude/test_${NAME}_claude.py" --code /code --module "$MODULE" \
      --out /out/claude/stable --runs 2 > "$OUT/claude/stabilize.out" 2>&1 || true
  fi
fi
t2=$(date +%s)

# 4. Combined coverage of the stable tests and the summary
dirs=""
[ -s "$OUT/stable/test_$NAME.py" ] && dirs="$dirs /out/stable"
[ -s "$OUT/claude/stable/test_${NAME}_claude.py" ] && dirs="$dirs /out/claude/stable"
[ -n "$dirs" ] && nonet sh -c "cd /tmp && PYTHONPATH=/code COVERAGE_FILE=/tmp/.coverage \
  python -m coverage run --source=$MODULE -m pytest $dirs -q -p no:cacheprovider; \
  COVERAGE_FILE=/tmp/.coverage python -m coverage json -o /out/coverage.json; \
  COVERAGE_FILE=/tmp/.coverage python -m coverage report" > "$OUT/combined.out" 2>&1 || true
end=$(date +%s)

nonet python - "$plan" "$n" "$((t1 - start))" "$((t2 - t1))" "$((end - start))" "$COVERAGE_WARNING" <<'PY' > "$OUT/summary.tmp"
import json, sys
from pathlib import Path
plan, batches, pyn_s, claude_s, total_s, warn_below = sys.argv[1:]
out = Path("/out")
def load(p):
    p = out / p
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None
pyn, cl, cov = load("stable/summary.json"), load("claude/stable/summary.json"), load("coverage.json")
calls = []
for i in range(1, int(batches) + 1):
    answer = load(f"claude/claude_{i}.json") or {}
    usage = answer.get("usage") or {}
    status = (out / f"claude/status_{i}").read_text().strip() if (out / f"claude/status_{i}").is_file() else None
    calls.append({
        "batch": i, "exit": int(status) if status and status.lstrip("-").isdigit() else status,
        "timed_out": status == "124", "is_error": answer.get("is_error"),
        "seconds": round(answer["duration_ms"] / 1000, 1) if answer.get("duration_ms") else None,
        "usd": answer.get("total_cost_usd"),
        "tokens": {k: usage.get(k) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                             "cache_read_input_tokens")},
    })
line = cov and round(cov["totals"]["percent_covered"], 1)
kept = {"pynguin": (pyn or {}).get("tests_kept") or 0, "claude": (cl or {}).get("tests_kept") or 0}
print(json.dumps({
    # fields of docs/tool-api.md, 3.3 (tests)
    "status": "done" if sum(kept.values()) else "failed",
    "plan": plan,
    "kept": kept,
    "dropped": len((pyn or {}).get("tests_dropped") or []) + len((cl or {}).get("tests_dropped") or []),
    "line_coverage": line,
    "coverage_warning": line is None or line < float(warn_below),
    "seconds": int(total_s),
    # details
    "pynguin": {"tests_kept": pyn and pyn["tests_kept"], "line_coverage": pyn and pyn["line_coverage"], "seconds": int(pyn_s)},
    "claude": {"targets": len(load("claude/targets.json") or []), "batches": int(batches), "calls": calls,
               "usd": round(sum(c["usd"] or 0 for c in calls), 4),
               "tests_generated": cl and cl["tests_generated"], "tests_kept": cl and cl["tests_kept"],
               "tests_dropped": cl and cl["tests_dropped"], "seconds": int(claude_s),
               # batches left out of the joined file: they did not parse or an import failed (claude_tests.merge)
               "broken_batches": (load("claude/merge.json") or {}).get("broken_parts") or []},
    "total_seconds": int(total_s),
}, indent=2))
PY
mv "$OUT/summary.tmp" "$OUT/summary.json"   # whole file at once: the engine waits for it to parse
cat "$OUT/summary.json"
