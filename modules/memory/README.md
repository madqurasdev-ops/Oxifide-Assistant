# Memory (va-memory)

Отдельный MCP-сервер памяти (ARCHITECTURE §4.1, §7.4): лог диалога, векторная память, сводки сессий.
SQLite в `$VA_DATA_DIR/memory.sqlite3`. Векторы — float32 BLOB, поиск — brute-force косинус внутри одного `space`.
Контракт: `shared/contracts/memory.json`. Конфиг: `memory.toml` / `MEMORY_CONFIG` (образец `memory.example.toml`).

Эмбеддинги v1 — **`local-hash`**: детерминированный хеш слов + символьных триграмм (blake2b → 256 измерений, L2),
без моделей и зависимостей (лексический, не семантический). Опционально: `fastembed` (`pip install -e .[fastembed]`),
`external` (векторы считает `brain.embed` через хост → `store_embeddings`).

Модуль никого не вызывает: суммаризацию оркестрирует хост.

## Tools
| Tool | Вход | Выход |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail}` |
| `search` | `query`, `k?`, `kinds?[profile\|episode\|summary]`, `query_embedding?`, `min_score?`, `exclude_ids?` | `{hits[{id, kind, text, score, ts}]}` |
| `get_profile` | — | `{facts[{id, text, ts}], notes}` |
| `ingest` | `role`, `text`, `session_id`, `ts?` | `{message_id, memory_id?, needs_summary, embed_requests[]}` |
| `remember` | `text`, `kind="profile"` | `{id, embed_requests[]}` |
| `forget` | `id` | `{deleted}` |
| `summarize_now` | `session_id="default"`, `force=false` | `{needs_llm, prompt, system, max_tokens, request_id, covers_from, covers_to}` |
| `upsert_summary` | `session_id`, `text`, `covers_from?`, `covers_to?`, `request_id?` | `{id, summarized_count, embed_requests[]}` |
| `get_session` *(ext)* | `session_id="default"`, `limit?` | `{session_id, summary?, messages[]}` |
| `store_embeddings` *(ext)* | `items[{id, vector}]`, `space` | `{updated}` |
| `stats` *(ext)* | — | счётчики + `embedding_space` |

`export_notes`, ресурсы `memory://…` и `notifications/memory/changed` — planned.

Перенос из `modules/personality` (было → стало): `memory_add` → `remember`, `remember(user, assistant)` → два `ingest`,
`memory_search` → `search` (`results[].memory_id` → `hits[].id`), `memory_forget` → `forget`, `apply_summary` →
`upsert_summary(request_id=…)`, `summarize_request` в ответе `remember` → `ingest.needs_summary` + `summarize_now`,
часть `build_context` про историю → `get_session`. Виды памяти: `fact` → `profile`, `turn` → `episode`.
Старый `personality.sqlite3` не мигрируется (до релиза v1 данных пользователей нет).

## Поток (хост)
```
ход:   memory.get_session + memory.search(user_text) + memory.get_profile → personality.persona.compose → brain.complete
после: memory.ingest(user) → memory.ingest(assistant) → needs_summary?
         → memory.summarize_now → brain.complete(system, [{user: prompt}]) → memory.upsert_summary(request_id)
```
