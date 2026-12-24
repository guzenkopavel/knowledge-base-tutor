#!/bin/bash
# Dedicated synthetic pilot. Do not source this launcher.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
export COURSES_HOME="$HOME/.local/share/persea-courses-mv" COURSES_DB_PORT=18649
if lsof -nP -iTCP:18650 -sTCP:LISTEN -t >/dev/null; then
  echo 'Port 18650 in use' >&2
  exit 1
fi
sh services/courses/bootstrap.sh >/dev/null
cfg="$COURSES_HOME/local.env"
if ! grep -q '^export COURSES_VOICE_SECRET=' "$cfg"; then
  printf '\nexport COURSES_VOICE_SECRET=%s\n' "$(openssl rand -hex 32)" >>"$cfg"
fi
. "$cfg"
export COURSES_ORIGIN=http://127.0.0.1:18650
export COURSES_ROUTES=reference,deeptutor COURSES_ENGINE="${COURSES_ENGINE:-deeptutor}"
# Rollback keeps the migrated server and its receipt reader.
export COURSES_LIVE_DIALOGUE="${COURSES_LIVE_DIALOGUE:-1}"
if [[ "$COURSES_LIVE_DIALOGUE" == 1 ]]; then
  export COURSES_WARM_TUTOR="${COURSES_WARM_TUTOR:-1}"
  export COURSES_EARLY_PROOF="${COURSES_EARLY_PROOF:-1}"
  export COURSES_TUTOR_FAST="${COURSES_TUTOR_FAST:-1}"
else
  unset COURSES_WARM_TUTOR COURSES_EARLY_PROOF COURSES_TUTOR_FAST
fi
export COURSES_CONTEXT_TIMEOUT="${COURSES_CONTEXT_TIMEOUT:-15}"
export COURSES_DB_TIMEOUT="${COURSES_DB_TIMEOUT:-15}"
export PATH="$PWD/.venv/bin:$PATH"
test -x .venv/bin/python && test -f apps/courses-web/dist/index.html || exit 1
args=(--publish)
if [[ ! -s "$COURSES_HOME/learner" ]]; then args+=(--new-learner); fi
python -m services.courses.pilot "${args[@]}"
children=()
cleanup() {
  for pid in "${children[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM
if [[ "${PILOT_TEXT_ONLY:-0}" == 1 ]]; then
  unset COURSES_VOICE_SECRET
else
  # Only pass the course channel capability to the speech process.
  ( unset COURSES_SERVER_A COURSES_SERVER_B COURSES_DSN COURSES_ROUTER_ENV \
      OPENROUTER_API_KEY COURSES_COMPANION_CONFIG
    exec bash scripts/course-voice/start.sh
  ) &
  children+=("$!")
fi
python -m services.courses.worker &
children+=("$!")
python -m services.courses.transfer &
children+=("$!")
python -m services.courses.interaction.dispatch &
children+=("$!")
python -m uvicorn services.courses.http:create_app --factory --host 127.0.0.1 --port 18650 --no-access-log &
children+=("$!")
while true; do
  for pid in "${children[@]}"; do kill -0 "$pid" || exit 1; done
  sleep 2
done
