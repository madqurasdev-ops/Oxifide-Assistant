# Установка на Windows

Целевая машина: Windows 10 1809+ / 11 x64. NVIDIA (RTX 50xx / Blackwell) — PyTorch **2.8.0+cu128**, драйвер NVIDIA **570+**.
Канон проекта: **.NET 8.0** (`global.json`) и **Python 3.11** для всех модулей (включая voice).

Torch закреплён на 2.8.0 специально: сборки 2.9+ тянут `torchcodec` (на Windows нужны FFmpeg DLL) и ломают coqui-tts 0.28.

## Вариант 1. Установщик `.exe` (из GitHub Release)
Запустить `Oxifide-Assistant-Setup-<версия>.exe` → «Далее». Права администратора не нужны (ставится в
`%LOCALAPPDATA%\Programs\Oxifide-Assistant`). В конце установщик сам запускает `scripts\setup.ps1`
(окно PowerShell с логом, 10–30 минут: PyTorch и модели — несколько ГБ) и открывает `.env` для ключей.
Чтобы скачать XTTS-v2, отметьте согласие с Coqui CPML в мастере (или потом `setup.cmd -AgreeCpml`).

Сборка `.exe` совпадает с `.github/workflows/release.yml` — см. [installer/README.md](../installer/README.md).

Портативный zip (`Oxifide-Assistant-<ver>-win-x64.zip` из того же релиза): распаковать и запустить `setup.cmd`.

## Вариант 2. Из исходников (одна команда)
```powershell
git clone https://github.com/madqurasdev-ops/Oxifide-Assistant.git
cd Oxifide-Assistant
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```
или двойной клик по `setup.cmd` в корне репозитория.

Повторный запуск безопасен: готовое пропускается, оборванные загрузки докачиваются, `.env` не затирается.

## Что делает `scripts\setup.ps1`
1. **Python 3.11** — ищет (`py -3.11`, `%LOCALAPPDATA%\Programs\Python\Python311`, PATH; заглушка Microsoft Store игнорируется),
   иначе ставит `winget install Python.Python.3.11 --scope user`, иначе официальный `python-3.11.9-amd64.exe` (per-user, тихо).
2. **.NET SDK 8.0** — ищет SDK 8.0.x, иначе `winget install Microsoft.DotNet.SDK.8`, иначе официальный `dotnet-install.ps1 -Channel 8.0`
   в `%LOCALAPPDATA%\Microsoft\dotnet` (без админа). Хост публикуется из корня репозитория, чтобы подхватить `global.json`.
3. **venv на каждый модуль** — все папки `modules\*\` с `pyproject.toml` или `requirements*.txt` (новые модули, например memory/music,
   подхватываются автоматически), `modules\<m>\.venv` на Python 3.11 — ровно туда, куда смотрит `commandWindows` в `host\modules.json`.
   Только `.venv\Scripts\python.exe -m pip` (ничего из `.venv\bin`). `pip install -e <модуль>[all]` (если extra `all` есть).
4. **voice: PyTorch 2.8.0** `torch==2.8.0+cu128` и `torchaudio==2.8.0+cu128` с `https://download.pytorch.org/whl/cu128`,
   если найден NVIDIA GPU (`nvidia-smi`/WMI), иначе (или с `-Cpu`) `2.8.0+cpu`. Остальные пакеты voice ставятся с этим индексом
   как дополнительным, чтобы pip не заменил `+cu128` на CPU-сборку с PyPI.
5. **extra `[xtts]`** — ставится в venv voice, **только если** он объявлен в `modules/voice/pyproject.toml` и нет `-SkipXtts`.
   Если ветка голоса ещё не слита и extra нет — установщик не падает, extra просто не ставится
   (`-WithXttsRuntime` тогда может поставить `coqui-tts` как временный фолбэк).
6. **Модели** в `%LOCALAPPDATA%\VoiceAssistant\models` (вне репозитория; путь пишется в `.env` как `VA_MODELS_DIR`):

   | Модель | Куда | Кто использует |
   |---|---|---|
   | faster-whisper `tiny` / `base` / `small` | `models\tiny\`, `models\base\`, `models\small\` | voice STT (`[stt] model = "small"`) |
   | Piper (по умолчанию голос из `voice.example.toml`, иначе `irina`) | `models\` | voice TTS (`[tts] model`) |
   | Vosk `vosk-model-small-ru-0.22` | `models\vosk-model-small-ru-0.22\` (`VA_VOSK_MODEL_DIR`) | резерв / будущий лёгкий STT |
   | XTTS-v2 (coqui) | `models\xtts_v2\` (`VA_XTTS_MODEL_DIR`) | TTS-клон после слияния ветки голоса; **только** при `COQUI_TOS_AGREED=1` или `-AgreeCpml` |
   | openWakeWord (пред-обученные) | внутри `modules\voice\.venv` | voice wake-word |

   Если есть `modules/voice/scripts/fetch_voice_models.py`, Piper (denis/dmitri) и XTTS качаются им;
   иначе — встроенная загрузка (те же URL, XTTS в `xtts_v2`). Игровое аудио установщик никогда не скачивает.
7. **`.env`** — из `.env.example`, если его нет. Ключи `NVIDIA_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` остаются пустыми —
   впишите хотя бы один. Дописываются только недостающие `VA_DATA_DIR`, `VA_MODELS_DIR`, `VA_VOICE_REF`, `VA_VOSK_MODEL_DIR`, `VA_XTTS_MODEL_DIR`.
   `VA_VOICE_REF` = `%LOCALAPPDATA%\VoiceAssistant\voices` — пустая папка для **своего** референса голоса.
   `-AgreeCpml` записывает `COQUI_TOS_AGREED=1`.
8. **Хост** — `dotnet publish` (Release, `win-x64`, self-contained) в `host\publish\`, ярлыки «Oxifide Assistant» на рабочем столе и в меню Пуск.
9. **Проверка** — импорт ключевых пакетов в каждом venv, `torch.cuda.is_available()` + матмножение на GPU для voice, наличие моделей.
   Итоговая таблица OK/WARN/FAIL; код выхода 1 при ошибках. Лог: `%LOCALAPPDATA%\VoiceAssistant\logs\setup-*.log`.

## Флаги
| Флаг | Что делает |
|---|---|
| `-DryRun` (или `-WhatIf`) | показать все шаги и команды, ничего не меняя |
| `-Cpu` | PyTorch 2.8.0+cpu даже при наличии NVIDIA |
| `-SkipModels` | не качать модели |
| `-SkipXtts` | не ставить extra `[xtts]` и не качать веса XTTS, даже если есть согласие CPML |
| `-AgreeCpml` | согласие с Coqui CPML: скачать XTTS-v2 и записать `COQUI_TOS_AGREED=1` в `.env` |
| `-ModelsDir D:\models`, `-DataDir D:\oxifide` | другие папки моделей/данных (пишутся в `.env`) |
| `-WhisperModels small` / `-PiperVoices irina,denis` | какие модели качать |
| `-Only voice,brain` | только эти модули |
| `-SkipHostBuild`, `-NoShortcut`, `-SkipPrereqs` | не собирать хост / без ярлыков / не ставить Python и .NET |
| `-Dev` | + dev-зависимости (pytest) |
| `-WithXttsRuntime` | если extra `[xtts]` ещё нет — поставить `coqui-tts` вручную |
| `-TorchVersion 2.8.0` | версия torch (по умолчанию уже 2.8.0) |
| `-Force` | пересоздать venv, переустановить пакеты, пересобрать хост (существующий `.env` не затирается) |
| `-ListModules` | показать найденные модули и выйти |

## Тесты на Windows
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Dev -SkipModels   # venv с pytest
powershell -ExecutionPolicy Bypass -File scripts\test_all.ps1                 # pytest модулей + check_contracts + dotnet test
```
`test_all.ps1` — аналог `scripts/test_all.sh`, всегда через `modules\<m>\.venv\Scripts\python.exe -m pytest` (ничего из `.venv/bin`).

## Если что-то пошло не так
- **`torch.cuda` недоступна при наличии RTX 50xx** — обновить драйвер NVIDIA до 570+ и запустить установщик снова.
- **Загрузка оборвалась** — просто запустить ещё раз (докачка через `curl.exe -C -`).
- **Нет winget** (старый Windows 10) — сработают официальные инсталляторы Python и .NET.
- **Хочу XTTS после установки** — вписать `COQUI_TOS_AGREED=1` в `.env` и снова запустить `setup.ps1` (докачает только веса).
- Удаление: «Установка и удаление программ» → Oxifide Assistant (venv и `host\publish` удаляются; `.env` в папке
  установки, модели и данные в `%LOCALAPPDATA%\VoiceAssistant` остаются — ключи не теряем; удалить вручную при желании).
