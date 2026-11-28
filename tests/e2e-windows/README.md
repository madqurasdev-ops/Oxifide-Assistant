# e2e-набор для одного прогона на Windows-ПК

Один прогон на ПК MadQura (Windows, Ryzen 5 5600X, 32 ГБ, RTX 5060 Ti 8 ГБ) после установки проекта.
Собрано Тестировщиком; части: coder (E05, E06, E08), integrator (E01, E07), tester (E04, раннер и обёртки), designer (E02, E03).

## Запуск (одна команда)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tests\e2e-windows\run_all.ps1
```

или двойной клик по `tests\e2e-windows\run.cmd`. Работает в Windows PowerShell 5.1 (из коробки) и в pwsh 7.
Скрипт задаёт вопросы «y / n / s» — на ручных шагах. Всего ~25 минут активного времени + ожидания
(установка моделей — отдельно, один раз; выгрузка модулей по простою ~6 минут, можно пропустить `-SkipIdleWait`).

Результат: `tests\e2e-windows\runs\run-ГГГГММДД-ЧЧММСС\report.md` (читать), `results.json`, `logs\`.
Отдайте Оркестратору папку прогона (ключи Brain в логи и отчёт не попадают: значения маскируются; игровых файлов Metro там нет).

## Параметры

| параметр | что делает |
|---|---|
| `-DryRun` | только безопасное без железа (Linux/CI тоже); остальное SKIP |
| `-Only E04,E08` / `-Skip E07-05` | выбрать/исключить сценарии или шаги |
| `-NonInteractive` | без вопросов: ручные шаги получают MANUAL |
| `-RepoRoot` | корень репозитория (по умолчанию — два уровня выше этой папки) |
| `-OutDir` | куда писать прогон |
| `-ModelsDir`, `-WakeModel` | папка моделей; модель Vosk для wake (по умолчанию `%LOCALAPPDATA%\VoiceAssistant\models\vosk-model-small-ru-0.22`) |
| `-MetroVoices <папка>` | ваши настоящие `.vba` для E06 (или `$env:VA_METRO_VOICES`); файлы никуда не копируются |
| `-SkipCleanInstall` | E01: не запускать setup.ps1, взять уже установленное |
| `-CleanInstall` | E01: передать setup.ps1 `-Force` (пересоздаёт venv, пересобирает хост). **По умолчанию выключено**, разрушительно, только явно |
| `-AgreeCpml` | E01: передать setup.ps1 `-AgreeCpml` (согласие с лицензией Coqui CPML на XTTS-v2). **По умолчанию выключено**, только явно. Без флага и без `COQUI_TOS_AGREED=1` установщик XTTS не качает |
| `-SkipXtts` | E01: не качать XTTS-v2 (~1.9 ГБ); голос проверяет E05 |
| `-BuildInstaller` | E01: собрать инсталлятор Inno Setup |
| `-SkipIdleWait` | E07: не ждать выгрузки модулей (до 6 минут) |
| `-SkipMusic` | E07: без музыки |
| `-HostAliveSeconds 30` | E01: сколько секунд хост живёт до замера RAM |
| `-FalseWakeMinutes 5` | E04: сколько минут слушать ложные срабатывания |
| `-List` | показать сценарии |

Код возврата 1, если есть FAIL. Статусы: PASS, FAIL, SKIP (не применимо / нет предпосылки), BLOCKED (упала зависимость
или критический шаг), MANUAL (нужен человек, ответа не было).

`run_all` передаёт корень репозитория в HostCheck явно (`VA_REPO_ROOT`, `--repo`, `-p:RepoRoot`), чтобы сборка не привязалась к worktree набора.
Итог PARTIAL у кодера (E08 без ключей, E06 с годными референсами и предупреждениями по битым образцам) набор считает успехом, не FAIL.
`-CleanInstall` и `-AgreeCpml` по умолчанию выключены: `setup.ps1` не получит `-Force` и `-AgreeCpml`, пока вы сами не укажете флаг.


## Устройство

```
tests/e2e-windows/
  run_all.ps1            раннер, отчёт
  run.cmd                обёртка для двойного клика
  SCENARIOS.md           что делает каждый сценарий и что нужно от MadQura
  lib/Common.ps1         общие функции (Ask-YesNo, Invoke-Proc, Invoke-Mcp, Invoke-McpSeq, Measure-ProcessRam, Get-Vram, Play-Wav, Start-Host…)
  scenarios/E0X.ps1      по сценарию на файл (hashtable с Steps), формат в /workspace/e2e-kit/CONTRIBUTING.md
  py/                    python-помощники: mcp_call.py, mcp_health.py, e04_wake.py, torch_check.py, refs_info.py
  parts/                 части без переписывания логики: coder (E05/E06/E08 + hostcheck), integrator (E01/E07 + common), designer (чек-листы)
  fixtures/ui-refs/      скриншоты хоста и эталоны ошибок Дизайнера
  fixtures/wav/          30 синтетических wav (Piper, 16 кГц, 1.2 МБ) для E04
```

Требования к коду набора: UTF-8 с BOM, без `??`, `?.`, тернарного `?:`, `&&`/`||`, `-Parallel`, `-AsHashtable`;
пути через `Join-Path` с двумя аргументами или `Join-KitPath`.
