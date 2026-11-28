# Integrator E2E kit — STATUS

Обновлено: 2026-11-28 12:22 MSK (UTC+3). Каталог: `/workspace/e2e-kit/integrator/` (вне репозитория). Предыдущая сессия оборвалась 27.11 в 11:27 MSK.
Дедлайн «готово»: 16:30 MSK, общий — 18:00 MSK.

Статус: **E07 и E01 написаны полностью, на диске, проверены разбором и (для E07, насколько возможно) прогнаны на Linux. Не прогонялось на Windows/RTX 5060/Dotify — это остаётся
ручным прогоном у MadQura.**

## Что лежит

| файл | что |
|---|---|
| `README.md` | запуск, общие параметры, **контракт результата** (`<OutDir>\<scenario>-result.json`, статусы PASS/FAIL/SKIP/MANUAL, код возврата), что сдавать, источники правды (хэши) |
| `E07-modules/E07-modules.ps1`, `SCENARIO.md` | 8 шагов E07.01–E07.08 (health MCP · voice preload/unload+RAM · хост по требованию/по простою+RAM · убитый модуль · фраза/Idle · SMTC app id Dotify · music pause/play · пауза музыки на время ответа) |
| `E01-install/E01-install.ps1`, `SCENARIO.md` | 8 шагов E01.01–E01.08 (предусловия · первый setup.ps1 · повторный/идемпотентность · torch 2.8.0+cu128 на 5060 · tray.png · хост+RAM · иконка в трее · Setup.exe) |
| `common/E2e.ps1` | общие функции: лог, шаги (`Invoke-E2eStep`), `New-StepResult`, ручные вопросы, JSON, маскирование секретов, процессы/RAM/дерево хоста, cleanup, запуск процессов с таймаутом (5.1-совместимо), MCP-сеанс |
| `common/mcp_health.py` | stdio-MCP сеанс (initialize → tools/list → call/sleep/rss), stdlib, Python 3.11 |
| `common/smtc_sessions.py` | список/ожидание/запись PlaybackStatus SMTC-сессий (app id Dotify) |
| `common/torch_check.py` | torch/CUDA/устройство/capability |
| `common/Check-Syntax.ps1` | Parser::ParseFile + конструкции вне 5.1 + BOM (запускается и в pwsh, и в powershell.exe 5.1) |

Нумерация шагов E07 изменилась относительно чернового плана (план 27.11: E07.02 «запуск+выгрузка», E07.03 «убитый», E07.04 SMTC, E07.05 music, E07.06 пауза): теперь
voice-RAM через MCP — отдельный шаг E07.02, хостовый запуск/простой — E07.03, «убитый» разделён на авто-часть E07.04 и ручную E07.05, music — E07.06–E07.08.

## Проверено (28.11 на Linux, pwsh 7.7 + Python 3.11/3.13)

* `Parser::ParseFile` для всех 4 `.ps1`: 0 ошибок; все с UTF-8 BOM. `common/Check-Syntax.ps1`: замечаний нет (на заведомо плохом файле ловит `??`, `?:`, `&&`,
  `-Parallel`, `$IsWindows`, `Join-Path` с 3 аргументами, `[Environment]::ProcessId`, `-AsHashtable`, `utf8BOM`, `ArgumentList`, `` `e``, не-ASCII без BOM).
* PSScriptAnalyzer 1.25: `PSUseCompatibleSyntax` (5.1), `PSUseCompatibleCommands` и `PSUseCompatibleTypes` (профиль Windows PowerShell 5.1 / Server 2019), BOM-правило — без замечаний.
* `python3 -m py_compile common/*.py` — ok.
* **E07.01** прогнан по-настоящему: `mcp_health.py` против реальных модулей (brain/voice/personality/memory из `contracts-memory-ci` через `PYTHONPATH`, т.к. editable-пути
  venv там указывают на переехавший каталог) и music (`stub`, ветка `int-music-dotyfi`): initialize → tools/list → health ok, `serverInfo.name`, RSS (≈67 МБ каждый), сверка с контрактом работает
  (ловит отсутствующие tools).
* **E07.02** — логика проверена на фейковом voice-сервере (PASS при возврате памяти, FAIL при 0 %); на реальном voice без `faster_whisper` честно FAIL (`MissingDependency`).
* **E07.03/04/05** — весь поток (старт хоста, ожидание модулей, RAM, выгрузка по простою, убийство, разбор строк лога `crashed`/`state=Crashed`/`[pipeline]`) прогнан на Linux
  с фейковым «хостом» (shell-скрипт, пишущий строки в формате `HostLog`) и вводом через stdin: PASS.
* **E07.07** на `stub`-backend: PASS (стартует с `play`, `pause`→`paused`, `play`→`playing`).
* `Invoke-E2eProcess` (таймаут, кавычки аргументов, маскирование), `Invoke-E2eStep` (исключение → FAIL, шум в выводе, MANUAL при `-NonInteractive`), JSON-результат — самотест.
* E01: на Linux исполняется только E01.05 (остальные — SKIP «не Windows»); разбор итоговой таблицы setup.ps1 проверен на реальном выводе `setup.ps1 -DryRun` (v2).

## НЕ проверено (только разбор/чтение кода) — нужен Windows

nvidia-smi/драйвер/5060, запуск `powershell.exe -File setup.ps1` (Start-Process с перенаправлением, OEM-кодировка вывода), повтор и «отпечаток» идемпотентности, torch_check на cu128/sm_120,
запуск `VoiceAssistant.Host.exe` и RAM (CIM `Win32_Process`), `taskkill /T`, SMTC через PyWinRT (E07.06/08), реальный Dotify (E07.07), Inno Setup (E01.08), цикл
`Wait-E07ModuleProcs` на настоящем дереве процессов (venv-лаунчер Windows + дочерний python), точный текст `crashed: exit code` на Windows (код 1 / -1).

## Находки по ходу (важно для склейки/установщика)

1. **`tray.png` отсутствует** в `int-installer-windows-v2` (`5e569aa`): `host/src/VoiceAssistant.Host/Assets/tray.png` нет, а `App.axaml`/`MainWindow.axaml` ссылаются на `/Assets/tray.png`. В `int-installer-windows`
   (`d28ae00`) файл есть (278 байт). E01.05 на v2 как есть даст FAIL.
2. **Пауза музыки (E07.08) сработает только если процесс music уже запущен**: `AssistantPipeline.DuckMusicAsync` выходит, если `!IsRegistered(Music) || !IsRunning(Music)`. music стартует по требованию
   (tool-вызов), поэтому при «просто играет Dotify и ассистент отвечает» пауза не случится, пока Мозги не вызовут `music.*` или music не станет `autostart`. В `int-e2e-pipeline` `host/modules.json` music ещё нет.
3. Фраза при убитом модуле по коду — `UserFacingErrors.Brain(...)` («Мозги сейчас не отвечают: …» / «…не ответили вовремя»), нейтральная, без характера Артёма; Idle в лог хоста не пишется.
4. `setup.ps1` v2: XTTS качается только с `-AgreeCpml`/`COQUI_TOS_AGREED=1` (иначе строка `SKIP`), каталог `models\xtts_v2` (в v1 был `xtts-v2`) — скрипт учитывает оба имени.

## Нужно от склейки для полной автоматизации (просьбы)

* Строка лога смены состояния (`[pipeline] state=Idle|Listening|Thinking|Speaking|Error`) — сейчас видно только в UI.
* Триггер диалога без голоса и без мыши (CLI `--say "текст"` / named pipe / `--once`) — тогда E07.03/04/08 станут полностью AUTO.
* Env/конфиг для укороченного `idleTimeoutSeconds`/`idleCheckIntervalSeconds` (сейчас E07.03 ждёт реальные 120–315 с).
* Строки лога про ducking музыки (`music.pause`/`music.play` вызваны) вместо одних «skipped/failed»; `music` в `host/modules.json` хоста.
* Для Тестировщика: формат `CONTRIBUTING.md` (hashtable `E0X.ps1`, `Invoke-Proc`, `Ask-YesNo`, статус `BLOCKED`) отличается от нашего контракта (скрипты самодостаточны, JSON на выходе) — нужна либо
  тонкая обёртка, либо принять наш JSON как есть (соответствие полей — в `README.md`). Решать Тестировщику.

## Зависимости от ещё не влитых веток

`int/installer-windows-v2` (читали `5e569aa`, в работе), `int/e2e-pipeline` (`7254d61`; пауза музыки/логи уже есть в ветке), `int/music-dotyfi` (`8eea8cb`), `int/contracts-voice-tts` (`06e6541`),
контракты `8c351e0`. Если ветки поменяют текст лога хоста (`started pid=`, `stopping (idle > Ns)`, `crashed: exit code`, `state=Crashed`, `[pipeline]`) — подправить регулярки в E07.
