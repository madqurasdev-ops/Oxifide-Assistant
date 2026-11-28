# E01 — установка и первый запуск

Скрипт: `E01-install.ps1` (PowerShell 5.1). Результат: `<OutDir>\E01-install-result.json`. Контракт — `../README.md`.
Машина: Windows 10/11 x64, NVIDIA RTX 5060 (Blackwell, sm_120), драйвер ≥ 570, интернет, ≥ 20 ГБ свободно. Репозиторий уже лежит на диске
(`-RepoRoot`), хост ассистента закрыт.

```powershell
# обычный прогон (первый setup.ps1 долгий: torch cu128 несколько ГБ + модели, 10–40 мин)
powershell -NoProfile -ExecutionPolicy Bypass -File .\E01-install.ps1 -RepoRoot C:\Oxifide-Assistant -SkipXtts
# уже установлено, проверить только состояние и запуск
powershell -NoProfile -ExecutionPolicy Bypass -File .\E01-install.ps1 -RepoRoot C:\Oxifide-Assistant -SkipCleanInstall
# + сборка Setup.exe (нужен Inno Setup 6)
... -BuildInstaller
```

Параметры: `-SkipCleanInstall` (E01.02 SKIP) · `-CleanInstall` (**разрушительно**: `setup.ps1 -Force` пересоздаёт venv и пересобирает хост; только явно) ·
`-SkipXtts` · `-AgreeCpml` (согласие с лицензией Coqui CPML — решает MadQura; без него и без `COQUI_TOS_AGREED=1` установщик XTTS не качает и пишет SKIP) ·
`-TorchVersion 2.8.0` · `-WantDevice 5060` · `-MinDriver 570` · `-MinFreeGb 20` · `-SetupTimeoutMin 90` · `-RepeatMaxMinutes 10` · `-HostExe` ·
`-HostAliveSeconds 20` · `-HostIdleRamLimitMb 200` · `-BuildInstaller` · `-SetupScript`.
Скрипт передаёт `setup.ps1` только те параметры, что у него реально есть (смотрит AST): `-SkipXtts`, `-AgreeCpml`, `-TorchVersion`, `-Force`.

| id | вид | что делает | ожидаемый результат | как диагностировать FAIL |
|---|---|---|---|---|
| **E01.01** | AUTO | `nvidia-smi --query-gpu=driver_version,name`; место на диске репозитория и папки моделей; HEAD-запросы к `download.pytorch.org/whl/cu128/` и `huggingface.co`; Python 3.11 и .NET 8 — только информация (их ставит setup.ps1) | драйвер ≥ 570; в имени GPU есть `5060`; свободно ≥ 20 ГБ; обе сети доступны (если не `-SkipCleanInstall`); `setup.ps1` существует | `e0101-nvidia-smi.stdout.txt`; драйвер/GPU/диск — в `detail` и `metrics` |
| **E01.02** | AUTO (долго) | Первый `powershell.exe -File scripts\setup.ps1 [-SkipXtts] [-AgreeCpml] [-TorchVersion 2.8.0] [-Force]`, вывод в консоль и в файл; парсит итоговую таблицу; копирует свежий `%LOCALAPPDATA%\VoiceAssistant\logs\setup-*.log` | rc = 0; в таблице нет строк `FAIL`; есть строки итога; строка `torch.cuda (voice)` = `OK` (на машине с GPU `WARN`/`FAIL` = провал); в `detail` — статус XTTS (`SKIP` без `-AgreeCpml` — норма) | `e0102-setup.stdout.txt`, `e0102-setup.setup-log.txt`; таймаут `-SetupTimeoutMin` |
| **E01.03** | AUTO | Снимает «отпечаток» (штампы `modules\*\.venv\.oxifide-setup.stamp`, mtime python в venv, ключевые модели whisper/piper/xtts, mtime `host.exe`, SHA256 `.env`) → повторный `setup.ps1` **без** `-Force` → сравнивает | rc = 0; отпечаток не изменился; в выводе есть строки «уже установлены/собран/есть»; быстрее первого запуска и ≤ 10 мин | `e0103-setup-repeat.stdout.txt`; `detail` перечисляет, что тронуто |
| **E01.04** | AUTO | `common\torch_check.py` в `modules\voice\.venv` | `torch.__version__` начинается с `2.8.0` и содержит `+cu128`; `cuda_available=True`; имя устройства содержит `5060`; capability `12.0`; матмул 256×256 на cuda верный | `e0104-torch.json` (`failed[]`); при версии ≠ 2.8.0 — пин `-TorchVersion` не сработал (в v2 по умолчанию 2.8.0) |
| **E01.05** | AUTO | Ищет `host\src\VoiceAssistant.Host\Assets\tray.png` (или `host\Assets\tray.png`), проверяет сигнатуру PNG; в `host\publish\VoiceAssistant.Host.dll` ищет ресурс `tray.png` | файл есть и это PNG; ресурс вшит (иначе хост падает `FileNotFoundException`) | `detail`: путь, размер; нет ресурса → пересобрать хост |
| **E01.06** | AUTO | Запускает `host\publish\VoiceAssistant.Host.exe`, опрашивает 20 с (RSS каждые 2 с), смотрит дочерние `va_*`, читает лог хоста | процесс жив ≥ 20 с; WorkingSet хоста < 200 МБ (метрики `host_ws_max_mb`); процессов `va_*` нет; в `host-YYYYMMDD.log` свежая строка `[host] start` | `detail`; хост закрылся → лог хоста и «Просмотр событий Windows → Приложение» |
| **E01.07** | MANUAL | Хост из E01.06 остаётся запущенным; вопрос «Иконка ассистента видна в трее?» (нужно посмотреть в области уведомлений, в т.ч. за стрелкой ^, навести курсор и кликнуть) | иконка видна, подсказка «Голосовой ассистент», клик открывает окно. `-NonInteractive` → `MANUAL` | ответ `n` + комментарий в `detail`; хост после вопроса останавливается |
| **E01.08** | AUTO по флагу | `-BuildInstaller`: ищет `ISCC.exe` (PATH, Program Files (x86)/Program Files/LocalAppData `Inno Setup 6`), `ISCC /DAppVersion=0.0.0-e2e /DSourceDir=<RepoRoot> /DOutputDir=<OutDir>\installer-out installer\oxifide.iss` | rc = 0; `Oxifide-Assistant-Setup-0.0.0-e2e.exe` > 1 МБ (предупреждение в detail, если > 1 ГБ); `.env`/`.venv` не в пакете (Excludes в `.iss`); в отчёт идут размер и SHA256, сам exe не копируется | `e0108-iscc.stdout.txt`; без флага — `SKIP` |

## Ограничения

* На Linux/в CI шаги E01.01–E01.04, E01.06, E01.08 помечаются `SKIP` (Windows-only); шаг E01.05 работает везде.
* Сам `Setup.exe` скрипт **не запускает** (установка на машину пользователя — ручной шаг).
* `-CleanInstall` не откатывает ничего: перед ним закройте хост и убедитесь, что `.env` сохранён (скрипт `.env` не удаляет, но `-Force` пересоздаёт venv и хост).
