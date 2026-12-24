#!/bin/bash
# One local speech sidecar for synthetic Courses sessions. No app or LLM credentials.
set -eu
cd "$(dirname "$0")/../../services/voice-input"
: "${VOICE_INPUT_TOKEN:?set VOICE_INPUT_TOKEN}"
uv sync --locked --no-dev --quiet
export STT_PROVIDER=whisper-mlx
export VOICE_INPUT_PORT="${VOICE_INPUT_PORT:-18564}"
export WHISPER_MLX_MODEL="${WHISPER_MLX_MODEL:-mlx-community/whisper-large-v3-turbo}"
# Only the isolated live pilot shortens the acoustic lookahead before final ASR.
unset WHISPER_SHORT_LOOKAHEAD
if [[ "${COURSES_LIVE_DIALOGUE:-0}" == 1 ]]; then export WHISPER_SHORT_LOOKAHEAD=1; fi
# Avoid passing tokens through argv. Start Python sidecar with an allow-list.
exec .venv/bin/python -c '
import os,sys
allowed="HOME PATH TMPDIR LANG VOICE_INPUT_TOKEN STT_PROVIDER VOICE_INPUT_PORT WHISPER_MLX_MODEL HF_HOME WHISPER_SHORT_LOOKAHEAD"
os.execve(sys.executable,[sys.executable,"-m","voice_input"],{key:os.environ[key] for key in allowed.split() if key in os.environ})
'
