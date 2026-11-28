#!/usr/bin/env bash
# Run the Python test suite in Docker (CPU): every module (ruff + pytest) and the full contract check.
# Usage: scripts/docker_test.sh [service ...]     (default: all services in compose.test.yml)
#        DOCKER_TEST_NO_BUILD=1 scripts/docker_test.sh   — use an already built/loaded image (CI builds it with buildx + cache)
# Not for everyday desktop use — microphone and GPU run natively.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
COMPOSE=(docker compose -f compose.test.yml)
mapfile -t services < <(if (($#)); then printf '%s\n' "$@"; else "${COMPOSE[@]}" config --services; fi)
export DOCKER_BUILDKIT=1
[[ "${DOCKER_TEST_NO_BUILD:-}" == 1 ]] || "${COMPOSE[@]}" build contracts   # one image shared by all services
failed=()
for s in "${services[@]}"; do
  echo "==> $s"
  "${COMPOSE[@]}" run --rm --no-deps "$s" || failed+=("$s")
done
if ((${#failed[@]})); then echo "FAILED: ${failed[*]}"; exit 1; fi
echo "docker tests: OK (${services[*]})"
