#!/usr/bin/env bash
# Create per-module venvs (uv preferred, falls back to python -m venv + pip).
# Usage: scripts/setup_dev.sh [--voice-full]   (--voice-full installs wake/VAD/STT/TTS/audio extras)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VOICE_EXTRAS="dev"
[[ "${1:-}" == "--voice-full" ]] && VOICE_EXTRAS="all,dev"

make_venv() {  # dir python_version extras
  local dir="$1" py="$2" extras="$3"
  echo "==> $dir (python $py, extras: $extras)"
  if command -v uv >/dev/null; then
    uv venv -q "$dir/.venv" -p "$py" --allow-existing
    uv pip install -q -p "$dir/.venv" -e "$dir[$extras]"
  else
    "python$py" -m venv "$dir/.venv"
    "$dir/.venv/bin/pip" install -q -e "$dir[$extras]"
  fi
}

make_venv "$ROOT/modules/brain" 3.11 dev
make_venv "$ROOT/modules/personality" 3.11 dev
make_venv "$ROOT/modules/memory" 3.11 dev
make_venv "$ROOT/modules/music" 3.11 dev
# Project canon: Python 3.11 for every module (openWakeWord/tflite-runtime has no Linux wheels for >= 3.12).
make_venv "$ROOT/modules/voice" 3.11 "$VOICE_EXTRAS"
echo "Done. Run tests: scripts/test_all.sh"
