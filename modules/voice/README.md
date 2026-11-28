# Voice (va-voice)

Локальный голос: wake-word **«Артём»** (Vosk small-ru; sherpa-onnx / openWakeWord — опции), VAD **webrtcvad** (или energy), STT **faster-whisper** (int8),
TTS **Piper**. Все тяжёлые пакеты — extras и ленивые импорты; без них сервер стартует, а tool вернёт ошибку
с подсказкой `pip install 'va-voice[stt]'` и т.п. STT/TTS выгружаются после `unload_after_s` простоя.

```bash
uv venv .venv -p 3.11 && uv pip install -p .venv -e '.[all,dev]'   # Python 3.11: tflite-runtime для openWakeWord
cp voice.example.toml voice.toml
# Модели TTS (Piper ru_RU-denis-medium, XTTS-v2): python scripts/fetch_voice_models.py --piper [--xtts]; см. docs/TTS.md
#   в $VA_MODELS_DIR (по умолчанию ~/.local/share/voice-assistant/models)
VOICE_AUDIO_BACKEND=null .venv/bin/python -m va_voice   # без микрофона/динамиков (для разработки)
```
STT: faster-whisper `tiny | base | small` (по умолчанию **base**; другое имя — ошибка конфига, путь к локальной
модели разрешён). `device = "auto"`: CUDA (float16), если CTranslate2 видит GPU, иначе CPU (int8); при сбое CUDA
(в т.ч. нет cuBLAS/cuDNN DLL на Windows) — однократный откат на CPU. Хост передаёт выбор из настроек через
`VA_STT_MODEL` / `VA_STT_DEVICE` (переопределяют `voice.toml`). Для CUDA на Windows нужны cuBLAS 12 и cuDNN 9
(`pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` или CUDA Toolkit в PATH) — см. документацию faster-whisper.

Linux: нужен системный PortAudio (`libportaudio2`) для `sounddevice`.

## Tools (контракт `shared/contracts/voice.json`, ARCHITECTURE §7.1)
| Tool | Вход | Выход |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail}` |
| `listen.start` | `followup=false` (false — ждать wake-word, true — слушать сразу), `timeout_ms?` (ожидание wake; null = бесконечно), `language?`, `max_utterance_ms=15000` | `{utterance_id, status: ok/timeout/no_speech/cancelled, wake_word, text, language, duration_s}` |
| `listen.stop` | — | `{stopped}` |
| `transcribe` | `utterance_id?` (последние 4 фразы в RAM) или `path?` (файл, ext), `language?` | `{utterance_id, text, language, confidence, duration_s}` |
| `speak` | `text`, `voice?`/`speed?` (v1 игнорируются), `interrupt=false` | `{utterance_id, status: done/stopped, duration_s}` (блокирует до конца) |
| `speak.stop` | — | `{stopped}` |
| `voice.list` | — | `{voices[{id, path, current}]}` |
| `models.status` | — | `{activity, loaded{}, audio_backend, wake_models, stt_model, tts_model, models_dir}` |
| `models.preload` / `models.unload` *(ext)* | `components?[wake, vad, stt, tts]` | как `models.status` |
| `speak.to_file` *(ext)* | `text`, `path` | `{path, duration_s}` |

`wake.set_enabled` / `wake.set_phrase` / `wake.status` — процесс **voice-wake** (`python -m va_voice.wake_server`,
stdlib-MCP без `mcp`/pydantic/numpy/torch). В контракте v1.0 они ещё `planned`: процесс готов и покрыт тестами
(`tests/test_wake_server.py` сверяет его tools с `voice.json`, process `voice-wake`), подключение к хосту — после
перевода в `implemented` (точный фрагмент — `docs/WAKE-ARTEM.md`). До этого always-on wake работает в основном процессе
через `listen.start(followup=false)` тем же движком.

## Wake-word «Артём» (кратко, подробно — `docs/WAKE-ARTEM.md`)
- По умолчанию **Vosk small-ru** в режиме грамматики `["артём", <слова-заполнители>, "[unk]"]`, порог — confidence
  слова (`[wake].threshold`, 0.8). Модель вне репозитория: `python tools/download_wake_model.py vosk`
  (sha256-проверка) → `$VA_MODELS_DIR/vosk-model-small-ru-0.22`; extra `.[wake]`.
- Альтернатива: `engine = "sherpa"` (sherpa-onnx KWS, ~130 МБ RSS против ~220 МБ у Vosk), extra `.[wake-sherpa]`,
  `download_wake_model.py sherpa`. openWakeWord — extra `.[wake-oww]`.
- voice-wake после «Артём» пишет команду до тишины в `$VA_VOICE_UTTERANCE_DIR` (по умолчанию `<tmp>/va-voice-utterances`)
  и шлёт `voice/wake {ts, phrase, score, utterance_id}` → `voice/vad {state: "silence", utterance_id, duration_s}`
  (`duration_s = 0` — ничего не сказали); хост зовёт `transcribe(utterance_id)` у основного процесса и затем снова
  `wake.set_enabled(true)` (one-shot: свой же TTS не будит ассистента). Env: `VA_WAKE_ENGINE`, `VA_WAKE_MODEL`.

События (`notifications/message`, `data` = JSON `{"event": …}`; имена = §7 без префикса `notifications/`):
`voice/wake {ts, phrase, score}`, `voice/vad {state: speech|silence, utterance_id}`,
`voice/final_transcript {utterance_id, text, language, confidence}`, `voice/tts_audio_start|tts_audio_end {utterance_id}`.

Переименования (было → стало): `listen(wait_for_wake)` → `listen.start(followup = !wait_for_wake)`, `cancel_listen` →
`listen.stop`, `transcribe_file(path)` → `transcribe(path=…)`, `stop_speaking` → `speak.stop`, `synthesize_to_file` →
`speak.to_file`, `preload`/`unload`/`status` → `models.preload`/`models.unload`/`models.status`; события
`voice.wake_detected` → `voice/wake`, `voice.speech_started/ended` → `voice/vad`, `voice.speaking_started/ended` →
`voice/tts_audio_start/end`. Логика wake-word не менялась.
