#!/bin/sh
set -eu

read_provider_key() {
  key=
  if [ -f .env ]; then
    key=$(env -u "$1" node --env-file=.env -p 'process.env[process.argv[1]] ?? ""' "$1") || return
  fi
  if [ -z "$key" ] && [ "$(uname -s)" = Darwin ]; then
    key=$(security find-generic-password -s "$2" -a voice-api -w 2>/dev/null || true)
  fi
  printf '%s' "$key"
}

local_stt=vosk
if [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ]; then local_stt=whisper-mlx; fi
export LLM_PROVIDER="${LLM_PROVIDER:-openrouter}" STT_PROVIDER="${STT_PROVIDER:-$local_stt}" VOICE_ENGINE="${VOICE_ENGINE:-pipecat}"
if [ "$LLM_PROVIDER" = openrouter ]; then
  export OPENROUTER_LLM_MODEL="${OPENROUTER_LLM_MODEL:-z-ai/glm-5.3-flash}"
  if [ "$OPENROUTER_LLM_MODEL" = z-ai/glm-5.3-flash ]; then
    export OPENROUTER_LLM_PROVIDER="${OPENROUTER_LLM_PROVIDER-wafer}"
    export OPENROUTER_LLM_REASONING="${OPENROUTER_LLM_REASONING:-low}"
  fi
fi
# Compatibility for launch commands that selected the previous web demo explicitly.
if [ "${VITE_DEMO_PERSONA:-}" = escort ] && [ -z "${VOICE_PROJECT_CONFIG:-}" ]; then
  export VOICE_PROJECT_CONFIG=projects/voice-demo/project.json
fi
export TTS_PROVIDER="${TTS_PROVIDER:-openrouter}"
if [ "$STT_PROVIDER" = grok ] || [ "$TTS_PROVIDER" = grok ]; then
  if [ -z "${XAI_API_KEY:-}" ]; then
    XAI_API_KEY=$(read_provider_key XAI_API_KEY local.golos.xai)
    export XAI_API_KEY
  fi
  : "${XAI_API_KEY:?Задайте XAI_API_KEY для Grok STT или TTS}"
fi
if [ "$TTS_PROVIDER" = grok ]; then
  export WAITING_PHRASES_MODE="${WAITING_PHRASES_MODE:-off}"
  export CONVFILL_MODE="${CONVFILL_MODE:-off}"
fi
if [ "$LLM_PROVIDER" = chutes ]; then
  if [ -z "${CHUTES_API_KEY:-}" ]; then
    CHUTES_API_KEY=$(read_provider_key CHUTES_API_KEY local.golos.chutes)
    export CHUTES_API_KEY
  fi
  : "${CHUTES_API_KEY:?Задайте ключ Chutes для запуска голосового сервиса}"
fi
if [ "$TTS_PROVIDER" = openrouter ]; then
  export OPENROUTER_TTS_MODEL="${OPENROUTER_TTS_MODEL:-google/gemini-3.8-flash-lite-tts}"
  if [ "$OPENROUTER_TTS_MODEL" = google/gemini-3.8-flash-lite-tts ]; then
    export OPENROUTER_TTS_VOICE="${OPENROUTER_TTS_VOICE:-Sulafat}"
    export WAITING_PHRASES_MODE="${WAITING_PHRASES_MODE:-off}"
    export JEV_MODE="${JEV_MODE:-off}"
    export CONVFILL_MODE="${CONVFILL_MODE:-off}"
  else
    export JEV_MODE="${JEV_MODE:-active}"
  fi
  if [ "$OPENROUTER_TTS_MODEL" = qwen/qwen3-tts-1.7b ]; then
    export CONVFILL_MODE="${CONVFILL_MODE:-live}"
    export OPENROUTER_TTS_VOICE="${OPENROUTER_TTS_VOICE:-serena}"
  fi
fi
if [ "$TTS_PROVIDER" = openrouter ] || [ "$LLM_PROVIDER" = openrouter ] || [ "${JEV_MODE:-off}" != off ]; then
  if [ -z "${OPENROUTER_API_KEY:-}" ]; then
    OPENROUTER_API_KEY=$(read_provider_key OPENROUTER_API_KEY local.golos.openrouter)
    export OPENROUTER_API_KEY
  fi
  : "${OPENROUTER_API_KEY:?Задайте ключ OpenRouter для выбранного TTS, LLM или Jev}"
fi
if [ "$TTS_PROVIDER" = fish ]; then
  if [ -z "${FISH_API_KEY:-}" ]; then
    FISH_API_KEY=$(read_provider_key FISH_API_KEY local.golos.fish)
    export FISH_API_KEY
  fi
  : "${FISH_API_KEY:?Задайте ключ Fish Audio для синтеза речи}"
fi
if [ "$TTS_PROVIDER" = mistral ] || [ -n "${VOICE_PROJECT_CONFIG:-}" ]; then
  if [ -z "${MISTRAL_API_KEY:-}" ]; then
    MISTRAL_API_KEY=$(read_provider_key MISTRAL_API_KEY local.golos.mistral)
    export MISTRAL_API_KEY
  fi
  if [ "$TTS_PROVIDER" = mistral ]; then
    : "${MISTRAL_API_KEY:?Задайте ключ Mistral для синтеза речи}"
  fi
fi
exec npm start
