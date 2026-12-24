#!/bin/bash
# Start a dedicated Courses listener and local Pipecat. Existing personal calls
# and credentials stay on their own listeners. Run after provisioning the model.
set -eu
cd "$(dirname "$0")/../.."
: "${COURSES_VOICE_SECRET:?source the disposable pilot env first}"
export VOICE_INPUT_TOKEN="$(openssl rand -hex 32)"
export WHISPER_MLX_MODEL="${WHISPER_MLX_MODEL:-$PWD/.venv/cv-base}"
export VOICE_INPUT_PORT="${VOICE_INPUT_PORT:-18564}"
if lsof -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null || lsof -iTCP:"${COURSES_VOICE_PORT:-18562}" -sTCP:LISTEN -t >/dev/null; then
  echo "Course listener already running" >&2
  exit 1
fi
bash scripts/course-voice/input.sh &
sidecar=$!
server=
cleanup() {
  if [ -n "$server" ]; then kill "$server" 2>/dev/null || true; fi
  kill "$sidecar" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
for i in {1..180}; do
  kill -0 "$sidecar" || exit 1
  if lsof -a -p "$sidecar" -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null; then break; fi
  sleep 1
done
lsof -a -p "$sidecar" -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null || exit 1
node --import tsx scripts/course-voice/server.ts &
server=$!
while kill -0 "$sidecar" && kill -0 "$server"; do sleep 2; done
exit 1
