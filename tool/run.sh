#!/bin/sh
# Starts the RefactorIt service on this computer only (127.0.0.1), independent of any app (#288); macOS and Linux.
# The same as tool/run.ps1: its own virtual environment in the repository (.venv-tool, not committed).
#   sh tool/run.sh                 real engine, port 8000
#   ENGINE=fake PORT=8001 sh tool/run.sh
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
ENGINE=${ENGINE:-real}
PORT=${PORT:-8000}
DATA=${DATA:-$repo/.work/tool}
ENV_FILE=${ENV_FILE:-$repo/.env}

venv=$repo/.venv-tool
requirements=$repo/tool/server/requirements.txt
if [ ! -x "$venv/bin/python" ]; then
  echo "Creating the virtual environment $venv (once) ..."
  python3 -m venv "$venv"
fi
if ! cmp -s "$requirements" "$venv/requirements.installed"; then
  echo "Installing the service's packages (once; needs the internet) ..."
  "$venv/bin/python" -m pip install --disable-pip-version-check --quiet -r "$requirements"
  cp "$requirements" "$venv/requirements.installed"
fi

if [ "$ENGINE" = real ]; then
  [ -f "$ENV_FILE" ] || echo "WARNING: token file not found: $ENV_FILE (jobs will fail without it)." >&2
  docker info --format '{{.ServerVersion}}' >/dev/null 2>&1 \
    || echo "WARNING: Docker is not running: start it before starting a job." >&2
fi

echo
echo "RefactorIt: http://127.0.0.1:$PORT   (engine: $ENGINE, data: $DATA)"
echo "Stop with Ctrl+C."
echo
TOOL_ENGINE=$ENGINE TOOL_ENV_FILE=$ENV_FILE TOOL_DATA=$DATA PYTHONUNBUFFERED=1 \
  exec "$venv/bin/python" -m uvicorn tool.server.app:app --host 127.0.0.1 --port "$PORT"
