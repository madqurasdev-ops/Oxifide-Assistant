# E05 — XTTS-v2 на GPU (CUDA sm_120), латентность, VRAM, Piper, фолбэк, кириллица

Прогон на ПК MadQura: Windows, Ryzen 5 5600X, 32 ГБ, RTX 5060 Ti 8 ГБ (Blackwell, sm_120).
Скрипт сам поднимает модуль Голос по MCP stdio (`python -m va_voice`), хост Avalonia не нужен.

## Что нужно

- Установка Oxifide (E01): Python 3.11, venv модуля voice, `torch==2.8.0+cu128`, `coqui-tts`, модели XTTS-v2 и Piper denis.
- Драйвер NVIDIA ≥ 570, `nvidia-smi` в PATH.
- Референсы Артёма: папка WAV **вне репо** (сценарий E06, `%LOCALAPPDATA%\VoiceAssistant\voices\artem`).
- `$env:VA_VOICE_REF` — эта папка; `$env:VA_MODELS_DIR` — если модели не в каталоге по умолчанию.
- `$env:COQUI_TOS_AGREED=1` уже должен быть с установки (повторно скачивать модель не нужно).

## Запуск

```powershell
$py = "C:\path\to\Oxifide-Assistant\modules\voice\.venv\Scripts\python.exe"
$env:VA_VOICE_REF = "$env:LOCALAPPDATA\VoiceAssistant\voices\artem"
# по желанию: $env:VA_MODELS_DIR = "$env:LOCALAPPDATA\VoiceAssistant\models"

# полный прогон (колонки не обязательны: по умолчанию backend=null, время считается по событию tts_audio_start)
& $py .\e05_xtts_gpu.py --python $py

# реальное воспроизведение:
& $py .\e05_xtts_gpu.py --python $py --audio-backend sounddevice

# без GPU и без загрузки моделей (проверка, что скрипт стартует):
& $py .\e05_xtts_gpu.py --dry-run
```

Обёртка PowerShell 5.1: `.\e05_xtts_gpu.ps1` (те же параметры: `-Python`, `-VoiceRef`, `-DryRun`, `-Play`, `-SkipWhisper`).

Отчёт: `results\E05-xtts-gpu.txt` и `.json`, логи сервера в `results\logs\`, wav — в `results\work\`.

## Шаги, ожидание и pass/fail

| id | Что проверяет | PASS | FAIL |
|---|---|---|---|
| `cuda:torch` | версия PyTorch | начинается с `2.8.0` и содержит `cu128` | другая ветка / сборка без CUDA |
| `cuda:available` | `torch.cuda.is_available()` | True | False (XTTS не поедет на GPU) |
| `cuda:sm_120` | compute capability | `(12, 0)` / `sm_120` | другой sm (на 5060 Ti это блокер) |
| `cuda:device` | имя GPU | содержит `5060` | не 5060 — только **WARN**, если sm_120 уже PASS |
| `cuda:smi` | `nvidia-smi` | INFO (имя, драйвер, VRAM) | нет smi — **WARN**, не валит сценарий |
| `xtts:preload` | `models.preload [tts]` | `engine_active=xtts`, `backend.device=cuda`, ≤ 90 с | Piper/фолбэк, ошибка, дольше 90 с |
| `xtts:speak` | `speak` той же фразой | `status=done`, есть `utterance_id` | ошибка или не done |
| `xtts:first_audio` | время до `voice/tts_audio_start` (после preload) | ≤ 10 с | > 20 с или события нет. 10–20 с — **WARN** |
| `vram:whisper` | `models.preload [stt]` при уже загруженном XTTS | used VRAM < 7000 MiB (карта 8 ГБ) | ≥ 7800 MiB или OOM/stt не встал. 7000–7800 — **WARN** |
| `piper:run` | тот же текст через `VA_TTS_ENGINE=piper`, `speak.to_file` | файл есть, duration > 0; время пишется рядом с XTTS | Piper не стартанул / нет wav |
| `fallback:forced` | `VA_TTS_ENGINE=auto` **без** `VA_VOICE_REF` | `engine_active=piper`, есть `fallback.code` (обычно `no_reference`), `speak.to_file` успешен | модуль падает или остаётся на XTTS без референса |
| `cyrillic:path` | копия референсов в `results\work\голоса Артёма`, этот путь в `VA_VOICE_REF` | снова `engine=xtts`, `speak.to_file` в файл `проверка.wav` | фолбэк / ошибка открытия пути |

Итог сценария: **PASS**, если нет ни одного FAIL (WARN допустимы). Код выхода 0 / 1. Код 3 — не задан `--voice-ref` (и нет `--dry-run`).

`--dry-run` не грузит модели и не требует GPU: шаг CUDA становится SKIP/INFO, остальные — SKIP, код 0 (кроме явного FAIL окружения, которого в dry-run нет).

## Замечания

- Имена тулов — контракт §7 (`models.preload`, `speak`, `speak.to_file`, `models.status`). Если сервер ещё со старыми именами (`preload`, `synthesize_to_file`), скрипт пробует их как запасной вариант.
- Первый `speak` после preload может быть дольше из‑за прогрева CUDA — порог 10/20 с это учитывает. Preload отдельно, в замер первого звука не входит.
- `--audio-backend sounddevice` нужен только чтобы услышать голос; автоматический замер идёт по MCP-событию и так.
- Игровые референсы в отчёт и в git не копируются (в `work\голоса Артёма` попадают только на время прогона у пользователя).
