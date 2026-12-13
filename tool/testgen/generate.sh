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
NAME=$(echo "$MODULE" | tr . _)
NONET="docker run --rm -i --network none --read-only --tmpfs /tmp --tmpfs /home/gen:rw,mode=1777 -v $TOOL:/tool:ro -v $CODE:/code:ro -v $OUT:/out -w /tmp $TEST_IMAGE"

[ -f "$ENV_FILE" ] || { echo "token file $ENV_FILE not found (docs/environment.md, 4a)"; exit 2; }
start=$(date +%s)

# 1. Pynguin + stable tests
sh "$TOOL/run_pynguin.sh" "$CODE" "$MODULE" "$OUT" "$SECONDS_MAX" > "$OUT/run_pynguin.out" 2>&1 || true
t1=$(date +%s)

# 2. Targets for Claude (uncovered functions, or all of them: plan B)
mkdir -p "$OUT/claude"
if [ -s "$OUT/stable/test_$NAME.py" ] && [ -f "$OUT/stable/coverage.json" ]; then
  plan=pynguin+claude
  n=$($NONET python /tool/claude_tests.py --code /code --module "$MODULE" --out /out/claude --coverage /out/stable/coverage.json)
else
  plan=claude-only
  n=$($NONET python /tool/claude_tests.py --code /code --module "$MODULE" --out /out/claude --all)
fi

# 3. Claude writes tests (separate call, never sees the refactoring)
claude_status=skipped
if [ "$n" -gt 0 ]; then
  set +e
  docker run --rm --env-file "$ENV_FILE" -e DISABLE_AUTOUPDATER=1 \
    -v "$CODE:/work/code:ro" -v "$OUT/claude:/work/out" -w /work "$CLAUDE_IMAGE" \
    timeout 150 claude -p "$(cat "$OUT/claude/prompt.txt")" --model "$MODEL" \
      --tools Read,Write --allowedTools Read,Write --permission-mode dontAsk --output-format json \
    > "$OUT/claude/claude.json" 2> "$OUT/claude/claude.err"
  claude_status=$?
  set -e
  if [ -s "$OUT/claude/test_${NAME}_claude.py" ]; then
    $NONET python /tool/stabilize.py "/out/claude/test_${NAME}_claude.py" --code /code --module "$MODULE" \
      --out /out/claude/stable --runs 2 > "$OUT/claude/stabilize.out" 2>&1 || true
  fi
fi
t2=$(date +%s)

# 4. Combined coverage of the stable tests and the summary
dirs=""
[ -s "$OUT/stable/test_$NAME.py" ] && dirs="$dirs /out/stable"
[ -s "$OUT/claude/stable/test_${NAME}_claude.py" ] && dirs="$dirs /out/claude/stable"
[ -n "$dirs" ] && $NONET sh -c "cd /tmp && PYTHONPATH=/code COVERAGE_FILE=/tmp/.coverage \
  python -m coverage run --source=$MODULE -m pytest $dirs -q -p no:cacheprovider; \
  COVERAGE_FILE=/tmp/.coverage python -m coverage json -o /out/coverage.json; \
  COVERAGE_FILE=/tmp/.coverage python -m coverage report" > "$OUT/combined.out" 2>&1 || true
end=$(date +%s)

$NONET python - "$plan" "$claude_status" "$n" "$((t1 - start))" "$((t2 - t1))" "$((end - start))" <<'PY' > "$OUT/summary.json"
import json, sys
from pathlib import Path
plan, claude_status, targets, pyn_s, claude_s, total_s = sys.argv[1:]
out = Path("/out")
def load(p):
    p = out / p
    return json.loads(p.read_text()) if p.is_file() else None
pyn, cl, cov = load("stable/summary.json"), load("claude/stable/summary.json"), load("coverage.json")
print(json.dumps({
    "plan": plan,
    "pynguin": {"tests_kept": pyn and pyn["tests_kept"], "line_coverage": pyn and pyn["line_coverage"], "seconds": int(pyn_s)},
    "claude": {"targets": int(targets), "status": claude_status, "tests_generated": cl and cl["tests_generated"],
               "tests_kept": cl and cl["tests_kept"], "tests_dropped": cl and cl["tests_dropped"], "seconds": int(claude_s)},
    "line_coverage": cov and round(cov["totals"]["percent_covered"], 1),
    "total_seconds": int(total_s),
}, indent=2))
PY
cat "$OUT/summary.json"
