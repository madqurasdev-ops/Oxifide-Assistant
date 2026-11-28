# Точки стыковки (для Стыковщика)

## Контракты: один источник правды (версия 1.0)
Источник правды — `shared/contracts/{common,voice,personality,brain,memory}.json`, сверенные с ARCHITECTURE §7.
Из них генерируются (`python3 scripts/gen_contracts.py`, руками не править) `shared/contracts/mcp-contracts.json` и
`host/src/VoiceAssistant.Core/Contracts/ContractNames.g.cs` (константы `ModuleNames`/`XTools`/`XEvents`, только
`status: implemented`). DTO хоста — `Contracts/Contracts.cs`. Проверка: `python3 scripts/check_contracts.py`
(`--static` без запуска серверов) + `tests/test_contract.py` в каждом модуле + `scripts/tests`.

Решения по §7 (там, где §7 неоднозначен или код уже написан иначе):
- Каждый tool помечен `status` (`implemented`/`planned`) и `origin` (`§7`/`extension`). Planned-tools описаны, но сервер
  их не регистрирует, а у хоста для них нет констант: `wake.set_enabled/set_phrase/status` (voice-wake, Основной кодер),
  `memory.export_notes`. Ресурсы `*://` и нотификации brain/personality/memory — planned.
- Расширения v1 (`origin: extension`, нужны уже написанному коду): `voice.models.preload/unload`, `voice.speak.to_file`,
  `brain.embed`, `memory.get_session` (вместо ресурса `memory://sessions/{id}`), `memory.store_embeddings`, `memory.stats`.
  Поля-расширения в схемах помечены `"x-extension": true`.
- События §7 (`notifications/<module>/<event>`) идут стандартным `notifications/message`, `data.event = "<module>/<event>"`
  (официальный Python SDK не шлёт произвольные методы `notifications/*` без низкоуровневого API).
- v1: один процесс voice; `listen.start(followup=false)` сам ждёт wake-word, ответ сразу содержит транскрипт
  (+ `utterance_id`, `transcribe(utterance_id)` перераспознаёт сохранённую фразу).
- `persona.rules` из §7 отложено (в `Persona` нет поля, персона — зона Основного кодера).
- Суммаризация — хостом (§7.4): `brain.summarize` удалён.

| Было (mcp-contracts.json) | Стало (§7) |
|---|---|
| voice `listen(wait_for_wake)` / `cancel_listen` | `listen.start(followup=!wait_for_wake)` / `listen.stop` |
| voice `transcribe_file(path)` / `speak` / `stop_speaking` | `transcribe(utterance_id \| path)` / `speak` / `speak.stop` |
| voice `status` / `preload` / `unload` / `synthesize_to_file` | `models.status` / `models.preload` / `models.unload` / `speak.to_file` |
| события `voice.wake_detected`, `voice.speech_started/ended`, `voice.speaking_started/ended` | `voice/wake`, `voice/vad{state}`, `voice/tts_audio_start/end` (+ `voice/final_transcript`) |
| personality `get_persona` / `update_persona(patch)` / `build_context` | `persona.get` / `persona.set(поля)` / `persona.compose` (+ `persona.reset`) |
| personality `remember(user, assistant)` | memory `ingest` ×2 |
| personality `memory_add` / `memory_search` / `memory_forget` | memory `remember` / `search` / `forget` |
| personality `apply_summary` / `summarize_request` | memory `upsert_summary(request_id)` / `ingest.needs_summary` + `summarize_now` |
| personality `store_embeddings` / `stats` | memory `store_embeddings` / `stats` |
| brain `chat(provider)` / `list_providers` / `summarize` | `complete(preferred_provider)` / `providers.status` / — |
| — | новое: `health` у всех, `brain.complete.cancel`, `providers.set_order`, `models.list`, `voice.list`, `memory.get_profile` |

## Как добавить новый модуль (например, `modules/music`)
1. `shared/contracts/music.json`: `{"module": "music", "serverName": "va-music", "version": "1.0", "tools": {…}}` —
   обязателен `health` (`origin: §7`, `status: implemented`); остальные tools — `origin: extension`, пока модуль не
   описан в ARCHITECTURE §7 (после добавления `### 7.x … (\`modules/music\`)` — `origin: §7`). События —
   `notifications/music/<event>`. Модуль подхватывается автоматически (поиск по ключу `module`).
2. `python3 scripts/gen_contracts.py` → появятся `ModuleNames.Music`, `MusicTools.*` в `ContractNames.g.cs`.
3. `modules/music/` с MCP-сервером `python -m va_music` (имена tools = контракт), `tests/test_contract.py` по образцу
   других модулей; модуль не импортирует чужие `va_*`.
4. Запись в `host/modules.json` (`name: "music"`, команда, `idleTimeoutSeconds`, `commandWindows` для установщика).
5. В CI — строка в матрице `python-modules`; в `scripts/setup_dev.sh` / `test_all.sh` — `make_venv` / цикл.
6. `python3 scripts/check_contracts.py` — ловит забытый реестр, рассинхрон tools/схем, неверные вызовы хоста.

## Готово и проверено
- `McpClient` (stdio JSON-RPC: initialize, tools/list, tools/call, notifications, cancel, ping от сервера).
- `ModuleManager`: ленивый старт, idle-kill, keepAlive, детект падения + рестарт, статусы/RAM для UI.
- `AssistantPipeline`: текстовый ход Память (get_session/search/get_profile) → Личность.persona.compose → Мозги.complete →
  Голос.speak; фоном Память.ingest ×2 (+ суммаризация хостом: summarize_now → complete → upsert_summary); wake-цикл; push-to-talk.
- Модуль `memory` в реестре хоста (`host/modules.json`), idle-kill позже brain/personality (§5.2).
- Интеграционные тесты хоста против реальных personality + memory и фейкового brain (`host/tests`).

## TODO / точки стыковки
| # | Где | Что сделать |
|---|-----|-------------|
| 1 | `AssistantPipeline.ComposeAsync` | Режим `embedding.mode=external`: сначала `brain.embed([text])`, передать `query_embedding={space, vector}` в `memory.search`. |
| 2 | `AssistantPipeline.RememberAsync` | `external`: для `embed_requests` из `ingest`/`remember`/`upsert_summary` → `brain.embed` → `memory.store_embeddings(items, space)`. |
| 3 | `MainViewModel` / pipeline | Barge-in: во время `speak` слушать wake-word/VAD и звать `voice.speak.stop`. Сейчас half-duplex (есть кнопка ■). |
| 4 | Brain | Стриминг ответа (`stream=true`) → частичный TTS по предложениям. Нужен расширенный контракт (progress-нотификации или отдельный tool). |
| 5 | Host | Настройки (персона, выбор провайдера, устройства аудио, wake-модель) в Mainframe → `personality.persona.set`, `brain.providers.set_order`, конфиги модулей. |
| 6 | Host | Нормальное логирование (сейчас `ModuleManager.Log` → `Debug.WriteLine`); лог модулей пишется в stderr. |
| 7 | Brain | Событие `notifications/brain/provider_fallback` в UI (planned; сейчас `attempts` в результате `complete` и лог stderr). |
| 8 | McpClient | Запросы сервер→клиент кроме `ping` (`sampling/createMessage`, `roots/list`) отвечают -32601. Если понадобится — маршрутизировать sampling в brain.complete. |
| 9 | Voice | silero VAD (сейчас webrtc + energy); выбор устройств ввода/вывода в UI (`voice.toml [audio]`). |
| 10 | Packaging | Сборка релиза: venv/embedded Python для модулей на Windows, `commandWindows` в modules.json, иконка .ico. |

## Правила
- Модуль ↔ модуль только через хост (`ModuleManager.CallAsync(ModuleNames.X, XTools.Y, …)`, без строковых имён tools).
  Модули не импортируют друг друга (проверяет `check_contracts.py`).
- Аргументы tools — snake_case (C#-DTO сериализуются через `McpJson.Options`).
- Ошибки tools: `isError=true` + текст; на хосте → `McpToolException` (префикс SDK срезан).
- Долгие вызовы (`voice.listen.start` с ожиданием wake-word) — `timeout: null`; отмена — `voice.listen.stop` (или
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
