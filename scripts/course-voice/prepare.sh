#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
uv sync --locked --directory services/voice-input --no-dev
services/voice-input/.venv/bin/python -m nltk.downloader punkt_tab
uv pip install --python .venv/bin/python sherpa-onnx==1.12.31 numpy==2.5.5
mkdir -p .venv/cv-base .venv/cv-speaker
fetch_model() {
  local url="$1" path="$2" checksum="$3"
  if [ ! -e "$path" ]; then
    curl -fsSL --retry 2 -o "$path.part" "$url"
    echo "$checksum  $path.part" | shasum -a 256 -c -
    mv "$path.part" "$path"
  fi
  echo "$checksum  $path" | shasum -a 256 -c -
}
base=https://huggingface.co/mlx-community/whisper-base-mlx/resolve/main
fetch_model "$base/config.json" .venv/cv-base/config.json 737220a6d958b3ad48e78f840fa991556266983c84ea2ca40e413389c62e4c2f
fetch_model "$base/weights.npz" .venv/cv-base/weights.npz 2f57d5f3ef473054c638961f90716f4ee415e8108de81313eccb2c5fd62eff0b
fetch_model https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx .venv/cv-speaker/voice.onnx 98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5

if [[ $(uname) == Darwin ]]; then xcrun swiftc -O scripts/course-voice/synth.swift -o .venv/bin/course-synth; fi
