# Точки стыковки (для Стыковщика)

Контракты: `shared/contracts/mcp-contracts.json` (источник правды) ↔ `host/src/VoiceAssistant.Core/Contracts/Contracts.cs`
(константы tools/событий и DTO). Проверка совпадения серверов с контрактом: `python3 scripts/check_contracts.py`.

## ⚠ Расхождение контрактов (P0 в docs/PLAN.md)
В `shared/contracts/` параллельно лежат схемы Оркестратора (`voice.json`, `brain.json`, `personality.json`, `memory.json`,
`common.json`, `manifest.schema.json`, §7 ARCHITECTURE.md) с другими именами tools (`complete`, `persona.compose`,
`listen.start`, `wake.set_enabled`, …) и **отдельным модулем memory**. Код v1 реализует `mcp-contracts.json`
(память внутри Личности: `memory.py`/`MemoryStore` изолирован и переносится в `modules/memory` без изменений логики).
Свести к одной версии 1.0 — задача P0; хост берёт имена только из `Contracts.cs`, так что переименование — одна точка.

## Готово и проверено
- `McpClient` (stdio JSON-RPC: initialize, tools/list, tools/call, notifications, cancel, ping от сервера).
- `ModuleManager`: ленивый старт, idle-kill, keepAlive, детект падения + рестарт, статусы/RAM для UI.
- `AssistantPipeline`: текстовый ход Личность → Мозги → Личность.remember (+ суммаризация) → Голос.speak; wake-цикл; push-to-talk.
- Интеграционные тесты хоста против реального personality и фейкового brain (`host/tests`).

## TODO / точки стыковки
| # | Где | Что сделать |
|---|-----|-------------|
| 1 | `AssistantPipeline.BuildContextAsync` | Режим `embedding.mode=external`: сначала `brain.embed([text])`, передать `query_embedding={space, vector}` в `build_context`. |
| 2 | `AssistantPipeline.RememberAsync` | `external`: для `embed_requests` из `remember`/`apply_summary`/`memory_add` → `brain.embed` → `personality.store_embeddings(items, space)`. |
| 3 | `MainViewModel` / pipeline | Barge-in: во время `speak` слушать wake-word/VAD и звать `voice.stop_speaking`. Сейчас half-duplex (есть кнопка ■). |
| 4 | Brain | Стриминг ответа (`stream=true`) → частичный TTS по предложениям. Нужен расширенный контракт (progress-нотификации или отдельный tool). |
| 5 | Host | Настройки (персона, выбор провайдера, устройства аудио, wake-модель) в Mainframe → `personality.update_persona`, конфиги модулей. |
| 6 | Host | Нормальное логирование (сейчас `ModuleManager.Log` → `Debug.WriteLine`); лог модулей пишется в stderr. |
| 7 | Brain | Событие `brain.fallback` в UI (сейчас только `attempts` в результате `chat` и лог stderr). |
| 8 | McpClient | Запросы сервер→клиент кроме `ping` (`sampling/createMessage`, `roots/list`) отвечают -32601. Если понадобится — маршрутизировать sampling в Brain.chat. |
| 9 | Voice | silero VAD (сейчас webrtc + energy); выбор устройств ввода/вывода в UI (`voice.toml [audio]`). |
| 10 | Packaging | Сборка релиза: venv/embedded Python для модулей на Windows, `commandWindows` в modules.json, иконка .ico. |

## Правила
- Модуль ↔ модуль только через хост (`ModuleManager.CallAsync`). Модули не импортируют друг друга.
- Аргументы tools — snake_case (C#-DTO сериализуются через `McpJson.Options`).
- Ошибки tools: `isError=true` + текст; на хосте → `McpToolException` (префикс SDK срезан).
- Долгие вызовы (`voice.listen` с ожиданием wake-word) — `timeout: null`; отмена — `voice.cancel_listen` (или
  CancellationToken → `notifications/cancelled`).
- Секреты — только env/`.env`, в modules.json `env` не класть.

## Открытые вопросы к Оркестратору
1. **RAM-бюджет и always-on wake-word.** voice с openWakeWord ≈ 230 МБ RSS (один `import openwakeword` ≈ 145 МБ),
   хост Avalonia ≈ 185–205 МБ (Linux/Xvfb, на Windows с GPU обычно меньше — нужно замерить). «< 200 МБ в простое»
   = хост один, модули спят, wake-word выключен. Варианты: (а) wake-word только по push-to-talk/хоткею в v1;
   (б) тонкий детектор на голом onnxruntime (~60–80 МБ) в Python; (в) отдельный Rust-процесс wake+VAD (~10–20 МБ).
   Рекомендую (в) для v2, (а) по умолчанию в v1.
2. Какая wake-фраза? Пред-обученные openWakeWord — английские (`hey_jarvis`, `alexa`, …); своя русская требует обучения модели.
3. Голос Piper по умолчанию (`ru_RU-irina-medium` / `ru_RU-denis-medium` / …) и STT: `small` int8 (качество) или `base` (скорость/RAM)?
4. Эмбеддинги памяти: оставить `local-hash` (0 МБ, лексический), `fastembed` локально (+~100–200 МБ при работе Личности)
   или облако через Мозги (`external`, нужен п.1–2 из TODO)?
5. Модели по умолчанию у провайдеров (NVIDIA `meta/llama-3.3-70b-instruct`, Gemini `gemini-2.5-flash`,
   OpenRouter `…:free`) и порядок фолбэка — подтвердить.
6. Avalonia 11.3 (взята как стабильная) или сразу 12.x?
7. Одна сессия `default` или сессии по дням/темам?
