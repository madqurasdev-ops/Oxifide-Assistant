#!/usr/bin/env bash
# Python unit tests, MCP contract check, host build + integration tests.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for m in brain personality memory music voice; do
  echo "==> pytest modules/$m"
  (cd "$ROOT/modules/$m" && .venv/bin/pytest -q)
done
echo "==> MCP contract check"
python3 "$ROOT/scripts/check_contracts.py"
DOTNET="$(command -v dotnet || echo "$HOME/.dotnet/dotnet")"
echo "==> dotnet test host"
"$DOTNET" test "$ROOT/host/VoiceAssistant.sln"
