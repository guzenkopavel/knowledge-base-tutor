#!/bin/bash
# Dedicated synthetic benchmark. Both loopback stacks may run concurrently. Restart both before switching engines.
set -euo pipefail
umask 077
# Credentials are read inside Voice only. A parent shell's TTS credentials
# must not reach STT, browser drivers, Courses workers or the model gateway.
if [[ "${COURSES_TTS_ISOLATED:-0}" == 1 ]]; then
  unset XAI_API_KEY FISH_API_KEY OPENROUTER_API_KEY
fi
cd "$(dirname "$0")/../.."
D="$HOME/.local/share/persea-live-dialogue"
runner="$PWD/scripts/course-pilot/live-series.py"
case "${LIVE_VERSION:?}" in
  base) cd "$D/source"; prefix=187; unset COURSES_LIVE_DIALOGUE COURSES_WARM_TUTOR COURSES_EARLY_PROOF COURSES_TUTOR_FAST ;;
  candidate)
    prefix=188
    export COURSES_LIVE_DIALOGUE=1 COURSES_WARM_TUTOR="${COURSES_WARM_TUTOR:-1}"
    export COURSES_EARLY_PROOF="${COURSES_EARLY_PROOF:-1}" COURSES_TUTOR_FAST="${COURSES_TUTOR_FAST:-1}"
    ;;
  *) exit 2 ;;
esac
case "${COURSES_ENGINE:?}" in reference|deeptutor) ;; *) exit 2;; esac
: "${COURSES_ROUTER_ENV:?provide private config path}"
export COURSES_HOME="$D/$LIVE_VERSION" COURSES_DB_PORT="${prefix}49"
if [[ "${COURSES_TTS_ISOLATED:-0}" == 1 ]]; then
  [[ "$LIVE_VERSION" == candidate && "${LIVE_LOCAL_PG:-0}" == 0 ]]
  export COURSES_HOME="$HOME/.local/share/persea-tts-pilot/reference" COURSES_DB_PORT=19549
fi
export VOICE_INPUT_PORT="${prefix}64" COURSES_VOICE_PORT="${prefix}62"
for port in "${prefix}50" "$VOICE_INPUT_PORT" "$COURSES_VOICE_PORT"; do
  if lsof -t -iTCP:"$port" -sTCP:LISTEN >/dev/null; then echo "Busy: $port" >&2; exit 1; fi
done
if [[ "${LIVE_LOCAL_PG:-0}" == 1 ]]; then
  data="$D/native/$LIVE_VERSION"
  [[ -f "$data/.provisioned" ]]
  "$D/native/pg/bin/pg_ctl" -D "$data" status >/dev/null
  lsof -nP -a -p "$(head -1 "$data/postmaster.pid")" -iTCP:"$COURSES_DB_PORT" -sTCP:LISTEN -t >/dev/null
else
  sh services/courses/bootstrap.sh >/dev/null
fi
source "$COURSES_HOME/local.env"
export COURSES_ORIGIN="http://127.0.0.1:${prefix}50"
export COURSES_VOICE_URL="ws://127.0.0.1:$COURSES_VOICE_PORT/course.v1"
export COURSES_ROUTES=reference,deeptutor COURSES_CONTEXT_TIMEOUT=15 COURSES_DB_TIMEOUT=15
if [[ "${COURSES_TTS_ISOLATED:-0}" == 1 && "$COURSES_ENGINE" == reference ]]; then
  export COURSES_ROUTES=reference
fi
export COURSES_VOICE_SECRET="$(openssl rand -hex 32)"
export PATH="$PWD/.venv/bin:$PATH"
test -s apps/courses-web/dist/index.html
test -s .venv/cv-speaker/voice.onnx
python -m services.courses.pilot --publish
children=()
cleanup(){
  for pid in "${children[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM
export VOICE_INPUT_TOKEN="$(openssl rand -hex 32)"
export WHISPER_MLX_MODEL="$PWD/.venv/cv-base"
(
  unset COURSES_SERVER_A COURSES_SERVER_B COURSES_DSN COURSES_ROUTER_ENV OPENROUTER_API_KEY COURSES_COMPANION_CONFIG COURSES_VOICE_SECRET
  exec bash scripts/course-voice/input.sh
) &
input=$!
children+=("$input")
for i in {1..180}; do
  kill -0 "$input"
  if lsof -a -p "$input" -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null; then break; fi
  sleep 1
done
lsof -a -p "$input" -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null
(
  unset COURSES_SERVER_A COURSES_SERVER_B COURSES_DSN COURSES_ROUTER_ENV OPENROUTER_API_KEY COURSES_COMPANION_CONFIG
  if [[ "$LIVE_VERSION" == base ]]; then
    # Frozen launcher hardcodes 18562. Reuse its exact factories on a dedicated port.
    exec node --import tsx --input-type=module <<'JS'
import {speakerFactory} from './services/voice-api/src/course-speaker.ts'
import {courseServer} from './services/voice-api/src/course-call.ts'
import {courseChannel} from './services/voice-api/src/course-channel.ts'
const env = process.env
courseServer({port:Number(env.COURSES_VOICE_PORT),origin:env.COURSES_ORIGIN,
  inputToken:env.VOICE_INPUT_TOKEN,speaker:speakerFactory('.venv/cv-speaker/voice.onnx'),
  ingress:courseChannel(env.COURSES_ORIGIN,env.COURSES_VOICE_SECRET),
  inputUrl:'ws://127.0.0.1:'+env.VOICE_INPUT_PORT})
JS
  else
    if [[ "${COURSES_TTS_PILOT:-}" == synthetic ]]; then
      : "${COURSES_TTS_DIRECTORY:?private pilot directory}"
      [[ "${COURSES_TTS_ISOLATED:-0}" == 1 ]] || exit 2
    fi
    exec node --import tsx scripts/course-voice/server.ts
  fi
) &
children+=("$!")
unset VOICE_INPUT_TOKEN
for module in worker transfer interaction.dispatch; do
  python -m "services.courses.$module" &
  children+=("$!")
done
python -m uvicorn services.courses.http:create_app --factory --host 127.0.0.1 --port "${prefix}50" --no-access-log &
children+=("$!")
# Attest only the synthetic harness. No changes to the frozen source tree.
if [[ "${LIVE_FORMAL:-0}" == 1 ]]; then python "$runner" stamp "${children[@]}"; fi
while true; do
  for pid in "${children[@]}"; do kill -0 "$pid"; done
  sleep 2
done
