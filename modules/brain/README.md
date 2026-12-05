# Brain (va-brain)

Облачные LLM с фолбэком: порядок `nvidia → gemini → openrouter` (`order` в `brain.toml` или `BRAIN_PROVIDER_ORDER`).
Провайдер без ключа пропускается; опционально — локальный OpenAI-совместимый `ollama` (см. ниже); после 401/403/408/429/5xx/таймаута — `cooldown_s` пауза; ошибка 400 — фолбэк без паузы.

| Провайдер | API | Ключ (env) |
|---|---|---|
| nvidia | OpenAI-совместимый `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` |
| gemini | `generativelanguage.googleapis.com/v1beta` (generateContent, batchEmbedContents) | `GEMINI_API_KEY` |
| openrouter | OpenAI-совместимый `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |

| ollama (опц.) | OpenAI-совместимый `http://localhost:11434/v1`, ключ не нужен | — (`OLLAMA_API_KEY` только для прокси) |

### Локальная модель (Ollama)
Выключена по умолчанию. Включить: `BRAIN_OLLAMA=1` в `.env` или `[providers.ollama] enabled = true` в `brain.toml`;
модель/адрес — `OLLAMA_MODEL`, `OLLAMA_BASE_URL` (или `model`/`base_url` в `brain.toml`). Если `ollama` не указан в `order`,
он ставится **последним** — облачный порядок NVIDIA → Gemini → OpenRouter не меняется. Перед запросом — быстрая
проверка `GET /models` (таймаут `probe_timeout_s = 1.5`, результат кэшируется 30 с / 10 с при неудаче), так что
выключенная Ollama не тормозит ответ. Модели не упаковываются: `ollama pull <модель>` пользователь делает сам.

### Без ключей
Если ответить некому (нет ключей и нет локальной модели / все провайдеры упали), `complete` не бросает ошибку, а возвращает
честный ответ Артёма: `provider="none"`, `skill.name = "brain_not_configured" | "brain_unavailable"`,
`skill.display` — подсказка, куда вписать ключ (секреты из текстов ошибок маскируются). Локальные навыки при этом работают.

## Tools (контракт `shared/contracts/brain.json`, ARCHITECTURE §7.3)
| Tool | Вход | Выход |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail}` |
| `complete` | `messages[{role,content}]`, `system?`, `stream=false`, `max_tokens?`, `tools?` (v1: ошибка), `preferred_provider?` (первым, остальные — фолбэк), `request_id?`, `temperature?`, `model?` | `{request_id, text, provider, model, usage, finish_reason, attempts[], skill?}` |
| `complete.cancel` | `request_id` | `{cancelled}` |
| `providers.status` | — | `{order, providers[{name, has_key, embeddings, cooldown_left_s, circuit, last_error, model}]}` |
| `providers.set_order` | `order[]` | `{order}` (до рестарта процесса) |
| `models.list` | `provider?` | `{models[{provider, model, kind}]}` |
| `embed` *(ext)* | `texts[]`, `provider?` | `{vectors, space, dim, provider, model}` |

Переименования (было → стало): `chat` → `complete` (`provider` без фолбэка → `preferred_provider` с фолбэком; модель без
фолбэка — `model`), `list_providers` → `providers.status`. `summarize` удалён: суммаризацию оркестрирует хост
(`memory.summarize_now` → `complete` → `memory.upsert_summary`, §7.4). Стриминг-нотификации `notifications/brain/*` — planned.

## Локальные навыки (без LLM и без ключей)
`complete` сначала пробует ответить сам, если последнее сообщение — от пользователя и не заданы `model` и `preferred_provider`:
время, дата, день недели (локальная таймзона ОС), таймер («поставь таймер на 5 минут», «засеки полчаса»,
«напомни через 10 минут выключить чайник», «отмени таймер»), калькулятор («сколько будет 25 в квадрате»,
«посчитай сто разделить на семь»; разбор через `ast`, без `eval`). Код — `src/va_brain/skills/`.

Ответ навыка: `provider="local"`, `model="skill:<name>"` и поле-расширение
`skill = {name, display, actions[]}`. `text` — для озвучки (числа словами), `display` — для UI (цифры).
Таймер модуль не держит (его выгружают по простою): он возвращает `actions=[{type:"timer.start", id, seconds,
label, fire_text}]` или `[{type:"timer.cancel", none_text}]`, а сам таймер живёт в хосте (`VoiceAssistant.Core/Skills/LocalTimers.cs`).
Распознавание консервативное: точное совпадение «ядра» фразы или якорные регулярки; всё прочее уходит в LLM.
Выключить: `[skills] enabled = false` в `brain.toml` или `BRAIN_LOCAL_SKILLS=0`.

```bash
.venv/bin/python -m va_brain          # MCP stdio server
.venv/bin/pytest -q                   # фолбэк/кулдаун/HTTP на моках
```
