# Voice (va-voice)

Локальный голос: wake-word **openWakeWord**, VAD **webrtcvad** (или energy), STT **faster-whisper** (int8),
TTS **Piper**. Все тяжёлые пакеты — extras и ленивые импорты; без них сервер стартует, а tool вернёт ошибку
с подсказкой `pip install 'va-voice[stt]'` и т.п. STT/TTS выгружаются после `unload_after_s` простоя.

```bash
uv venv .venv -p 3.11 && uv pip install -p .venv -e '.[all,dev]'   # Python 3.11: tflite-runtime для openWakeWord
cp voice.example.toml voice.toml
# Piper-голос: https://huggingface.co/rhasspy/piper-voices → ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx(+.json)
#   в $VA_MODELS_DIR (по умолчанию ~/.local/share/voice-assistant/models)
VOICE_AUDIO_BACKEND=null .venv/bin/python -m va_voice   # без микрофона/динамиков (для разработки)
```
Linux: нужен системный PortAudio (`libportaudio2`) для `sounddevice`.

## Tools
| Tool | Вход | Выход |
|---|---|---|
| `listen` | `wait_for_wake=true`, `wake_timeout_s?` (null = бесконечно), `max_utterance_s=15` | `{status: ok/timeout/no_speech/cancelled, wake_word, text, language, duration_s}` |
| `cancel_listen` | — | `{cancelled}` |
| `transcribe_file` | `path`, `language?` | `{text, language, duration_s}` |
| `speak` | `text` | `{status: done/stopped, duration_s}` (блокирует до конца воспроизведения) |
| `stop_speaking` | — | `{stopped}` |
| `synthesize_to_file` | `text`, `path` | `{path, duration_s}` |
| `preload` / `unload` | `components?[wake, vad, stt, tts]` | status |
| `status` | — | `{activity, loaded{}, audio_backend, wake_models, stt_model, tts_model, models_dir}` |

События (`notifications/message`, `data` = JSON): `voice.wake_detected`, `voice.speech_started`, `voice.speech_ended`,
`voice.speaking_started`, `voice.speaking_ended`.
