#!/bin/sh
# Generate tests for one Python module with Pynguin, without network, then run
# them once on the original code and report the coverage.
#
# Usage: sh tool/testgen/run_pynguin.sh <code folder> <module name> <output folder> [seconds]
#   code folder   folder that contains the module (mounted read-only)
#   module name   e.g. inventory or pkg.mod
#   output folder where the tests and the logs are written
#   seconds       Pynguin search time (default 60)
set -eu

CODE=$(cd "$1" && pwd)
MODULE=$2
mkdir -p "$3"
OUT=$(cd "$3" && pwd)
SECONDS_MAX=${4:-60}
IMAGE=${PYNGUIN_IMAGE:-refactoring-pynguin}

start=$(date +%s)
set +e
docker run --rm --network none --read-only --tmpfs /tmp --tmpfs /home/gen:rw,mode=1777 \
  -v "$CODE:/code:ro" -v "$OUT:/out" "$IMAGE" \
  timeout $((SECONDS_MAX + 60)) pynguin \
    --project-path /code --output-path /out --module-name "$MODULE" \
    --maximum-search-time "$SECONDS_MAX" --report-dir /out/report -v --log-file /out/pynguin.log \
  > "$OUT/pynguin.out" 2>&1
gen_status=$?
mid=$(date +%s)

docker run --rm --network none --read-only --tmpfs /tmp --tmpfs /home/gen:rw,mode=1777 \
  -v "$CODE:/code:ro" -v "$OUT:/out" -e PYTHONPATH=/code -w /tmp "$IMAGE" \
  python -m pytest /out -q -p no:cacheprovider --cov="$MODULE" --cov-report=term \
  > "$OUT/pytest.out" 2>&1
test_status=$?
set -e
end=$(date +%s)

{
  echo "module=$MODULE"
  echo "search_seconds=$SECONDS_MAX"
  echo "generation_status=$gen_status"
  echo "generation_seconds=$((mid - start))"
  echo "tests_status=$test_status"
  echo "tests_seconds=$((end - mid))"
} > "$OUT/info.txt"
cat "$OUT/info.txt"
tail -n 15 "$OUT/pytest.out"
