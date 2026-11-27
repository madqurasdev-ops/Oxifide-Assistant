# syntax=docker/dockerfile:1.7
# Oxifide-Assistant — test image for the Python MCP modules (CPU only).
# NOT for everyday desktop use: microphone and GPU run natively (scripts/setup.ps1 / setup_dev.sh).
#
# One image with a venv per module at modules/<m>/.venv (same layout as setup_dev.sh), so pytest, ruff and the
# full runtime scripts/check_contracts.py (starts every server) work unchanged. Modules are discovered from
# modules/*/pyproject.toml — a new module (e.g. music) needs no Dockerfile change.
#
# Layer cache: dependency layers depend only on the pyproject.toml files, not on sources.
#   docker build -f docker/test.Dockerfile -t oxifide-test .
#   docker compose -f compose.test.yml run --rm contracts

ARG PYTHON_VERSION=3.11
ARG UV_VERSION=0.8.22

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

FROM python:${PYTHON_VERSION}-slim AS base
# CPU voice stack: PortAudio (sounddevice) and libsndfile; no audio device is used by the tests.
# Versions come from the pinned Debian release of the base image.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends libportaudio2 libsndfile1 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /usr/local/bin/
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VA_DATA_DIR=/tmp/va-data
WORKDIR /app

# --- only the module manifests (keeps the dependency layers cached while sources change) ---
FROM base AS manifests
COPY modules /tmp/modules
WORKDIR /tmp/modules
RUN mkdir -p /manifests \
 && for p in */pyproject.toml; do mkdir -p "/manifests/$(dirname "$p")" && cp "$p" "/manifests/$p"; done

# --- per-module venvs + repo tools venv ---
FROM base AS deps
# Voice extras in CPU mode: audio (sounddevice/numpy) + vad; heavy STT/TTS/wake models stay out of the test image.
ARG VOICE_EXTRAS=audio,vad,dev
COPY --from=manifests /manifests /app/modules
RUN --mount=type=cache,target=/root/.cache/uv <<'SH'
set -eu
for proj in /app/modules/*/pyproject.toml; do
  dir="$(dirname "$proj")"; m="$(basename "$dir")"
  extras=dev; [ "$m" = voice ] && extras="$VOICE_EXTRAS"
  # stub package so the editable install resolves; real sources are copied later to the same path
  mkdir -p "$dir/src/va_$m" && touch "$dir/src/va_$m/__init__.py"
  echo "==> $m [$extras]"
  uv venv -q "$dir/.venv"
  uv pip install -q -p "$dir/.venv/bin/python" -e "${dir}[${extras}]"
done
# repo-level tools (scripts/ lint and checker self-tests)
uv venv -q /opt/tools
uv pip install -q -p /opt/tools/bin/python pytest ruff
SH

# --- final test image ---
FROM deps AS test
ENV PATH=/opt/tools/bin:$PATH
# .dockerignore keeps .venv/.git/bin/obj out, so the venvs built above stay intact.
COPY . /app
RUN for d in /app/modules/*/; do test -x "$d.venv/bin/python" || { echo "no venv for $d (pyproject.toml missing?)"; exit 1; }; done
CMD ["python", "scripts/check_contracts.py"]
