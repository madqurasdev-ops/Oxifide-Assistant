# TTS: XTTS-v2 (клон голоса Артёма) + Piper (запасной)

## Как устроено
- `tts.engine = auto | xtts | piper` (`voice.toml`, секция `[tts]`). **`VA_TTS_ENGINE` в окружении/.env важнее конфига**
  (принимает также `xtts-v2`, `xtts_v2`; неизвестное значение — предупреждение в лог, остаётся значение из конфига).
- `auto`/`xtts`: XTTS-v2 **zero-shot** по референсам (без дообучения). Если нельзя — автоматически Piper
  `ru_RU-denis-medium` (мужской). Причина фолбэка — в `models.status` → `tts.fallback.code`:
  `no_reference`, `coqui_tts_missing`, `no_cuda`, `xtts_model_missing`, `xtts_load_failed`, `xtts_failed`
  (упал во время синтеза — оставшиеся предложения договаривает Piper). Видно в `models.status` → `tts.fallback`
  и в логе; при переходе уходит `notifications/voice/tts_fallback` с полями `from=xtts`, `to=piper`, `reason` (= fallback.code), `message`.
- XTTS и Piper работают в **дочернем процессе** `python -m va_voice.tts_worker`. В процессе va-voice torch/onnxruntime
  не импортируются; `models.unload {components:["tts"]}` или простой `tts.unload_after_s` убивает воркер — RAM/VRAM возвращаются целиком.
- Стриминг: текст делится на предложения (≤180 символов, лимит XTTS для ru — 182), предложение N играет, пока
  синтезируется N+1; внутри предложения — `inference_stream` (звук начинается до конца синтеза предложения).
  `speak.stop` (и `speak {interrupt:true}`) обрывает воспроизведение и отменяет синтез в воркере.

## Референсы (вне репозитория!)
`VA_VOICE_REF` (важнее `[tts.xtts] reference`): файл, папка (берутся *.wav/flac/ogg/mp3 из неё, без подпапок) или
несколько путей через `;` (Windows) / `:` (Linux). Пример: `VA_VOICE_REF=D:\Voices\artem`.
- 3–6 чистых клипов, **суммарно 6–30 с** речи: без музыки, эффектов, эха, рации, шагов и выстрелов, один говорящий.
  Меньше 6 с — нестабильный тембр, больше 30 с XTTS для GPT-латентов не использует (в лог пишется предупреждение).
- Предобработка автоматическая: моно → 22 050 Гц → обрезка тишины по краям, длинные паузы ужимаются до 0,3 с →
  нормализация (−20 dBFS RMS, пик ≤ 0,95). Латенты всех клипов считаются вместе (`get_conditioning_latents` по
  списку: GPT-латенты по 6-секундным кускам, эмбеддинг диктора — среднее по клипам) и кэшируются на диск:
  `<models>/../cache/xtts-latents/<sha256>.pt`. Ключ — хэш содержимого клипов + параметров (`gpt_cond_len`,
  `gpt_cond_chunk_len`, `max_ref_length`, частота, порог тишины) + размер `model.pth`. Повторный старт — без пересчёта.
- Игровое аудио и модели в git не попадают: `modules/voice/.gitignore`, скрипт загрузки отказывается писать в репо.

## Установка на Windows (RTX 5060 Ti, Python 3.11)
```powershell
py -3.11 -m venv .venv ; .\.venv\Scripts\Activate.ps1
pip install -e "modules/voice[audio]"
pip install -r modules/voice/requirements-xtts-cu128.txt    # torch 2.8.0+cu128, coqui-tts 0.28.0 (обычно это делает setup.ps1)
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
#   ожидается: 2.8.0+cu128 True NVIDIA GeForce RTX 5060 Ti
$env:COQUI_TOS_AGREED = "1"     # согласие с CPML (некоммерческая лицензия XTTS-v2): https://coqui.ai/cpml
python modules/voice/scripts/fetch_voice_models.py --piper --xtts   # ~63 МБ + ~1,9 ГБ в %LOCALAPPDATA%\VoiceAssistant\models
```
Почему так:
- **torch 2.8.0**: начиная с 2.9 coqui-tts требует `torchcodec` (на Windows нужны DLL FFmpeg) — лишний риск к релизу.
  cu128-сборки 2.8 поддерживают Blackwell (sm_120). Индекс cu128 на download.pytorch.org содержит torch до 2.11.
- **transformers 4.57.6**: с transformers 5.x XTTS в coqui-tts 0.28 падает в `generate()`
  (`'NoneType' object has no attribute 'get_seq_length'`) — проверено.
- `six` — coqui-tts 0.28 импортирует его, но не объявляет в зависимостях.
- Python 3.11 — канон проекта; coqui-tts 0.28 поддерживает 3.10–3.14, torch 2.8 cu128 есть для cp311.
- Если XTTS нужно держать в отдельном venv — `[tts.xtts] python = "C:\\path\\to\\xtts-venv\\Scripts\\python.exe"`
  (в этом venv должны стоять coqui-tts, torch, numpy, soundfile; путь к `va_voice` передаётся через PYTHONPATH).
- Локальная модель: `[tts.xtts] model_dir` (по умолчанию `<models>\xtts_v2`); без файлов — фолбэк `xtts_model_missing`.

## Настройки синтеза (по умолчанию)
| ключ | значение | почему |
|---|---|---|
| temperature | 0.7 | ниже 0.75 (дефолт inference) и 0.85 (config): тембр стабильнее, меньше «плывущих» гласных; ниже 0.6 — монотонно |
| repetition_penalty | 5.0 | 2.0 даёт зацикливания/бормотание на длинных фразах, 10.0 делает интонацию деревянной |
| top_k / top_p | 50 / 0.85 | дефолты XTTS, проверены авторами |
| length_penalty | 1.0 | нейтрально |
| speed | 1.0 | `speak {speed}` умножается на это значение (XTTS: speed, Piper: length_scale) |
| enable_text_splitting | false | текст режем сами (стриминг по предложениям) |
| stream / stream_chunk_size | true / 20 | первый звук раньше; 20 токенов — баланс задержки и щелчков на стыках |
| gpt_cond_len / chunk / max_ref_length | 30 / 6 / 30 | весь референс (до 30 с) с усреднением по 6-с кускам |

## Проверка
```powershell
$env:VA_VOICE_REF = "D:\Voices\artem"
python -c "from va_voice.config import load_config; from va_voice.engine import VoiceEngine as E; e=E(load_config()); print(e.synthesize_to_file('Здравствуй, путник. Я Артём.', 'test.wav')); print(e.status()['tts'])  # то же, что models.status → tts"
```
`models.status` → `tts.engine_active` должен быть `xtts`, `backend.device` — `cuda`. Первый старт с новыми референсами:
загрузка модели (на CPU этой тестовой машины — 21 с; на GPU ожидаемо не дольше) + расчёт латентов; дальше латенты из кэша.
