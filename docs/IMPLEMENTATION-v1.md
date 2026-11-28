# Реализация v1 (заметки Основного кодера)

> Концептуальная архитектура и план — `docs/ARCHITECTURE.md` и `docs/PLAN.md` (Оркестратор). Здесь — как устроен написанный код.

```
 ┌──────────── Host (Avalonia, .NET 8) ─────────────┐
 │ UI (MVVM) ── AssistantPipeline ── ModuleManager  │
 │                                    │ McpClient ×N │
 └────────────────────────────────────┼─────────────┘
          stdio JSON-RPC (MCP)        │
   ┌──────────────┬───────────────────┼──────────────┬──────────────┐
   ▼              ▼                   ▼              ▼
 voice          personality         brain          memory
 (wake/VAD/     (persona,           (NVIDIA →      (SQLite log, vectors
  STT/TTS)       persona.compose)    Gemini → OR)   local-hash, summaries)
```

**Принципы**
- Модуль = отдельный процесс = MCP-сервер (stdio). Модули не знают друг о друге; всё межмодульное — через хост.
- Хост лёгкий: процесс модуля стартует на первом `tools/call` (`ModuleManager.CallAsync`), гасится после
  `idleTimeoutSeconds` без вызовов (во время активного вызова — никогда), `keepAlive` запрещает гашение
  (включается для voice, пока работает always-on wake-цикл). Упавший модуль: `Crashed` → ленивый рестарт
  на следующем вызове; для `autostart`/`keepAlive` — авто-рестарт с бэкоффом, не более 3 раз за минуту.
- Остановка: закрыть stdin (штатный MCP stdio shutdown) → 2 с → kill дерева процессов.

**Поток одного хода** (`AssistantPipeline`)
Имена tools — по контракту `shared/contracts/*.json` (ARCHITECTURE §7); на хосте — константы из сгенерированного
`ContractNames.g.cs`.
1. `voice.listen.start(followup=false)` — ждёт wake-word, пишет фразу до тишины (VAD), STT → текст
   (`followup=true` — push-to-talk, без wake). Или текст из поля ввода.
2. параллельно `memory.get_session` (сводка + последние реплики), `memory.search(query=user_text)`, `memory.get_profile`.
3. `personality.persona.compose(user_text, profile, memories, summary, history)` → messages + chat_options.
4. `brain.complete(messages, temperature, max_tokens)` → ответ (+ provider/model/attempts).
5. фоном: `memory.ingest(user)`, `memory.ingest(assistant)` → если `needs_summary` → `memory.summarize_now` →
   `brain.complete(system, [{user: prompt}])` → `memory.upsert_summary(request_id)`.
6. `voice.speak(reply)` (если включена озвучка).

Состояния UI: idle / listening / thinking / speaking / error. Источник — шаги пайплайна и события
voice (`notifications/message` с `{"event": "voice/wake" | "voice/vad" | "voice/tts_audio_start" | …}`).

**Память (`modules/memory`, вынесена из Личности)**: SQLite (`messages`, `memories`, `pending_summaries`). Векторы — в BLOB (float32),
поиск — косинус brute-force (достаточно для v1; дальше sqlite-vec/Rust). `EmbeddingProvider`:
`local-hash` (по умолчанию, без зависимостей, лексический), `fastembed` (локальная ONNX-модель),
`external` (векторы считает Brain.embed через хост). Векторы помечены `space` и сравниваются только внутри одного space.
Суммаризация: при > `summarize_after` несжатых сообщений `ingest` возвращает `needs_summary`, `summarize_now` готовит
запрос на старые (кроме `keep_recent`), хост прогоняет его через `brain.complete` и возвращает `upsert_summary` —
summary rolling (учитывает предыдущую).

**Замеры RAM (Linux, этот стенд)**
| Процесс | RSS |
|---|---|
| Python MCP-сервер brain / personality / memory в простое | ~66 МБ каждый |
| voice в простое (модели не загружены) | ~69 МБ |
| voice + openWakeWord (hey_jarvis, onnx) | ~230 МБ (сам `import openwakeword` ≈ 145 МБ) |
| Хост Avalonia (Release, Xvfb, software rendering) | ~185–205 МБ |

Вывод: «< 200 МБ в простое» выполнимо только если в простое живёт один хост, а модули спят.
Always-on wake-word на openWakeWord бюджет превышает — см. открытые вопросы в INTEGRATION.md.
