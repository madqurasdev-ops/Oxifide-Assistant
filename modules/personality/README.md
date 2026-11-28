# Personality (va-personality)

Персона и сборка промпта. Памяти здесь нет: она в `modules/memory`, хост сам достаёт из неё данные и передаёт в
`persona.compose` (ARCHITECTURE §4.1). Правки персоны — `$VA_DATA_DIR/persona.override.json`.

Контракт: `shared/contracts/personality.json`.

## Tools
| Tool | Вход | Выход |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail}` |
| `persona.get` | — | `{name, style, system_prompt, language, temperature, max_tokens}` |
| `persona.set` | `name?`, `style?`, `system_prompt?`, `language?`, `temperature?`, `max_tokens?` | персона |
| `persona.compose` | `user_text`, `profile?` (memory.get_profile), `memories?` (memory.search.hits), `locale?`, `summary?`, `history?` (memory.get_session) | `{system, style_hints, safety_prefix, messages[], chat_options, memories_used[]}` |
| `persona.reset` | — | персона по умолчанию |

Переименования (было → стало): `get_persona` → `persona.get`, `update_persona(patch)` → `persona.set(поля)`,
`build_context` → `persona.compose` (память передаёт хост). `remember`/`memory_*`/`apply_summary`/`store_embeddings`/`stats`
→ `modules/memory` (см. его README).
