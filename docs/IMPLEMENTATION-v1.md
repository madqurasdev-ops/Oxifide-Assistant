# Реализация v1 (заметки Основного кодера)

> Концептуальная архитектура и план — `docs/ARCHITECTURE.md` и `docs/PLAN.md` (Оркестратор). Здесь — как устроен написанный код.

```
 ┌──────────── Host (Avalonia, .NET 8) ─────────────┐
 │ UI (MVVM) ── AssistantPipeline ── ModuleManager  │
 │                                    │ McpClient ×N │
 └────────────────────────────────────┼─────────────┘
          stdio JSON-RPC (MCP)        │
   ┌──────────────┬───────────────────┼──────────────┐
   ▼              ▼                   ▼
 voice          personality         brain
 (wake/VAD/     (persona, SQLite    (NVIDIA → Gemini →
  STT/TTS)       memory, summaries)  OpenRouter, fallback)
```

**Принципы**
- Модуль = отдельный процесс = MCP-сервер (stdio). Модули не знают друг о друге; всё межмодульное — через хост.
- Хост лёгкий: процесс модуля стартует на первом `tools/call` (`ModuleManager.CallAsync`), гасится после
  `idleTimeoutSeconds` без вызовов (во время активного вызова — никогда), `keepAlive` запрещает гашение
  (включается для voice, пока работает always-on wake-цикл). Упавший модуль: `Crashed` → ленивый рестарт
  на следующем вызове; для `autostart`/`keepAlive` — авто-рестарт с бэкоффом, не более 3 раз за минуту.
- Остановка: закрыть stdin (штатный MCP stdio shutdown) → 2 с → kill дерева процессов.

**Поток одного хода** (`AssistantPipeline`)
1. `voice.listen(wait_for_wake)` — ждёт wake-word, пишет фразу до тишины (VAD), STT → текст.
   (или текст из поля ввода)
2. `personality.build_context(user_text)` → messages (персона + summary + релевантная память + последние реплики) и chat_options.
3. `brain.chat(messages, temperature, max_tokens)` → ответ (+ provider/model/attempts).
4. фоном: `personality.remember(...)` → если пришёл `summarize_request` → `brain.summarize` → `personality.apply_summary`.
5. `voice.speak(reply)` (если включена озвучка).

Состояния UI: idle / listening / thinking / speaking / error. Источник — шаги пайплайна и события
voice (`notifications/message` с `{"event": "voice.*"}`).

**Память (Личность)**: SQLite (`messages`, `memories`, `pending_summaries`). Векторы — в BLOB (float32),
поиск — косинус brute-force (достаточно для v1; дальше sqlite-vec/Rust). `EmbeddingProvider`:
`local-hash` (по умолчанию, без зависимостей, лексический), `fastembed` (локальная ONNX-модель),
`external` (векторы считает Brain.embed через хост). Векторы помечены `space` и сравниваются только внутри одного space.
Суммаризация: при > `summarize_after` несжатых сообщений Личность отдаёт `summarize_request` на старые
(кроме `keep_recent`), хост прогоняет его через Мозги и возвращает `apply_summary` — summary rolling (учитывает предыдущую).

**Замеры RAM (Linux, этот стенд)**
| Процесс | RSS |
|---|---|
| Python MCP-сервер brain / personality в простое | ~66 МБ каждый |
| voice в простое (модели не загружены) | ~69 МБ |
| voice + openWakeWord (hey_jarvis, onnx) | ~230 МБ (сам `import openwakeword` ≈ 145 МБ) |
| Хост Avalonia (Release, Xvfb, software rendering) | ~185–205 МБ |

Вывод: «< 200 МБ в простое» выполнимо только если в простое живёт один хост, а модули спят.
Always-on wake-word на openWakeWord бюджет превышает — см. открытые вопросы в INTEGRATION.md.
