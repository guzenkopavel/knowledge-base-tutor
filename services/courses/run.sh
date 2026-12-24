#!/bin/sh
# Start from repository root after bootstrap and UI build.
set -eu
umask 077
. "${COURSES_HOME:-$HOME/.local/share/persea-courses}/local.env"
export PATH="$PWD/.venv/bin:$PATH"
test -f apps/courses-web/dist/index.html || { echo "Build @persea/courses-web first"; exit 1; }
python -m services.courses.pilot --publish
python -m services.courses.worker &
worker=$!
python -m services.courses.transfer &
maintenance=$!
python -m uvicorn services.courses.http:create_app --factory --host 127.0.0.1 --port "${COURSES_ORIGIN##*:}" --no-access-log &
api=$!
trap 'kill "$worker" "$maintenance" "$api" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM
while kill -0 "$api" && kill -0 "$worker" && kill -0 "$maintenance"; do sleep 2; done
exit 1
