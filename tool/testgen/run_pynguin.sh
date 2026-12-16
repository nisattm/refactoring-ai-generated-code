#!/bin/sh
# Generate tests for one Python module with Pynguin, without network, then make
# them stable on the original code (stabilize.py: internal assertions removed,
# tests run twice, failing or unstable tests dropped) and report the coverage.
#
# Usage: sh tool/testgen/run_pynguin.sh <code folder> <module name> <output folder> [seconds]
#   code folder   folder that contains the module (mounted read-only)
#   module name   e.g. inventory or pkg.mod
#   output folder where the tests and the logs are written
#   seconds       Pynguin search time (default 60)
# Output: <output folder>/test_<module>.py (as generated) and
#         <output folder>/stable/ (test_<module>.py, summary.json).
set -eu
if [ $# -lt 3 ]; then
  echo "usage: sh tool/testgen/run_pynguin.sh <code folder> <module name> <output folder> [seconds]" >&2
  exit 2
fi
# Windows (Git's sh): pwd -W gives C:/Users/... for the Docker mounts; /c/Users/... mounts an empty folder
# with MSYS_NO_PATHCONV=1 on some machines (13 December). Elsewhere pwd -W fails and pwd is used.
export MSYS_NO_PATHCONV=1

CODE=$(cd "$1" && { pwd -W 2>/dev/null || pwd; })
MODULE=$2
mkdir -p "$3"
OUT=$(cd "$3" && { pwd -W 2>/dev/null || pwd; })
SECONDS_MAX=${4:-60}
IMAGE=${PYNGUIN_IMAGE:-refactoring-pynguin}
# The tests run in the tool's image (Python 3.14), where the refactored code runs too
TEST_IMAGE=${TEST_IMAGE:-refactoring-env}
TOOL=$(cd "$(dirname "$0")" && { pwd -W 2>/dev/null || pwd; })
# SIMPLE: assertions on the values seen while the tests run. The default (MUTATION_ANALYSIS) also runs every
# test on mutants of the module, which took about 40 s more on 300-500 line files; stabilize.py removes the
# assertions on internal details either way.
ASSERTIONS=${ASSERTIONS:-SIMPLE}
TESTS=test_$(echo "$MODULE" | tr . _).py
# labels of generate.sh, so that its stop also removes these containers
LABELS="--label testgen.job=${TESTGEN_JOB:-tg-$$} --label testgen.module=$MODULE"

start=$(date +%s)
set +e
docker run --rm $LABELS --network none --read-only --tmpfs /tmp --tmpfs /home/gen:rw,mode=1777 \
  -v "$CODE:/code:ro" -v "$OUT:/out" "$IMAGE" \
  timeout $((SECONDS_MAX + 60)) pynguin \
    --project-path /code --output-path /out --module-name "$MODULE" \
    --maximum-search-time "$SECONDS_MAX" --assertion-generation "$ASSERTIONS" --report-dir /out/report -v --log-file /out/pynguin.log \
  > "$OUT/pynguin.out" 2>&1
gen_status=$?
mid=$(date +%s)

docker run --rm $LABELS --network none --read-only --tmpfs /tmp --tmpfs /home/gen:rw,mode=1777 \
  -v "$TOOL:/tool:ro" -v "$CODE:/code:ro" -v "$OUT:/out" -w /tmp "$TEST_IMAGE" \
  python /tool/stabilize.py "/out/$TESTS" --code /code --module "$MODULE" --out /out/stable --runs 2 --coverage \
  > "$OUT/stabilize.out" 2>&1
test_status=$?
set -e
end=$(date +%s)

{
  echo "module=$MODULE"
  echo "search_seconds=$SECONDS_MAX"
  echo "generation_status=$gen_status"
  echo "generation_seconds=$((mid - start))"
  echo "stabilize_status=$test_status"
  echo "stabilize_seconds=$((end - mid))"
} > "$OUT/info.txt"
cat "$OUT/info.txt"
cat "$OUT/stabilize.out"
