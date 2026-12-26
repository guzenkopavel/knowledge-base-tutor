#!/bin/bash
set -euo pipefail
umask 077
[[ "${1:-}" == "--allow-paid" && "${2:-}" =~ ^[ABCD]$ ]] || { echo 'Explicit paid authorization and arm required' >&2; exit 2; }
: "${COURSES_LATENCY_ROOT:?}" "${COURSES_ROUTER_ENV:?}" "${COURSES_TTS_DIRECTORY:?}"
root="$COURSES_LATENCY_ROOT"
base="$HOME/.local/share/persea-tts-pilot/ll5"
arm="$2"
matrix3="${COURSES_MATRIX3_APPROVED:-0}"
matrix2="${COURSES_MATRIX_APPROVED:-0}"
[[ ! ${COURSES_MATRIX3_APPROVED+x} || "$matrix3" == 1 ]] || exit 2
[[ "$matrix2" =~ ^[01]$ && ! ( "$matrix2" == 1 && "$matrix3" == 1 ) ]] || exit 2
matrix_active=0
if [[ "$matrix2" == 1 || "$matrix3" == 1 ]]; then matrix_active=1; fi
reuse="${COURSES_TURN_DISPATCH_REUSE:-0}"
[[ "$matrix3" =~ ^[01]$ && "$reuse" =~ ^[01]$ ]] || exit 2
if [[ "$matrix3" == 1 ]]; then
  [[ ! ${COURSES_MATRIX_APPROVED+x} && "${COURSES_DIALOGUE_CAMPAIGN:-}" == matrix3 &&
     "${COURSES_MATRIX3_GENERATION:-}" == r1 ]] || exit 2
  if [[ "$arm" == D ]]; then [[ "$reuse" == 1 ]] || exit 2
  else [[ "$reuse" == 0 ]] || exit 2; fi
else
  [[ "$reuse" == 0 && "${COURSES_DIALOGUE_CAMPAIGN:-}" != matrix3 &&
     ! ${COURSES_MATRIX3_GENERATION+x} ]] || exit 2
fi
if [[ "${COURSES_QUALITY_TAIL+x}" == x ]]; then
  [[ "$COURSES_QUALITY_TAIL" == 1 && "${COURSES_QUALITY_APPROVED:-0}" == 1 ]] || exit 2
fi
quality=quality1
if [[ "${COURSES_QUALITY_TAIL:-}" == 1 ]]; then quality=quality2; fi
# These modes own disjoint resources and may never be combined.
if [[ "${COURSES_QUALITY_APPROVED:-0}" == 1 ]]; then
  [[ "$matrix_active" != 1 && "${COURSES_VOICE_MEMORY_MODE:-0}" != 1 &&
     "${COURSES_LATENCY_DIAG:-0}" == 1 && "${COURSES_TTS_COMPARE:-0}" == 1 &&
     "${COURSES_DIALOGUE_MODE:-0}" == 1 && "${COURSES_DIALOGUE_CAMPAIGN:-}" == "$quality-$arm" &&
     "${COURSES_QUALITY_ENGINE:-}" =~ ^(reference|deeptutor)$ && "$arm" =~ ^[AD]$ &&
     "${COURSES_TTS_COMPARE_RESUME:-0}" != 1 && "${COURSES_TTS_BUNDLE:-0}" != 1 &&
     "${COURSES_LATENCY_DRY:-0}" != 1 ]] || exit 2
elif [[ "$matrix_active" == 1 ]]; then
  [[ "${COURSES_LATENCY_DIAG:-0}" == 1 && "${COURSES_TTS_COMPARE:-0}" == 1 &&
     ( "${COURSES_DIALOGUE_CAMPAIGN:-}" == matrix2 || "${COURSES_DIALOGUE_CAMPAIGN:-}" == matrix3 ) && "${COURSES_DIALOGUE_MODE:-0}" != 1 && "${COURSES_VOICE_MEMORY_MODE:-0}" != 1 &&
     "${COURSES_TTS_COMPARE_RESUME:-0}" != 1 && "${COURSES_TTS_BUNDLE:-0}" != 1 &&
     "${COURSES_LATENCY_DRY:-0}" != 1 && "$arm" =~ ^[AD]$ ]] || exit 2
fi
if [[ "${COURSES_LATENCY_DRY:-0}" == 1 ]]; then
  [[ "$COURSES_TTS_DIRECTORY" == "$base/dry1" ]] || exit 2
  export COURSES_TTS_CREDENTIALS="$COURSES_ROUTER_ENV" COURSES_TTS_XAI_KEYCHAIN=0
else
  if [[ "${COURSES_LATENCY_DIAG:-0}" == 1 ]]; then
    if [[ "${COURSES_TTS_COMPARE:-0}" == 1 ]]; then
      block=block4
      if [[ "${COURSES_TTS_COMPARE_RESUME:-0}" == 1 ]]; then block=block4-resume; fi
      if [[ "${COURSES_TTS_BUNDLE:-0}" == 1 ]]; then
        [[ "${COURSES_TTS_COMPARE_RESUME:-0}" != 1 ]] || exit 2
        block=block5
      fi
      if [[ "${COURSES_QUALITY_APPROVED:-0}" == 1 ]]; then
        block="$quality"
      elif [[ "$matrix_active" == 1 ]]; then
        block="${COURSES_DIALOGUE_CAMPAIGN:?}"
        if [[ "$matrix3" == 1 ]]; then block=matrix3-r1; fi
      elif [[ "${COURSES_DIALOGUE_MODE:-0}" == 1 ]]; then
        [[ "${COURSES_TTS_COMPARE_RESUME:-0}" != 1 && "${COURSES_TTS_BUNDLE:-0}" != 1 ]] || exit 2
        block="${COURSES_DIALOGUE_CAMPAIGN:-dialogue1}"
        [[ "$block" == dialogue1 || "$block" == dialogue2 || "$block" == dialogue3 || "$block" == "voice-memory1-$arm" || "$block" == "voice-memory2-$arm" || "$block" == "voice-memory3-$arm" || "$block" == "voice-memory4-$arm" || "$block" == "voice-memory5-$arm" ]] || exit 2
        if [[ "$block" == dialogue3 ]]; then
          [[ "$arm" == D && "${COURSES_CONFIRMED_PREDECESSOR_DISPATCH:-0}" == 1 ]] || exit 2
        fi
      fi
      [[ "$COURSES_TTS_DIRECTORY" == "$base/$block" && "$arm" =~ ^[AD]$ ]] || exit 2
      if [[ "${COURSES_QUALITY_APPROVED:-0}" == 1 ]]; then
        "$root/.venv/bin/python" -c '
import hashlib,json,os,sys
from pathlib import Path
sys.path.insert(0, str(Path(os.environ["COURSES_LATENCY_ROOT"])/"scripts/course-pilot"))
from latency_quality_guard import private_file, verify_plan, quality_base
p=Path(os.environ["COURSES_TTS_DIRECTORY"])
if p!=quality_base() or p.is_symlink() or p.resolve(strict=True)!=p or p.stat().st_uid!=os.getuid() or p.stat().st_mode&0o777!=0o700:
    raise ValueError("Unsafe quality directory")
data=private_file(p/"plan.json")
seal=json.loads(private_file(p/"seal.json"))
if seal["files"]["plan.json"] != hashlib.sha256(data).hexdigest():
    raise ValueError("Changed quality plan")
plan=json.loads(data)
verify_plan(plan,seal["sources"])
slot=os.environ["COURSES_COMPARE_SLOT"]
blocks=[b for b in plan["blocks"] if b["sha"]==slot]
if len(blocks)!=1 or blocks[0]["group"]!=[sys.argv[1],os.environ["COURSES_QUALITY_ENGINE"]]:
    raise ValueError("Wrong quality block")
private_file(p/("block-"+slot+".start"))
subjects=[s for i in blocks[0]["actions"] for s in plan["actions"][i]["subjects"]]
if json.loads(os.environ["COURSES_TTS_SUBJECTS"])!=[["a","demo",s] for s in subjects]:
    raise ValueError("Wrong quality subjects")
' "$arm"
      elif [[ "$matrix_active" == 1 ]]; then
        matrix_engine="$("$root/.venv/bin/python" "$root/scripts/course-pilot/latency_matrix_guard.py" stage "$arm")"
        [[ "$matrix_engine" == reference || "$matrix_engine" == deeptutor ]] || exit 2
      else
      "$root/.venv/bin/python" -c '
import json,os,sys
from pathlib import Path
from uuid import UUID
p=Path(os.environ["COURSES_TTS_DIRECTORY"])
slot=os.environ["COURSES_COMPARE_SLOT"]
assert str(UUID(slot)) == slot
rows=[r for r in json.loads((p/"plan.json").read_text())["slots"] if r["slot"]==slot and r["arm"]==sys.argv[1]]
assert len(rows)==1 and json.loads(os.environ["COURSES_TTS_SUBJECTS"]) == [["a","demo",rows[0]["subject"]]]
' "$arm"
      fi
    else
      [[ "$COURSES_TTS_DIRECTORY" == "$base/block3" ]] || exit 2
    fi
  else
    [[ "$COURSES_TTS_DIRECTORY" == "$base/block1" ]] || exit 2
  fi
fi
read -r variant memory prepare < <("$root/.venv/bin/python" "$root/scripts/course-pilot/latency_arms.py" "$arm")
export COURSES_TTS_ISOLATED=1 COURSES_TTS_PILOT=synthetic COURSES_MV_TEST=1
export COURSES_TTS_CREDENTIALS="$COURSES_ROUTER_ENV"
if [[ "${COURSES_QUALITY_APPROVED:-0}" == 1 || "$matrix_active" == 1 ]]; then
  export COURSES_TTS_XAI_KEYCHAIN=1
elif [[ "${COURSES_VOICE_MEMORY_MODE:-0}" == 1 ]]; then
  [[ "${COURSES_DIALOGUE_MODE:-0}" == 1 && ( "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory1-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory2-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory3-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory4-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory5-$arm" ) ]] || exit 2
  export COURSES_TTS_XAI_KEYCHAIN=1
elif [[ "${COURSES_DIALOGUE_MODE:-0}" == 1 ]]; then
  export COURSES_TTS_XAI_KEYCHAIN=0
else
  export COURSES_TTS_XAI_KEYCHAIN="$((1 - ${COURSES_LATENCY_DRY:-0}))"
fi
export COURSES_LIVE_DIALOGUE=1 COURSES_TIMINGS=1 COURSE_VOICE_TIMINGS=1
export COURSES_TURN_DISPATCH_REUSE="$reuse"
if [[ "${COURSES_QUALITY_APPROVED:-0}" == 1 ]]; then
  export COURSES_ENGINE="$COURSES_QUALITY_ENGINE" COURSES_ROUTES="$COURSES_QUALITY_ENGINE"
  if [[ "$COURSES_ENGINE" == deeptutor && "$arm" == D ]]; then
    export COURSES_WARM_TUTOR=1 COURSES_TUTOR_FAST=1 COURSES_EARLY_PROOF=1
  fi
elif [[ "$matrix_active" == 1 ]]; then
  export COURSES_ENGINE="$matrix_engine" COURSES_ROUTES="$matrix_engine"
  if [[ "$COURSES_ENGINE" == deeptutor && "$arm" == D ]]; then
    export COURSES_WARM_TUTOR=1 COURSES_TUTOR_FAST=1 COURSES_EARLY_PROOF=1
  fi
elif [[ "${COURSES_VOICE_MEMORY_MODE:-0}" == 1 ]]; then
  [[ "${COURSES_DIALOGUE_MODE:-0}" == 1 && ( "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory1-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory2-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory3-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory4-$arm" || "${COURSES_DIALOGUE_CAMPAIGN:-}" == "voice-memory5-$arm" ) ]] || exit 2
  export COURSES_ENGINE=deeptutor COURSES_ROUTES=deeptutor
  export COURSES_WARM_TUTOR=1 COURSES_TUTOR_FAST=1 COURSES_EARLY_PROOF=1
else
  export COURSES_ENGINE=reference COURSES_ROUTES=reference
fi
export COURSES_CONTEXT_TIMEOUT=15 COURSES_DB_TIMEOUT=15
export COURSE_PILOT_TRACE_SALT="$(cat "$COURSES_TTS_DIRECTORY/trace-salt")"
if [[ "$arm" == A ]]; then
  if [[ "${COURSES_LATENCY_DIAG:-0}" == 1 ]]; then cd "$base/baseline-parity"; else cd "$base/baseline-observed"; fi
  prefix=197
  if [[ "${COURSES_TTS_COMPARE:-0}" == 1 ]]; then home="${COURSES_TTS_DIRECTORY#"$base/"}"/native-A
  elif [[ "${COURSES_LATENCY_DIAG:-0}" == 1 ]]; then echo 'A cannot be repeated' >&2; exit 2
  elif [[ "${COURSES_LATENCY_DRY:-0}" == 1 ]]; then home=native-A; else home=native-canonical-A; fi
  export COURSES_HOME="$base/$home" COURSES_LIVE_PREPARE=0
  export COURSES_COMPANION_CONFIG="$COURSES_TTS_DIRECTORY/memory/client-A.json"
  export COURSES_LATENCY_WEB="$PWD/apps/courses-web/dist" LIVE_VERSION=base
else
  cd "$root"
  prefix=199
  if [[ "${COURSES_TTS_COMPARE:-0}" == 1 ]]; then home="${COURSES_TTS_DIRECTORY#"$base/"}"/native-D
  elif [[ "${COURSES_LATENCY_DIAG:-0}" == 1 ]]; then home=block3/native-D
  elif [[ "${COURSES_LATENCY_DRY:-0}" == 1 ]]; then home=native; else home=native-canonical-D; fi
  export COURSES_HOME="$base/$home" COURSES_LIVE_PREPARE="$prepare"
  if [[ "$arm" == C ]]; then client=client-C.json; else client=client.json; fi
  export COURSES_COMPANION_CONFIG="$COURSES_TTS_DIRECTORY/memory/$client"
  if [[ "$prepare" == 1 ]]; then web=web-on; else web=web-off; fi
  export COURSES_LATENCY_WEB="$COURSES_TTS_DIRECTORY/$web" LIVE_VERSION=candidate
fi
source "$COURSES_HOME/local.env"
export COURSES_ORIGIN="http://127.0.0.1:${prefix}50" COURSES_LATENCY_PORT="${prefix}50"
export COURSES_VOICE_PORT="${prefix}62" VOICE_INPUT_PORT="${prefix}64"
export COURSES_VOICE_URL="ws://127.0.0.1:${prefix}62/course.v1"
if [[ "${COURSES_DIALOGUE_MODE:-0}" == 1 || "$matrix_active" == 1 ]]; then
  : "${COURSES_VOICE_SECRET:?Operator must supply a private voice secret}"
  export COURSES_VOICE_SECRET
else
  export COURSES_VOICE_SECRET="$(openssl rand -hex 32)"
fi
export VOICE_INPUT_TOKEN="$(openssl rand -hex 32)"
export WHISPER_MLX_MODEL="$PWD/.venv/cv-base" PATH="$PWD/.venv/bin:$PATH" PYTHONPATH="$PWD"
for port in "${prefix}50" "${prefix}62" "${prefix}64"; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN -t >/dev/null; then echo 'Port busy' >&2; exit 1; fi
done
if [[ "${COURSES_LATENCY_DRY:-0}" == 1 ]]; then
  if [[ "$arm" == A ]]; then pg=native-A; else pg=native; fi
else
  pg="$home"
fi
data="$base/$pg/data"
[[ -f "$base/$pg/.provisioned" ]]
pid="$(head -1 "$data/postmaster.pid")"
[[ "$(sed -n '2p' "$data/postmaster.pid")" == "$data" ]]
if [[ "${COURSES_LATENCY_DRY:-0}" != 1 ]]; then
  "$root/.venv/bin/python" -c 'import json,sys; m=json.load(open(sys.argv[1])); assert (m["data"],m["port"],m["pid"]) == (sys.argv[2],int(sys.argv[3]),int(sys.argv[4]))'     "$base/$pg/.provisioned" "$data" "${prefix}49" "$pid"
fi
lsof -nP -a -p "$pid" -iTCP:"${prefix}49" -sTCP:LISTEN -t >/dev/null
test -s "$COURSES_LATENCY_WEB/index.html"
python -m services.courses.pilot --publish >/dev/null
children=()
cleanup() {
  for pid in "${children[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM
(
  # The locked dependencies are preinstalled. Do not run uv sync in a sealed stack.
  cd "$PWD/services/voice-input"
  export STT_PROVIDER=whisper-mlx WHISPER_SHORT_LOOKAHEAD=1 HF_HUB_OFFLINE=1
  exec "$root/services/voice-input/.venv/bin/python" -c '
import os,sys
allowed="HOME PATH TMPDIR LANG VOICE_INPUT_TOKEN STT_PROVIDER VOICE_INPUT_PORT WHISPER_MLX_MODEL HF_HOME WHISPER_SHORT_LOOKAHEAD HF_HUB_OFFLINE"
os.execve(sys.executable,[sys.executable,"-m","voice_input"],{key:os.environ[key] for key in allowed.split() if key in os.environ})
' 
) &
children+=("$!")
for i in {1..180}; do
  kill -0 "${children[0]}"
  if lsof -nP -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null; then break; fi
  sleep 1
done
lsof -nP -iTCP:"$VOICE_INPUT_PORT" -sTCP:LISTEN -t >/dev/null
(
  unset COURSES_SERVER_A COURSES_SERVER_B COURSES_DSN COURSES_ROUTER_ENV OPENROUTER_API_KEY COURSES_COMPANION_CONFIG
  exec node --import tsx scripts/course-voice/server.ts
) &
children+=("$!")
unset VOICE_INPUT_TOKEN
for module in worker transfer interaction.dispatch; do
  python -m "services.courses.$module" &
  children+=("$!")
done
python "$root/scripts/course-pilot/latency_serve.py" &
children+=("$!")
while true; do
  for pid in "${children[@]}"; do kill -0 "$pid"; done
  sleep 2
done
