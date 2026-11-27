# Brain (va-brain)

Облачные LLM с фолбэком: порядок `nvidia → gemini → openrouter` (`order` в `brain.toml` или `BRAIN_PROVIDER_ORDER`).
Провайдер без ключа пропускается; после 401/403/408/429/5xx/таймаута — `cooldown_s` пауза; ошибка 400 — фолбэк без паузы.

| Провайдер | API | Ключ (env) |
|---|---|---|
| nvidia | OpenAI-совместимый `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` |
| gemini | `generativelanguage.googleapis.com/v1beta` (generateContent, batchEmbedContents) | `GEMINI_API_KEY` |
| openrouter | OpenAI-совместимый `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |

## Tools
| Tool | Вход | Выход |
|---|---|---|
| `chat` | `messages[{role,content}]`, `provider?` (без фолбэка), `model?`, `temperature?`, `max_tokens?` | `{text, provider, model, usage, attempts[]}` |
| `embed` | `texts[]`, `provider?` | `{vectors, space, dim, provider, model}` |
| `summarize` | `messages[]`, `instruction?`, `max_words=120`, `language?` | `{summary, provider, model}` |
| `list_providers` | — | `{order, providers[{name, has_key, embeddings, cooldown_left_s}]}` |

Полные схемы — `shared/contracts/mcp-contracts.json`.

```bash
.venv/bin/python -m va_brain          # MCP stdio server
.venv/bin/pytest -q                   # фолбэк/кулдаун/HTTP на моках
```
