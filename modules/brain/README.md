# Brain (va-brain)

Облачные LLM с фолбэком: порядок `nvidia → gemini → openrouter` (`order` в `brain.toml` или `BRAIN_PROVIDER_ORDER`).
Провайдер без ключа пропускается; после 401/403/408/429/5xx/таймаута — `cooldown_s` пауза; ошибка 400 — фолбэк без паузы.

| Провайдер | API | Ключ (env) |
|---|---|---|
| nvidia | OpenAI-совместимый `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` |
| gemini | `generativelanguage.googleapis.com/v1beta` (generateContent, batchEmbedContents) | `GEMINI_API_KEY` |
| openrouter | OpenAI-совместимый `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |

## Tools (контракт `shared/contracts/brain.json`, ARCHITECTURE §7.3)
| Tool | Вход | Выход |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail}` |
| `complete` | `messages[{role,content}]`, `system?`, `stream=false`, `max_tokens?`, `tools?` (v1: ошибка), `preferred_provider?` (первым, остальные — фолбэк), `request_id?`, `temperature?`, `model?` | `{request_id, text, provider, model, usage, finish_reason, attempts[]}` |
| `complete.cancel` | `request_id` | `{cancelled}` |
| `providers.status` | — | `{order, providers[{name, has_key, embeddings, cooldown_left_s, circuit, last_error, model}]}` |
| `providers.set_order` | `order[]` | `{order}` (до рестарта процесса) |
| `models.list` | `provider?` | `{models[{provider, model, kind}]}` |
| `embed` *(ext)* | `texts[]`, `provider?` | `{vectors, space, dim, provider, model}` |

Переименования (было → стало): `chat` → `complete` (`provider` без фолбэка → `preferred_provider` с фолбэком; модель без
фолбэка — `model`), `list_providers` → `providers.status`. `summarize` удалён: суммаризацию оркестрирует хост
(`memory.summarize_now` → `complete` → `memory.upsert_summary`, §7.4). Стриминг-нотификации `notifications/brain/*` — planned.

```bash
.venv/bin/python -m va_brain          # MCP stdio server
.venv/bin/pytest -q                   # фолбэк/кулдаун/HTTP на моках
```
