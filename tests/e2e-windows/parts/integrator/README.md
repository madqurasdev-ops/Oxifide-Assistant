# Integrator e2e kit (E01 установка, E07 модули)

Набор для ручного/полуавтоматического прогона на **Windows 10/11 (RTX 5060)** у MadQura. Лежит вне репозитория:
`/workspace/e2e-kit/integrator/`. Скрипты — **Windows PowerShell 5.1** (проверены также в pwsh 7), UTF-8 с BOM.

```
integrator/
  README.md                  этот файл: запуск, параметры, контракт результата
  STATUS.md                  статус работы и список «нужно от склейки»
  common/
    E2e.ps1                  общие функции (dot-source): лог, шаги, JSON, маскирование ключей, процессы, RAM, cleanup, MCP-сеанс
    mcp_health.py            stdio-MCP сеанс с модулем: initialize → tools/list → шаги (call/sleep/rss) → JSON (stdlib, Python 3.11)
    smtc_sessions.py         список/ожидание/запись PlaybackStatus SMTC-сессий (app id Dotify); запускать python'ом venv music
    torch_check.py           torch/CUDA/устройство/capability (venv voice)
    Check-Syntax.ps1         Parser::ParseFile + поиск конструкций, которых нет в 5.1 (см. «Проверка кита»)
  E01-install/  E01-install.ps1  SCENARIO.md
  E07-modules/  E07-modules.ps1  SCENARIO.md
```

## Запуск

```powershell
# из папки кита, на машине с установленным репозиторием (RepoRoot = там, где host\modules.json и modules\)
powershell -NoProfile -ExecutionPolicy Bypass -File .\E07-modules\E07-modules.ps1 -RepoRoot C:\Oxifide-Assistant
powershell -NoProfile -ExecutionPolicy Bypass -File .\E01-install\E01-install.ps1   -RepoRoot C:\Oxifide-Assistant -SkipXtts
```

Порядок: **E01 → E07** (E07 нужны venv модулей, модели и собранный хост). Без `-RepoRoot` корень ищется от текущей папки вверх,
затем из `VA_REPO_ROOT`. Хост ассистента на время E07/E01 закройте (скрипты запускают и останавливают свой).


### Общие параметры (оба сценария)

| параметр | смысл |
|---|---|
| `-RepoRoot` | корень репозитория |
| `-OutDir` | куда писать результат; по умолчанию `<кит>\results\<yyyyMMdd-HHmmss>` |
| `-NonInteractive` | ни одного вопроса: ручные шаги остаются `MANUAL` (не провал) |

Параметры сценариев — в комментариях `param(...)` и в `SCENARIO.md` (`-SkipCleanInstall`, `-CleanInstall`, `-SkipXtts`, `-BuildInstaller`,
`-HostAliveSeconds`, `-SkipMusic`, `-SkipIdleWait`, `-KillModule`, `-VoiceComponents`, `-DotyfiAppIds`, `-MusicBackend`, …).

## Контракт результата (для `tests/e2e-windows/run_all.ps1`)

Каждый сценарий — самостоятельный `.ps1`, который сам пишет результат и возвращает код возврата. Шаги независимы: падение шага не останавливает
остальные; процессы хоста и вспомогательные процессы гасятся в `finally`.

**Статусы шага:** `PASS` · `FAIL` · `SKIP` (не применимо / отключено флагом / нет предпосылки, причина в `detail`) · `MANUAL` (нужен человек; при
`-NonInteractive` остаётся `MANUAL`). Ручной вопрос: `y` → `PASS`, `n` → `FAIL`, `s` → `SKIP`.

**Код возврата:** `0` — нет ни одного `FAIL` (`SKIP` и `MANUAL` не провал); `1` — есть `FAIL`; `2` — сценарий не стартовал (нет RepoRoot и т.п.).

**Файлы** (всё в `OutDir`):

| файл | содержимое |
|---|---|
| `<scenario>-result.json` | главный результат, схема ниже |
| `<scenario>.log` | лог прогона (время, шаги, команды), ключи замаскированы |
| `e07XX-*.json`, `*.stdout.txt`, `*.setup-log.txt`, `*-host-log-excerpt.txt` | артефакты шагов (ссылки в `steps[].artifacts`) |

`<scenario>` = `E01-install` | `E07-modules`.

```jsonc
{
  "scenario": "E07-modules",
  "startedAt": "2026-11-28T14:05:00+03:00",
  "finishedAt": "2026-11-28T14:21:40+03:00",
  "exitCode": 0,
  "summary": { "PASS": 5, "FAIL": 0, "SKIP": 1, "MANUAL": 2 },
  "environment": { "os": "...", "powershell": "5.1.x", "machine": "...", "repoRoot": "...", "nonInteractive": false,
                   "apiKeysSet": { "NVIDIA_API_KEY": true, "GEMINI_API_KEY": false, "OPENROUTER_API_KEY": false } },   // только «задан/не задан»
  "parameters": { ... },                       // параметры сценария, с которыми запускали
  "steps": [
    { "id": "E07.01", "title": "...", "kind": "AUTO",            // AUTO | MANUAL
      "status": "PASS",                                           // PASS | FAIL | SKIP | MANUAL
      "expected": "ожидаемый результат (числами, где можно)",
      "detail": "что измерено / почему FAIL",
      "durationSeconds": 12.3,
      "artifacts": ["e0701-voice.json"],                          // пути относительно OutDir
      "metrics": { "voice_rss_mb": 66.9 } }                       // необязательно: числа для сравнения прогонов
  ]
}
```

Соответствие формату Тестировщика (`/workspace/e2e-kit/CONTRIBUTING.md`, hashtable-сценарий `E0X.ps1`): наши `steps[]` отображаются 1:1
(`id`↔`Id`, `kind`↔`Type` auto/manual, `expected`↔`Expected`, `status`: `MANUAL`≈`Type=manual` без ответа; у нас нет `BLOCKED` — зависимые шаги
сами ставят `SKIP`/`FAIL` с причиной). Если раннеру нужен именно hashtable-файл, это тонкая обёртка над готовыми функциями — открытый вопрос к
Тестировщику (см. STATUS.md).

## Что сдавать обратно

`<OutDir>\*-result.json`, `*.log`, `*.json`/`*.txt` артефакты (лог установщика `e0102-setup.setup-log.txt`, выдержки лога хоста).
**Не сдавать:** `.env`, значения ключей, модели/голоса, `Setup.exe`, игровые файлы Metro. Ключи из `.env` маскируются (`***`) в логе, JSON и всех
текстовых артефактах автоматически (`Mask-E2eText` + повторный проход `Protect-E2eArtifacts`), в отчёт попадает только «задан/не задан».

## Откуда взято (источники правды, только чтение)

| что | где / хэш |
|---|---|
| установщик | `scripts/setup.ps1` из `int-installer-windows-v2` (`5e569aa`, прочитан 28.11 ~12:30 MSK; в ветке ещё делают): `-TorchVersion` по умолчанию `2.8.0` (+cu128), `-SkipXtts`, `-AgreeCpml` (XTTS качается только с ним или `COQUI_TOS_AGREED=1`, каталог `models\xtts_v2`), `-Force`; итоговая таблица `OK/FAIL/WARN/SKIP/DRY`. Резерв — `int-installer-windows` (`d28ae00`). Скрипт E01 смотрит параметры setup.ps1 по AST и передаёт только существующие |
| контракты | `8c351e0` (health = `{ok, version, rss_bytes?, detail?}`), `voice-tts 06e6541` (`models.status.tts`, `models.preload/unload`) |
| music | `8eea8cb`: `now_playing`/`pause`/`play`, backend `auto/dotyfi/smtc/keys/stub`, `VA_MUSIC_DOTYFI_APP_IDS` |
| хост, логи, супервизор, пауза музыки | `int-e2e-pipeline` `7254d61`: `HostLog` (`host-YYYYMMDD.log`), `ModuleManager` (строки `started pid=`, `stopping (idle > Ns)`, `crashed: exit code`, `state=Crashed`), `AssistantPipeline.DuckMusicAsync` |

## Проверка кита (без Windows)

```bash
pwsh -NoProfile -File common/Check-Syntax.ps1 -Path . -Recurse      # Parser::ParseFile + конструкции вне 5.1 + BOM
pwsh -NoProfile -Command "Invoke-ScriptAnalyzer -Path . -Recurse -Settings @{IncludeRules='PSUseCompatibleSyntax';Rules=@{PSUseCompatibleSyntax=@{Enable=\$true;TargetVersions=@('5.1')}}}"
python3 -m py_compile common/*.py
```

`Check-Syntax.ps1` можно запустить и в самом `powershell.exe` 5.1 на Windows перед прогоном — он ничего не меняет.
Что реально прогонялось на Linux, а что только разобрано — см. STATUS.md, раздел «Проверка».
