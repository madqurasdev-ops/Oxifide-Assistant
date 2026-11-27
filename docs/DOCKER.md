# Docker для тестов

Docker в Oxifide-Assistant — **только для тестов и CI**. Ассистент на десктопе запускается нативно
(`scripts/setup.ps1` на Windows, `scripts/setup_dev.sh` на Linux): микрофон, вывод звука и GPU (PyTorch cu128) в
контейнере не пробрасываются.

## Что внутри
- `docker/test.Dockerfile` — один образ `python:3.11-slim` (CPU) со своим venv на каждый модуль в `modules/<m>/.venv`
  (та же раскладка, что у `setup_dev.sh`), поэтому `pytest`, `ruff` и `scripts/check_contracts.py` работают без правок.
  Системные пакеты voice в CPU-режиме: `libportaudio2` (sounddevice), `libsndfile1`. Voice ставится с extras
  `audio,vad,dev` (build-arg `VOICE_EXTRAS`); тяжёлые STT/TTS/wake-модели в образ не входят и не скачиваются.
  Модули находятся по `modules/*/pyproject.toml`: новый модуль (например, `music`) не требует правки Dockerfile,
  только сервиса в `compose.test.yml`.
- Кеш: слои зависимостей зависят только от `pyproject.toml` модулей (отдельная стадия `manifests`), плюс BuildKit
  cache mount для uv. Правка исходников пересобирает только последний `COPY` (секунды).
- `compose.test.yml` — по сервису на модуль (`brain`, `personality`, `memory`, `voice`: `ruff check` + `pytest`, включая
  `tests/test_contract.py`) и `contracts` (ruff по репо, самотесты `scripts/tests`, полный `check_contracts.py`:
  статика + запуск каждого MCP-сервера и сверка `tools/list`/`health` с `shared/contracts`). Сеть отключена
  (`network_mode: none`), ключей API нет.
- `.dockerignore` не пускает в контекст `.git`, `.venv`, `bin/obj`, `.env`, модели и аудио.

## Запуск
```bash
scripts/docker_test.sh                 # собрать образ и прогнать все сервисы; код возврата ≠ 0 при любой ошибке
scripts/docker_test.sh memory voice    # только выбранные сервисы
docker compose -f compose.test.yml run --rm contracts
docker build -f docker/test.Dockerfile --build-arg VOICE_EXTRAS=dev -t oxifide-assistant/test:local .   # voice без аудио-пакетов
```
Нужен Docker с BuildKit (Docker Desktop / Engine ≥ 23). На Windows — Docker Desktop (WSL2), скрипт запускать из Git Bash
или WSL; либо напрямую `docker compose -f compose.test.yml run --rm <сервис>`.

## В CI
Джоба `docker-tests` в `.github/workflows/ci.yml` собирает тот же образ через buildx с кешем GitHub Actions
(`type=gha`) и запускает `DOCKER_TEST_NO_BUILD=1 scripts/docker_test.sh`. Хост (.NET) в Docker не собирается —
его собирает и тестирует джоба `host`.
