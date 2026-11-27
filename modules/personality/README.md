# Personality (va-personality)

Персона + память диалога. SQLite в `$VA_DATA_DIR/personality.sqlite3`; правки персоны — `persona.override.json` рядом.
Эмбеддинги: `local-hash` (по умолчанию) · `fastembed` (`pip install -e .[fastembed]`) · `external` (через хост и Brain.embed).

## Tools
| Tool | Вход | Выход |
|---|---|---|
| `build_context` | `user_text`, `session_id="default"`, `query_embedding?{space,vector}` | `{messages[], chat_options{temperature,max_tokens}, memories_used[]}` |
| `remember` | `user_text`, `assistant_text`, `session_id` | `{stored_ids, summarize_request?, embed_requests[]}` |
| `apply_summary` | `request_id`, `summary` | `{memory_id, summarized_count, embed_requests[]}` |
| `store_embeddings` | `items[{memory_id, vector}]`, `space` | `{updated}` |
| `memory_add` | `text`, `kind="fact"` | `{memory_id, embed_requests[]}` |
| `memory_search` | `query`, `k=5`, `query_embedding?` | `{results[{memory_id, kind, text, score}]}` |
| `memory_forget` | `memory_id` | `{deleted}` |
| `get_persona` / `update_persona(patch)` | — / `{name?, language?, style?, system_prompt?, temperature?, max_tokens?}` | persona |
| `stats` | — | счётчики + `embedding_space` |

Суммаризация (модуль не зовёт Мозги сам): `remember` → `summarize_request` → хост: `brain.summarize` → `apply_summary`.
