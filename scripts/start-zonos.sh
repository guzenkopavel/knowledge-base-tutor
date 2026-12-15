#!/bin/sh
set -eu
runtime=${ZONOS_RUNTIME_DIR:-"$HOME/.local/share/golos/zonos3"}
weights=${ZONOS_MODEL_DIR:-"$HOME/.cache/golos-zonos"}
cd "$runtime"
exec .venv/bin/python -m zonos3_mlx "$weights/backbone-ptq.gguf" \
  --tts-default-voices-dir assets/default_voices --host 127.0.0.1 --port 1919
