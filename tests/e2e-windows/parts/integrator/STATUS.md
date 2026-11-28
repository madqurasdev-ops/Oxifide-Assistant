# Integrator E2E kit — STATUS

Обновлено: 2026-11-27 09:27 Europe/Amsterdam (11:27 MSK).
Каталог: `/workspace/e2e-kit/integrator/` (вне репозитория).

Статус: **план зафиксирован, реализация в работе**. Финал целевой — до 15:30 Europe/Amsterdam.

## Что уже известно

- Каталога соглашений Тестировщика в `/workspace/e2e-kit/` ещё нет (есть только черновик Основного кодера `coder/common/mcp_stdio.py` и пустые E05/E06). Вводим свой контракт результата в `README.md` так, чтобы `tests/e2e-windows/run_all.ps1` мог вызывать сценарии единообразно.
- Источники правды (только чтение, без правок worktree):
  - установщик: `/workspace/wt/int-installer-windows` — `scripts/setup.ps1` (идемпотентный, `-Force` ломает идемпотентность, индекс cu128, `$MinNvidiaDriver = 570`, лог `%LOCALAPPDATA%\VoiceAssistant\logs\setup-*.log`). **Пинок torch==2.8.0 ещё не влит**: по умолчанию ставится «последняя с индекса», `-TorchVersion` есть. `scripts/fetch_voice_models.py` в этой ветке нет (есть у кодера в `core-voice-tts-xtts-on-int`).
  - контракты: `/workspace/wt/contracts-memory-ci` HEAD ожидаем `8c351e0` — `scripts/check_contracts.py` уже делает initialize → tools/list → tools/call health. В `host/modules.json` нет music.
  - музыка: `/workspace/wt/int-music-dotyfi` — backends `auto|dotyfi|smtc|keys|stub`, env `VA_MUSIC_BACKEND`, `VA_MUSIC_DOTYFI_APP_IDS`.
  - пайплайн: `/workspace/wt/int-e2e-pipeline` (чужой worktree, только читаем). Уже есть `HostLog` (`%LOCALAPPDATA%\VoiceAssistant\logs\host-YYYYMMDD.log`, формат `yyyy-MM-dd HH:mm:ss.fff [source] message`), супервизор `ModuleManager.ReapIdleAsync` (таймауты из `host/modules.json`, проверка каждые `idleCheckIntervalSeconds`), состояния `Idle/Listening/Thinking/Speaking/Error`, `UserFacingErrors`. `docs/RUNBOOK.md` пока нет.

## Контракт результата (черновик для run_all.ps1)

- Параметры общие: `-RepoRoot`, `-OutDir`, `-NonInteractive`, плюс флаги сценария (`-SkipCleanInstall`, `-BuildInstaller`, `-SkipMusic`, `-SkipIdleWait`, `-HostAliveSeconds`).
- Каждый шаг независим (падение одного не роняет остальные); чистка процессов в `finally`.
- Статусы шага: `PASS` / `FAIL` / `SKIP` / `MANUAL`.
- JSON: `$OutDir/<scenario>-result.json` — `scenario`, `startedAt`, `finishedAt`, `exitCode`, `steps[]` (`id`, `title`, `kind` AUTO|MANUAL, `status`, `detail`, `durationSeconds`, `artifacts[]`).
- Код возврата: `0`, если нет `FAIL`; `MANUAL` без ответа при `-NonInteractive` не считается провалом (остаётся MANUAL); `SKIP` не провал.
- Скрипты: Windows PowerShell 5.1, UTF-8 с BOM, без `??` / `?.` / ternary / `ForEach-Object -Parallel` / `&&`.

## План шагов

### E01 — установка и первый запуск (`E01-install/`)

| id | kind | суть |
|---|---|---|
| E01.01 | AUTO | Предусловия: Python 3.11, (опц.) .NET 8, `nvidia-smi --query-gpu=driver_version,name` ≥ 570, устройство 5060. |
| E01.02 | AUTO | Первый/чистый `setup.ps1` (долго). Пропуск: `-SkipCleanInstall` — тогда используем уже поставленное. `-Force` только если явно просили чистую установку (разрушительно). |
| E01.03 | AUTO | Повторный `setup.ps1` (без `-Force`): rc 0, быстрее, venv на месте, модели не перекачиваются (сравниваем stamps/mtime/лог). |
| E01.04 | AUTO | voice venv: `torch.__version__` начинается с `2.8.0` и содержит `+cu128`; `torch.cuda.is_available()`; имя устройства содержит `5060`; capability `(12, 0)`; маленький тензор на cuda. **Зависимость:** пинок 2.8.0 в установщике/setup ещё может отсутствовать — при другой cu128-версии шаг FAIL с явной пометкой. |
| E01.05 | AUTO | `host/Assets/tray.png` **или** путь, который реально открывает хост (`host/src/VoiceAssistant.Host/Assets/tray.png` / publish). Без файла хост падает `FileNotFoundException`. |
| E01.06 | AUTO | Старт хоста (`host/publish/VoiceAssistant.Host.exe` или `dotnet run`), процесс жив N секунд, RSS/WorkingSet хоста в простое < 200 МБ (без модулей). |
| E01.07 | MANUAL | «Иконка в трее видна?» (`Read-Host` y/n; при `-NonInteractive` — MANUAL без ответа). |
| E01.08 | AUTO/SKIP | По флагу `-BuildInstaller`: найти `ISCC.exe`, собрать `installer/oxifide.iss`, проверить `Setup.exe` / `Oxifide-Assistant-Setup-*.exe`. |

### E07 — взаимодействие модулей (`E07-modules/`)

| id | kind | суть |
|---|---|---|
| E07.01 | AUTO | Health всех MCP-серверов из `host/modules.json` (и music, если контракт/папка есть): хелпер `common/mcp_health.py` — initialize → tools/call health → JSON. На Linux в pwsh этот шаг можно прогнать. |
| E07.02 | AUTO / SKIP | Запуск по требованию и выгрузка по простою: дерево процессов хоста (`Win32_Process` / ParentProcessId, python по CommandLine), WorkingSet до/после idle. Таймауты из `modules.json`. Короткий idle — только если хост даёт env/конфиг (пока не подтверждено); иначе ждать реальный таймаут с запасом или `-SkipIdleWait`. |
| E07.03 | AUTO+MANUAL | Убитый модуль (`Stop-Process`): в логе хоста запись о деградации / `state=Crashed` и возврат в Idle, если такие строки есть; MANUAL «фраза прозвучала в характере Артёма». Если нет текстового триггера диалога и нет записи `state=Idle` в логе — не выдумываем: MANUAL/SKIP + пункт в списке «нужно от склейки». |
| E07.04 | AUTO+MANUAL | SMTC: список сессий `GlobalSystemMediaTransportControlsSessionManager` с `SourceAppUserModelId` (через модуль music / маленький `common/smtc_sessions.py`). Попросить включить трек в Dotify, записать найденный app id (ключ для `VA_MUSIC_DOTYFI_APP_IDS`). `-SkipMusic` — SKIP. |
| E07.05 | AUTO | `music` status / pause / play через MCP и смена PlaybackStatus. |
| E07.06 | AUTO/MANUAL/SKIP | Пауза музыки на время ответа ассистента — только по наблюдаемому (лог хоста / SMTC PlaybackStatus). Если склейка ещё не пишет сигнал и нет CLI-триггера диалога — MANUAL/SKIP с причиной. |

## Общие файлы

- `common/E2e.ps1` — лог, PASS/FAIL/SKIP/MANUAL, JSON, маскирование секретов из `.env`, поиск RepoRoot, замер RAM, дерево процессов, finally-cleanup.
- `common/mcp_health.py` — stdio MCP health (в ките, не в репо).
- `common/smtc_sessions.py`, `common/torch_check.py`.
- `README.md` — запуск, параметры, что сдать обратно (JSON + логи, без ключей и без голосовых моделей).

## Проверка на этой машине (Linux)

- Синтаксис: `pwsh` + по возможности PSScriptAnalyzer `PSUseCompatibleSyntax` для 5.1.
- Прогон, что можно: E07.01 health против реальных модулей в worktree (если есть `.venv`).
- Остальное (nvidia-smi, SMTC, трей, Inno, idle хоста на Windows) — честно «проверено только синтаксически».

## Зависимости от ещё не влитых веток

- `int/installer-windows` (+ просьба кодера: torch 2.8.0+cu128, `pip install -e modules/voice[xtts]`, `fetch_voice_models.py`, `COQUI_TOS_AGREED=1`).
- `int/contracts-memory-ci` `8c351e0` (и, позже, music в registry).
- `int/music-dotyfi`.
- `int/e2e-pipeline` (супервизор, логи, деградация, пауза музыки) — ветка ещё в работе.
- Иконка трея: Orchestrator обещал добавить `host/Assets/tray.png`; в установщике уже есть `host/src/VoiceAssistant.Host/Assets/tray.png`.

## Что нужно от склейки для автоматизации (черновик, уточним по коду)

- Стабильная строка лога смены состояния (`state=Idle` / `state=Listening` / …), не только `state=Crashed`.
- Текстовый триггер диалога (CLI / named pipe / `--once`) без голоса, чтобы убить модуль во время ответа и проверить паузу музыки.
- Env или тестовый конфиг для укороченного `idleTimeoutSeconds` / `idleCheckIntervalSeconds` (сейчас voice 120 с, personality/brain 300 с).
- Явный проброс `VA_MUSIC_*` и пауза/возобновление музыки, видимые в логе или через MCP status.
