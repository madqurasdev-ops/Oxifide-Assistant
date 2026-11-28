# Oxifide-Assistant

## Voice Assistant (v1)

Модульный desktop-компаньон: лёгкий хост на Avalonia (.NET 8) + модули-процессы на Python,
общение по **MCP (stdio, JSON-RPC 2.0)**. Хост поднимает модуль при первом вызове и гасит после простоя.

```
host/                     Avalonia-хост (.NET 8)
  modules.json            реестр модулей: команда, idle-таймаут, autostart, keepAlive
  src/VoiceAssistant.Core McpClient, ModuleManager, AssistantPipeline, контракты (без UI)
  src/VoiceAssistant.Host UI (MVVM): индикатор состояния, лента реплик, ввод, Mainframe, трей
  tests/                  интеграционные тесты хоста против реальных Python MCP-серверов
modules/
  voice/                  wake-word (openWakeWord) · VAD (webrtcvad/energy) · STT (faster-whisper) · TTS (Piper)
  personality/            персона · сборка промпта (persona.compose); памяти внутри нет
  brain/                  облачные LLM: NVIDIA → Gemini → OpenRouter с фолбэком
  memory/                 лог диалога · векторная память (local-hash) · сводки (суммаризацию оркестрирует хост)
shared/contracts/         <module>.json + common.json — источник правды по tools/событиям (ARCHITECTURE §7);
                          mcp-contracts.json и host ContractNames.g.cs генерируются scripts/gen_contracts.py
docs/                     ARCHITECTURE.md + PLAN.md (Оркестратор), IMPLEMENTATION-v1.md, INTEGRATION.md (точки стыковки)
scripts/                  setup.ps1 + test_all.ps1 (Windows), setup_dev.sh, test_all.sh, check_contracts.py, gen_contracts.py, smoke_mcp.py
```

## Установка на Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```
(или двойной клик по `setup.cmd`, в том числе из portable zip релиза). Одна команда ставит Python 3.11 и .NET 8.0 (если нет),
venv для каждого модуля, PyTorch **2.8.0+cu128** для voice (CPU-фолбэк без NVIDIA), модели (faster-whisper, Piper, Vosk),
создаёт `.env`, собирает хост и кладёт ярлык на рабочий стол. Повторный запуск безопасен. `-DryRun` — показать шаги.

XTTS-v2 (лицензия Coqui CPML, только некоммерческое использование) **не** качается сам: добавьте `COQUI_TOS_AGREED=1` в `.env`
или передайте `-AgreeCpml`. Если extra `[xtts]` и `fetch_voice_models.py` ещё не в дереве (ветка голоса не слита),
установщик это переживает: Piper качается встроенной загрузкой, `[xtts]` пропускается. `-SkipXtts` отключает extra и загрузку весов.

Подробно и флаги: [docs/INSTALL-WINDOWS.md](docs/INSTALL-WINDOWS.md); `.exe`-установщик и сборка как в `release.yml`: [installer/README.md](installer/README.md).

## Быстрый старт (разработка, Linux/macOS)

```bash
scripts/setup_dev.sh            # venv для каждого модуля (uv или venv+pip); --voice-full = все аудио-пакеты
cp .env.example .env            # ключи NVIDIA_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY
scripts/test_all.sh             # pytest модулей + проверка контрактов + dotnet test
dotnet run --project host/src/VoiceAssistant.Host
```

- Python: **3.11 для всех модулей** (`requires-python = ">=3.11,<3.12"`; openWakeWord тянет `tflite-runtime`, для Linux нет колёс под 3.12+). .NET 8 (`net8.0`, SDK 8.0.x закреплён в `global.json`, rollForward latestFeature).
- Модели голоса не входят в репо. Whisper скачивается сам при первом STT; Piper-голос (`*.onnx` + `*.onnx.json`)
  положить в `$VA_MODELS_DIR` (по умолчанию `~/.local/share/voice-assistant/models`,
  на Windows `%LOCALAPPDATA%\VoiceAssistant\models`). Пред-обученные wake-модели openWakeWord качаются при первом запуске.
- Конфиги модулей: `modules/*/<name>.example.toml` → `<name>.toml` рядом (или env `BRAIN_CONFIG`/`PERSONALITY_CONFIG`/`MEMORY_CONFIG`/`VOICE_CONFIG`).
- Ключи — только из окружения/`.env` (хост читает `.env` в корне и передаёт модулям). В коде и конфигах ключей нет.

## Тесты в Docker

`scripts/docker_test.sh` — ruff + pytest каждого модуля и полная проверка контрактов (с запуском серверов) в контейнере
`python:3.11-slim` (CPU). Только для тестов и CI, не для запуска ассистента: микрофон и GPU — нативно.
Подробно: [docs/DOCKER.md](docs/DOCKER.md).

## Память и нагрузка

Модули ленивые: тяжёлые импорты и модели грузятся при первом использовании, STT/TTS выгружаются по простою,
процессы модулей убиваются хостом после `idleTimeoutSeconds`. Замеры на Linux (см. docs/IMPLEMENTATION-v1.md):
пустой MCP-сервер модуля ~65–70 МБ RSS; voice с загруженным openWakeWord ~230 МБ.

## Rust (не в v1)

Кандидаты: always-on wake-word + VAD как крошечный нативный процесс (onnxruntime/ `ort` без Python —
openWakeWord в Python сам по себе ~145 МБ), аудио-захват/ресемплинг, быстрый векторный поиск при росте памяти.

## License

MIT — see [LICENSE](LICENSE). Model weights and voice data are not part of the repo and keep their own licenses.
