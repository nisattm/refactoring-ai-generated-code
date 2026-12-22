#!/bin/sh
# Test generation for several modules of one code folder at the same time
# (Week 8, test generation, task 5: zip / several modules). Each module runs
# generate.sh in its own process; at most PARALLEL at once (default 3). The
# Claude calls of all modules share CLAUDE_MAX slots (default 3, Işıl).
#
# Usage: sh tool/testgen/generate_many.sh <code folder> <modules|auto> <output folder> [pynguin seconds]
#   modules  comma-separated module names (e.g. pricing,orders,shop.cart), or
#            "auto": every top-level .py file of the code folder (test files and
#            __init__.py left out). The tool will pass the modules chosen on the
#            evaluation screen (Fatima's module list).
# Output: <out>/<module>/ (as generate.sh) and <out>/summary.json (all modules,
# wall-clock seconds of the whole run).
# Stopping (SIGTERM, Ctrl+C): no new module starts, the running modules stop at their next step, every
# container of the job is removed at once (Nisa, review of #260).
set -eu
if [ $# -lt 3 ]; then
  echo "usage: sh tool/testgen/generate_many.sh <code folder> <modules|auto> <output folder> [pynguin seconds]" >&2
  exit 2
fi
# Windows (Git's sh): pwd -W gives C:/Users/... for the Docker mounts; /c/Users/... mounts an empty folder
# with MSYS_NO_PATHCONV=1 on some machines (13 December). Elsewhere pwd -W fails and pwd is used.
export MSYS_NO_PATHCONV=1

CODE=$(cd "$1" && { pwd -W 2>/dev/null || pwd; })
LIST=$2
mkdir -p "$3"
OUT=$(cd "$3" && { pwd -W 2>/dev/null || pwd; })
SECONDS_MAX=${4:-60}
PARALLEL=${PARALLEL:-3}
TOOL=$(cd "$(dirname "$0")" && { pwd -W 2>/dev/null || pwd; })

if [ "$LIST" = auto ]; then
  LIST=$(cd "$CODE" && ls *.py 2>/dev/null | grep -v -e '^test_' -e '_test\.py$' -e '^__init__\.py$' \
         -e '^conftest\.py$' | sed 's/\.py$//' | tr '\n' ',' | sed 's/,$//')
fi
[ -n "$LIST" ] || { echo "no modules"; exit 2; }
echo "modules: $LIST (at most $PARALLEL at once)"

# One set of Claude slots for the whole job: at most CLAUDE_MAX Claude calls at once over all modules
CLAUDE_SLOTS=$OUT/.claude-slots
rm -rf "$CLAUDE_SLOTS"
mkdir -p "$CLAUDE_SLOTS"
export CLAUDE_SLOTS
# one job: the same container label and the same stop file for all modules
TESTGEN_JOB=${TESTGEN_JOB:-tg-$$-$(date +%s)}   # the engine gives its job id, to remove the containers itself
TESTGEN_STOP=$OUT/.stop
rm -f "$TESTGEN_STOP"
export TESTGEN_JOB TESTGEN_STOP
runner=""
stop_job() {
  trap - TERM INT
  : > "$TESTGEN_STOP"
  [ -n "$runner" ] && kill "$runner" 2>/dev/null
  ids=$(docker ps -q --filter "label=testgen.job=$TESTGEN_JOB" 2>/dev/null)
  [ -n "$ids" ] && docker rm -f $ids > /dev/null 2>&1
  exit "$1"
}
trap 'stop_job 143' TERM
trap 'stop_job 130' INT

start=$(date +%s)
echo "$LIST" | tr ',' '\n' | xargs -P "$PARALLEL" -I{} \
  sh -c '[ -e "$TESTGEN_STOP" ] && exit 0; sh "$0/generate.sh" "$1" "$2" "$3/$2" "$4" > "$3/$2.log" 2>&1; echo "done: $2"' \
  "$TOOL" "$CODE" {} "$OUT" "$SECONDS_MAX" &
runner=$!
wait "$runner" || true
end=$(date +%s)

# the summary runs in the test image: no Python needed on the computer (python3 is a Store shortcut on Windows)
docker run --rm -i --label "testgen.job=$TESTGEN_JOB" --network none -v "$OUT:/out" "${TEST_IMAGE:-refactoring-env}" \
  python - /out "$LIST" "$((end - start))" "$PARALLEL" <<'PY' > "$OUT/summary.json"
import json, sys
from pathlib import Path
out, modules, seconds, parallel = Path(sys.argv[1]), sys.argv[2].split(","), int(sys.argv[3]), int(sys.argv[4])
results = {}
for m in modules:
    f = out / m / "summary.json"
    results[m] = json.loads(f.read_text()) if f.is_file() else {"error": f"no summary, see {m}.log"}
print(json.dumps({"modules": results, "parallel": parallel, "wall_seconds": seconds}, indent=2))
PY
cat "$OUT/summary.json"
