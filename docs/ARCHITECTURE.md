# Архитектура v1 — Голосовой ассистент

Документ фиксирует каркас первой версии: минимально рабочий desktop-компаньон «Голос + Личность + Мозги (облако)» с векторной памятью и суммаризацией. Реализация модулей в этот документ не входит.

Дата: 26 ноября 2026 (Europe/Moscow). Обновление ТЗ в тот же вечер: GitHub-монорепо `Oxifide-Assistant`, личность «Артём» (неофициальный образ в духе Metro), локальный TTS с клонированием голоса при условии, что игровые записи и обученные на них модели не попадают в git. Источники — в конце файла.

---

## 1. Цели и ограничения v1

- Лёгкий хост на Avalonia: UI, MCP-клиент, супервизор процессов.
- Модули — отдельные процессы, хост поднимает их по требованию и убивает после простоя.
- Общение между хостом и модулями — только через MCP (плюс отдельный локальный канал для сырого аудио, см. §5.5).
- Модули v1: Голос (wake-word + STT + TTS), Личность, Мозги (NVIDIA / Gemini / OpenRouter), Память (векторная + суммаризация).
- UI ближе к Capri по духу (панель «Mainframe»), **без персонажа / аватара на экране**. Голос и характер — Артёма (см. §2.4), не спрайт.
- Монорепо на GitHub: **`Oxifide-Assistant`**. Хост и каждый модуль в своей папке.
- Секреты (ключи NVIDIA / Gemini / OpenRouter) и пользовательские голосовые материалы — только локально, не в репозитории (см. §4.2–4.4).
- В простое: **< 200 МБ RAM**. Локальные модели — как у Capri (см. §2); клонирующий TTS тяжёлый и живёт только на время реплики.
- Стек: Avalonia (C# / .NET) + Python, точечно Rust.

---

## 2. Что такое Capri и какие у него локальные модели

**Capri Desktop** — неофициальный фан-проект desktop-компаньона (персонаж Capri из *Cyberpunk: Edgerunners*), репозиторий [lachydotmcg/capri-desktop](https://github.com/lachydotmcg/capri-desktop), сайт [capriai.app](https://capriai.app/), лицензия PolyForm Noncommercial 1.0.0. Актуальная линейка на момент исследования: **v0.9.8** (релиз 24 ноября 2026). Это не наш код и не зависимость: мы берём дух интерфейса и ориентир по локальным моделям, персонажа на экран не ставим.

### 2.1. Интерфейс «Mainframe»

Mainframe — домашняя панель настроек и сервисов, с версии 0.8.3 «разложена как Windows»:

- спереди секции **BRAIN**, **VOICE**, **CAPRI**;
- Simple / Advanced Settings;
- горячие клавиши внутри панели: S / M / H — Settings, Mods, главная страница; Tab, стрелки, Enter, Esc;
- глобально: `Ctrl + Alt + M` открывает/закрывает Mainframe (Windows);
- набор ключей провайдеров, голос, память/заметки, помощь.

Чего у нас не будет в v1: персонаж на окнах, call mode, моды/скины, VR, «jobs» с управлением мышью. Что перенимаем по духу: одно окно-пульт (мозги, голос, ключи, память, журнал диалога), набор горячих клавиш, заметки, которые можно править руками.

Источники UI: [README](https://github.com/lachydotmcg/capri-desktop/blob/main/README.md), [setup](https://capriai.app/setup/), [features](https://capridesktop.com/features/), [help](https://capriai.app/help/).

### 2.2. Локальные модели Capri (проверено по README и исходникам `app/`)

| Роль | Что использует Capri | Размер пакета (как в исходниках) | Примечание |
| --- | --- | --- | --- |
| Wake-word «Hey Capri» | **sherpa-onnx Keyword Spotter**, модель **k2-fsa Zipformer KWS 3.3M** (`kws-zipformer-gigaspeech-3.3M-2024-01-01`), Apache-2.0, обучена на GigaSpeech | ~17,6 МБ (`PackSize = 17626723`) | Постоянно слушает свой микрофон, аудио никуда не уходит, пока споттер не сработал. Не openWakeWord. |
| STT («свои уши») | **NVIDIA Parakeet TDT 0.6B v2 int8** (EN) и **Ultra / v3 int8** (25 европейских языков, веса Moondream, CC-BY-4.0), рантайм **sherpa-onnx** | EN ~460 МБ (`482468385` байт), Ultra ~465 МБ (`487131623`) | В списке языков Ultra есть **`ru` и `uk`**. SenseVoice — опционально для CJK. |
| TTS по умолчанию | **Kokoro-82M** (Apache-2.0) через sherpa-onnx | поставляется с «free voice» pack (вместе с runtime sherpa-onnx) | В Mainframe: PREBUILT LOCAL. |
| TTS custom | Piper, Kokoro, Kitten, Pocket TTS (файлы sherpa-onnx) или свой сервер (Kokoro-FastAPI / Fish Speech / Qwen3-TTS) | зависит от файла | |
| TTS HD | **Qwen3-TTS 1.7B** через qwentts.cpp | тяжёлый | Рекомендация Capri: 6 ГБ VRAM и 16 ГБ RAM. **В v1 не берём.** |
| Облачный TTS | Fish Audio, ElevenLabs, OpenAI | — | Вне скоупа обязательного минимума v1. |
| Мозги | Облако: free NVIDIA key, Gemini, OpenRouter и др.; или локально Ollama / любой OpenAI-compatible | локальный мозг: 8–16 ГБ RAM | Для нашей v1 — только облако, как в ТЗ. |
| Память Capri | Файлы `me.md`, `memories.md`, дневные транскрипты; правка в Mainframe | лёгкая | **Векторной памяти в публичных исходниках нет** (модуль `MemoryBook` — заметки и чаты по дням, не эмбеддинги). |

Системные требования Capri (README): при облачном мозге — от **4 ГБ RAM**; при локальном мозге — 8 ГБ, лучше 16 ГБ.

### 2.3. Что это значит для нашего стека

Ориентир «локальные модели как у Capri»:

1. **Wake-word:** sherpa-onnx Zipformer KWS 3.3M (как у Capri) — предпочтительный always-on вариант. Альтернатива, если понадобится своя фраза без переразметки BPE: [openWakeWord](https://github.com/dscripka/openWakeWord) (десятки МБ, свои ONNX-фразы).
2. **STT:** Parakeet TDT 0.6B int8 через sherpa-onnx; для русского — пакет Ultra (язык `ru` в списке Capri). Fallback, если пакет/рантайм не встанет: faster-whisper `small`/`small.en` или Vosk (хуже по качеству, иногда легче).
3. **TTS:** Kokoro-82M через sherpa-onnx. Fallback: Piper (ещё легче, чуть более «роботный»).
4. **Эмбеддинги (у Capri этого нет, это наше требование ТЗ):** multilingual модель, например `BAAI/bge-m3` (тяжелее) или `intfloat/multilingual-e5-small` / `sentence-transformers` MiniLM multilingual (~80–150 МБ в рабочей памяти). Английский `bge-small-en` — только если v1 строго EN.
5. **Векторное хранилище:** **sqlite-vec** (предпочтение v1: один файл, быстрый старт процесса, мало RAM). Альтернативы: LanceDB (удобно, чуть тяжелее), Chroma (избыточен для on-demand процесса).

**HD-голос Qwen3-TTS и локальный LLM в простое не совместимы с бюджетом 200 МБ — только по явному действию пользователя в следующих версиях.**

Оценка RAM чужих рантаймов (не наши замеры; уточнить на целевой машине в поручении на интеграцию):

| Компонент | Оценка RAM в рабочем состоянии | Источник оценки |
| --- | --- | --- |
| Zipformer KWS 3.3M + sherpa + микрофон | ~40–80 МБ | размер модели 3.3M + runtime; пакет 17,6 МБ |
| openWakeWord | ~50–150 МБ | обзоры on-device стеков |
| Parakeet 0.6B int8 (sherpa-onnx) | порядка **1,2 ГБ** | [issue sherpa-onnx #2626](https://github.com/k2-fsa/sherpa-onnx/issues/2626) |
| Kokoro-82M | ~250–500 МБ | 82M весов + ONNX Runtime / sherpa |
| e5-small / MiniLM multilingual | ~80–150 МБ | типичный sentence-transformers |
| sqlite-vec (без модели) | единицы–десятки МБ | движок + индекс |

Именно поэтому wake-word обязан жить в **отдельном лёгком процессе**, а STT/TTS поднимаются только на реплику.

---


### 2.4. Личность и голос: Артём (обновление ТЗ)

Персонаж ассистента — **Артём**, неофициальный фан-образ, вдохновлённый серией игр *Metro* (в частности манерой и тембром, который игроки слышат в *Metro: Last Light*). Проект **не аффилирован** с 4A Games, Deep Silver / Plaion, Дмитрием Глуховским и актёрами озвучки. Имена, вселенные и записи игр — чужая интеллектуальная собственность.

**Факт про голос в Last Light (чтобы не путать ожидания):** в геймплее Артём почти «молчаливый протагонист»; слышимый голос — в основном закадровые/загрузочные нарративы. Русская озвучка Артёма в Last Light / 2033 Redux — **Владимир Плахов**; английская — **Christopher L. Parson (Chris Parson)**. (В оригинальном *Metro 2033* русский голос — Александр Вилков, английский — Oleg Mirochnikov; в *Exodus* русский — Даниил Эльдаров.) Источники: [Метропедия, актёры Last Light](https://metro.fandom.com/ru/wiki/%D0%90%D0%BA%D1%82%D1%91%D1%80%D1%8B_%D0%BE%D0%B7%D0%B2%D1%83%D1%87%D0%B8%D0%B2%D0%B0%D0%BD%D0%B8%D1%8F_Metro:_Last_Light), [IMDb Last Light](https://www.imdb.com/title/tt2134101/fullcredits/), TV Tropes / обзоры состава.

Ассистент будет говорить чаще, чем игровой Артём. Задача личности — сохранить *манеры*, а не цитировать игру.

#### Личность (модуль `modules/personality`)

Дефолтный редактируемый промпт (оригинальный текст проекта, не цитаты из игр/книг), примерно:

- имя: Артём; обращение к пользователю — спокойное, на «ты» или как задаст профиль;
- речь короткой, наблюдательной, без пафоса и «геройского» монолога; сухой, редкий юмор; сначала суть, потом деталь;
- тон приглушённый, собранный, как у человека, привыкшего к тесноте и тишине, а не к сцене;
- не выдаёт себя за официального персонажа вселенной, не рассказывает спойлеры «как факты обо мне в каноне», если пользователь сам об этом не просит;
- в v1 нет управления ОС «за пользователя» — и в промпте это закреплено.

Файл дефолта: `modules/personality/defaults/artem.md` (наш текст). Пользовательский override — в data-каталоге, не в git. `persona.reset` возвращает этот дефолт, не чужой скрипт.

#### Голос (модуль `modules/voice`) и запрет на IP в репозитории

Желаемый тембр — «как в Metro: Last Light». **В репозиторий нельзя класть:**

- записи из игры, саундтрек, вырезанные реплики, датасеты, нарезанные из дистрибутива;
- чекпоинты / RVC / LoRA / Piper, обученные на таком материале;
- любые производные веса, которые пользователь считает «голосом Артёма из игры».

Это лежит **только на машине пользователя**, в каталоге из `.gitignore` (предложение: `data/voices/` относительно `VA_DATA_DIR`, либо явный путь `VA_VOICE_REF` / `voice.reference_dir` в локальном конфиге). В git — лишь `.env.example` и описание полей: путь к референсу, движок, флаг «клонирование включено». Хост и модуль Голоса читают путь из конфига; если файлов нет — работают запасным легальным голосом (Silero / Piper ru, без клонирования) и в UI честно пишут, что референс не задан.

Клонирование конкретного актёра без разрешения — юридический и этический риск. Архитектура даёт *механизм* (локальный референс + локальный движок). Откуда пользователь берёт образец — его ответственность; в документации и UI — предупреждение, без инструкций по извлечению аудио из игры.

#### Сравнение локальных движков клонирования (для русского)

Оценки порядка величин, не наши стендовые замеры. Клонирующий стек **нельзя** держать в простое (бюджет 200 МБ). GPU (NVIDIA) для нормальной скорости почти обязателен, кроме Piper/Silero и отчасти RVC на CPU.

| Подход | Русский | Клонирование | RAM / VRAM (инференс) | Скорость | Лицензия весов | Заметка для v1 |
| --- | --- | --- | --- | --- | --- | --- |
| **XTTS-v2** (Coqui; форк `idiap/coqui-tts`) | Да (в списке 17 языков есть RU) | Zero-shot, ~6 с референса | диск ~2 ГБ; процесс ~3 ГБ RAM; пик VRAM ~2 ГБ (замер на RTX 3070), лучше запас 6 ГБ | ~3–4× быстрее реального времени на mid GPU; старт модели ~10–15 с; лимит ~182 символа на чанк для RU | **Coqui Public Model License — некоммерческая**, в т.ч. на выход | Хороший zero-shot по-русски. Тяжёлый PyTorch. Для v1 — кандидат №1 на «похож на референс», если лицензия проекта это позволяет. |
| **F5-TTS** + русские чекпоинты ([Misha24-10/F5-TTS_RUSSIAN](https://huggingface.co/Misha24-10/F5-TTS_RUSSIAN) и др.) | База EN/ZH; RU — community fine-tune | Zero-shot по клипу + транскрипт (Whisper можно выгрузить после разбора референса) | диск ~1,4 ГБ (+ опционально Whisper small ~0,9 ГБ один раз); ~3 ГБ RAM; VRAM ~2 ГБ | сопоставимо с XTTS, загрузка часто быстрее (~4 с в том же замере) | Код MIT, веса базы и RU-чеков **CC-BY-NC-4.0** (у части чеков ещё ShareAlike) | Сильный кандидат для RU (ударения через `+` / RUAccent). Тоже non-commercial. |
| **Fish Speech** (открытые веса, не облачный Fish Audio) | Зависит от линейки; не все релизы одинаково держат RU | Да, по референсу (десятки секунд в типичных гайдах) | обычно порядка ~4 ГБ VRAM, процесс тяжелее XTTS/F5 | хорошее качество, RTF около 0,1 в обзорах | часть весов Apache-2.0, более новые линейки (Drama и т.п.) — свои ограничительные лицензии; **проверять карточку перед выбором** | Имеет смысл как запасной движок, не как дефолт v1, пока не зафиксирована лицензия и RU-качество. |
| **OpenVoice** (MyShell v2) | Нативно EN, ES, FR, ZH, JA, KO — **русского в списке нет** | Два шага: базовый TTS + «окраска» тембра; кросс-лингвально умеет, но RU — через базовый спикер, качество непредсказуемо | GPU желателен | приемлемо как конвертер тембра | MIT | Для русского v1 **не основной** путь. |
| **Piper** + дообучение | Есть готовые ru-голоса; fine-tune на своём корпусе | Не zero-shot: нужен датасет и обучение, затем лёгкий ONNX | Инференс: **CPU, < 100 МБ**, RTF ≪ 1. Обучение — отдельно и тяжело | После обучения — лучший вариант для бюджета RAM | Старый Piper MIT; актуальный `piper1-gpl` у OHF — **GPL-3.0** (учесть вирусность, если линкуем) | Идеален как *лёгкий fallback* (готовый ru без клонирования). Пользовательский fine-tune «под Артёма» — только локально, в gitignore; в v1 обучение *в приложении* не делаем. |
| **RVC** поверх базового TTS (Silero / Piper ru) | Язык даёт базовый TTS; RVC переносит тембр и в этом смысле языконезависим | Нужна обученная `.pth` (+ индекс); инференс с ~4 ГБ VRAM реален, realtime ~90–300 мс на хорошем тракте | Базовый TTS лёгкий + RVC (HuBERT и т.п.) — суммарно обычно 1–2+ ГБ RAM, VRAM от ~2–4 ГБ | Два прохода (сначала речь, потом конверсия) — выше задержка, чем у Piper, ниже, чем холодный старт XTTS | Инструментарий открытый; **готовая модель тембра — файл пользователя** | Хорош, если пользователь уже принесёт локальную модель. Обучение на игровых дорожках снова IP-зона и не в репо. Для v1 — опциональный пайплайн, не блокер. |
| Silero v5_ru (не клон, fallback) | Отличный русский | Нет | ~1,2 ГБ с PyTorch / намного легче в ограниченных обёртках; VRAM ~240 МБ или CPU 0,5 с на абзац | Намного быстрее реального времени | типично свободные веса Silero (проверить карточку) | Дефолт, пока нет референса / GPU. |

**Рекомендация v1:**

1. Всегда иметь **лёгкий fallback**: Silero v5_ru или Piper ru — чтобы ассистент говорил без GPU и без пользовательского референса.
2. Опциональный режим «свой тембр»: по умолчанию **XTTS-v2** или **F5-TTS_RUSSIAN** (выбор по лицензии репозитория и наличию GPU). Референс и любые дообученные веса — только `VA_DATA_DIR` / `VA_VOICE_REF`.
3. RVC — вторая очередь, если пользователь принесёт готовую локальную модель.
4. Загрузка клонирующего движка — при первом `speak` в режиме clone, выгрузка по idle-timeout вместе с voice-heavy. В простое его быть не должно.
5. Не тащить Qwen3-TTS 1.7B как обязательный путь (как и у Capri HD — слишком тяжело).

Замеры, на которые опираемся: [DEV, ноябрь 2026, русский абзац, RTX 3070](https://dev.to/oleg_che_e5f5713b4bf33876/i-built-a-windows-app-that-runs-silero-xtts-v2-and-f5-tts-locally-sizes-speeds-and-the-gotchas-2a05); карточки F5-TTS_RUSSIAN; обзоры Piper / XTTS / RVC (см. §12).

---
## 3. Актуальные платформы: MCP и облачные мозги

### 3.1. Официальные MCP SDK

**Python (модули-серверы):** официальный пакет [`mcp`](https://github.com/modelcontextprotocol/python-sdk), документация [py.sdk.modelcontextprotocol.io](https://py.sdk.modelcontextprotocol.io/). Python 3.11+. Установка: `uv add "mcp[cli]"` / `pip install "mcp[cli]"`. Транспорты: **stdio**, **Streamable HTTP**, устаревший SSE. Сервер: `MCPServer` + декораторы `@mcp.tool()` / `@mcp.resource()`.

**C# / .NET (хост-клиент):** официальный SDK [modelcontextprotocol/csharp-sdk](https://github.com/modelcontextprotocol/csharp-sdk), доки [csharp.sdk.modelcontextprotocol.io](https://csharp.sdk.modelcontextprotocol.io/), NuGet:

| Пакет | Зачем нам |
| --- | --- |
| `ModelContextProtocol` | основной: клиент + hosting/DI. С него начинать. |
| `ModelContextProtocol.Core` | только низкоуровневый клиент, минимум зависимостей (если хотим ещё легче хост). |
| `ModelContextProtocol.AspNetCore` | HTTP-сервер на ASP.NET — **хосту v1 не нужен**. |

Клиент к локальному модулю:

```csharp
var transport = new StdioClientTransport(new StdioClientTransportOptions
{
    Name = "voice",
    Command = ".../modules/voice/start",
    Arguments = ["--mcp"],
});
var client = await McpClient.CreateAsync(transport);
```

К HTTP (отладка / будущие удалённые модули): `HttpClientTransport` + `HttpTransportMode.StreamableHttp`.

**Несколько модулей:** один `McpClient` на сервер, словарь в супервизоре (`voice-wake`, `voice-heavy`, `personality`, `brain`, `memory`). Протокол серверно-агностичен: Python-серверы для C#-клиента — штатный сценарий.

### 3.2. Транспорт: stdio vs Streamable HTTP

Спецификация ([2025-11-25 Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)): два стандартных транспорта — **stdio** и **Streamable HTTP**. «Clients SHOULD support stdio whenever possible».

**Решение v1: stdio по умолчанию** для всех локальных модулей.

- Хост и так является супервизором процесса: stdio естественно стыкуется с spawn/kill.
- Нет открытого HTTP-порта, нет DNS-rebinding, нет лишнего стека.
- Streamable HTTP — опциональный флажок для отладки Inspector'ом (`mcp dev`); только `127.0.0.1`, проверка `Origin`/`Host`.

Сообщения MCP — JSON-RPC UTF-8, **разделённые символом новой строки и без встроенных `\n`**. Это важно для решения по аудио (§5.5).

### 3.3. Облачные провайдеры мозгов

Все три умеют **OpenAI-compatible Chat Completions** (`POST .../chat/completions`, `messages`, `stream`, часто `tools`). Модуль Мозгов держит один адаптер и три клиента.

#### NVIDIA (build.nvidia.com / NIM API)

- Ключ: аккаунт NVIDIA Developer Program на [build.nvidia.com](https://build.nvidia.com), «Generate API Key».
- Base URL: `https://integrate.api.nvidia.com/v1` (официальный каталог: [docs.api.nvidia.com NIM LLM APIs](https://docs.api.nvidia.com/nim/reference/llm-apis)).
- Формат: OpenAI-compatible, `Authorization: Bearer $NVIDIA_API_KEY`, model id вида `nvidia/nemotron-3.5-lightning-30b-a3b` или `z-ai/glm-5.3-flash` (актуальные id брать из каталога, они меняются).
- Лимиты: официальный [NIM FAQ](https://forums.developer.nvidia.com/t/nvidia-nim-faq/300317) **не публикует фиксированные числа** — «rate of requests will vary per model… check your account at the top right of build.nvidia.com». В сообществе и обзорах на ноябрь 2026 часто фигурируют **до ~40 RPM**; ряд трекеров также указывает 10 000 запросов/день — **это не твёрдая цитата NVIDIA, закладываться только на dashboard**.
- Юридически: trial / prototyping, **не production** (NVIDIA API Trial Terms). Промпты на бесплатном доступе могут использоваться для улучшения продуктов NVIDIA.
- Риск для пользователя в РФ: доступ к NVIDIA API из ряда стран ограничивают; **нужно проверить с реальной сетью/ключом**. Это пункт открытых вопросов.

#### Gemini API

- Ключ: [Google AI Studio](https://aistudio.google.com).
- Нативный API: `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`.
- OpenAI-совместимый: base URL `https://generativelanguage.googleapis.com/v1beta/openai/` ([документация](https://ai.google.dev/gemini-api/docs/openai)).
- Free tier существует: для моделей вроде `gemini-3.8-flash` вход/выход на Free — «Free of charge» ([страница модели](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash), [pricing](https://ai.google.dev/gemini-api/docs/pricing)). Ряд frontier-моделей (Gemini 4 Carbon/Argon и т.п.) на Free **недоступны**.
- Лимиты RPM/TPM/RPD **больше не публикуются общей таблицей** в docs: они per-project, смотреть в AI Studio ([rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)). Сутки сбрасываются в полночь Pacific. На Free контент «used to improve our products».
- Рекомендация v1 по умолчанию: Flash-класс (`gemini-3.8-flash` или актуальный Flash-Lite), не Pro/Carbon.

#### OpenRouter

- Base URL: `https://openrouter.ai/api/v1` ([API overview](https://openrouter.ai/docs/api-reference/overview)).
- Формат: OpenAI Chat Completions + опционально Responses API; заголовки `Authorization: Bearer` и желательно `HTTP-Referer` / `X-Title`.
- Бесплатные модели: id с суффиксом `:free`. Официально на [странице тарифов](https://openrouter.ai/pricing) (ноябрь 2026): **20 RPM и 50 запросов/сутки** на free-модели; после покупки кредитов на **$10** — **1000 запросов/сутки**. Неудачные попытки считаются в дневной лимит; отрицательный баланс блокирует и free (HTTP 402). Лимиты на аккаунт, а не на ключ ([limits](https://openrouter.ai/docs/api-reference/limits)).
- Проверка квоты: `GET https://openrouter.ai/api/v1/key` → `free_model_daily_requests`.
- Можно использовать роутер `openrouter/free`.

#### Роутинг и фолбэк (модуль Мозгов)

Порядок по умолчанию (настраивается в Mainframe): **NVIDIA → Gemini → OpenRouter**. Переключение при 429 / 402 / 5xx / таймауте / «model not found». Короткий circuit-breaker (не долбить упавший провайдер каждые 200 мс). Стриминг токенов — через MCP-нотификации на хост. Учёт лимитов: подсказка в UI, когда провайдер исчерпан (как Capri «говорит простыми словами»).

---

## 4. Структура монорепо

Репозиторий будет на GitHub как монорепо. Имя — **`Oxifide-Assistant`** (`github.com/madqurasdev-ops/Oxifide-Assistant`, публичный). Локальная рабочая копия сейчас: `/workspace/voice-assistant`.

```
Oxifide-Assistant/
  .github/workflows/ci.yml   сборка хоста + линт/тесты Python-модулей
  .gitignore
  .env.example               только имена переменных, без значений
  docs/                      ARCHITECTURE.md, PLAN.md
  host/                      Avalonia (MCP-клиент + супервизор + UI)
  modules/
    voice/                   MCP-сервер Голоса; процессы wake / heavy
    personality/             MCP-сервер Личности (дефолт: Артём)
    brain/                   MCP-сервер Мозгов (NVIDIA / Gemini / OpenRouter)
    memory/                  MCP-сервер Памяти (вектор + суммаризация)
  shared/contracts/          JSON Schema MCP-контрактов
  tools/                     модели (публичные, с SHA), ram-budget, lint
```

Пользовательские данные и секреты живут **вне** этого дерева (или в игнорируемых каталогах), например `VA_DATA_DIR` = `~/.local/share/voice-assistant/` (Linux) / `%LOCALAPPDATA%\voice-assistant\` (Windows): `voices/`, `memory.sqlite`, логи. Не коммитить.

Правила:

- Модуль не импортирует код другого модуля и не ходит в его процесс напрямую. Только хост вызывает MCP-tools.
- Общие типы — только в `shared/contracts` (схемы), плюс тонкие codegen/обвязки при необходимости. Никакой общей «бог-библиотеки».
- Каждый модуль имеет свой манифест (`manifest.json`: команда запуска, idle-timeout, always-on или нет, health tool).
- Секреты и голосовые материалы пользователя — см. §4.3–4.4. Хост читает их локально и передаёт модулям через env / путь в конфиге при старте процесса.

### 4.1. Где живёт память: отдельный модуль

**Решение v1: `modules/memory` — отдельный процесс, не часть Мозгов и не часть Личности.**

Обоснование:

1. Памятью пользуются и Личность (стиль + факты о пользователе), и Мозги (RAG-контекст), и UI (редактор заметок в духе Mainframe). Если память спрятать в Мозги, хост не сможет показать/править её, не поднимая облачный роутер, и Личность получит скрытую связку.
2. Суммаризация и переиндексация — фоновые, относительно тяжёлые (нужен эмбеддер, иногда вызов LLM). Их нельзя привязывать к lifetime облачного клиента.
3. Векторный индекс должен переживать падение/замену провайдера и рестарт Мозгов.
4. В простое память **выгружается** вместе с эмбеддером; на диске остаётся sqlite-файл. Это помогает удержать 200 МБ. Хост поднимает память на реплику (параллельно с Личностью и Мозгами).
5. Цена — лишний процесс и один hop. Для v1 hop дешёвый (localhost stdio), а независимость важнее.

Личность остаётся тонкой: system prompt, тон, имя, границы, «кто я». Она *читает* память через хост (хост сам вызывает `memory.search` / `memory.get_profile` и кладёт результат в запрос к Личности и Мозгам). Модули друг друга не вызывают.

---

### 4.2. Git и `.gitignore`

Минимум, что репозиторий обязан игнорировать (уже заложено и расширено в корневом `.gitignore`):

- виртуальные окружения, `__pycache__`, `bin/`, `obj/`, IDE-файлы;
- **секреты:** `.env`, `.env.*` (исключение: `.env.example`), `*.usersecrets`, каталоги вроде `.local-secrets/`;
- **данные рантайма:** `data/`, `*.sqlite3`, `*.db`, логи;
- **модели и голос пользователя:** `models/`, `voices/`, `voice-packs/`, `reference-audio/`, чекпоинты `*.pth`, `*.ckpt`, `*.safetensors` в этих каталогах;
- любые wav/mp3 референса, датасеты fine-tune.

Публичные *движки* (sherpa-onnx, список URL+SHA для Parakeet/Kokoro/KWS) можно качать скриптом в игнорируемый `models/` или в `VA_DATA_DIR`. В git — только скрипт и контрольные суммы, не веса пользователя и не игровые дорожки.

### 4.3. Где хранить секреты

API-ключи **NVIDIA**, **Gemini**, **OpenRouter**:

- ни в исходниках, ни в CI-логах, ни в MCP resources, ни в скриншотах Issues;
- локально: файл `.env` (gitignore) по образцу `.env.example`, либо секретница ОС (DPAPI / Windows Credential Manager, libsecret, Keychain — выбрать с целевой ОС);
- хост подставляет `NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` в окружение процесса `modules/brain` при spawn;
- в GitHub Actions для публичных PR ключи не нужны. Если позже появятся опциональные живые integration-тесты — только `GitHub Actions secrets` / Environments, не файлы в репо, и не на форках с `pull_request` извне.

Путь к голосовому референсу и клонирующим весам — не секрет в том же смысле, но это IP-материал пользователя: только локальный конфиг (`VOICE_CONFIG`, `VA_VOICE_REF`, `VA_DATA_DIR`).

### 4.4. CI (GitHub Actions)

Скелет: `.github/workflows/ci.yml`. Два джоба на `push` и `pull_request` в основную ветку:

1. **host** (Ubuntu, опционально matrix под Windows позже): `actions/setup-dotnet` (.NET 8 или 9, как зафиксирует P1), `dotnet restore && dotnet build && dotnet test` для проекта(ов) в `host/`. Пока `.csproj` нет — шаг должен корректно skip, а не краснеть (условие «файл существует»).
2. **python-modules**: matrix по `modules/voice`, `modules/personality`, `modules/brain`, `modules/memory`. Python 3.12, установка из `pyproject.toml`, `ruff check` (или эквивалент) и `pytest`. Модуль без тестов / без pyproject — skip с пометкой, не падение всей матрицы, пока скелет не заполнен.

Кэшировать NuGet и pip/uv. Не скачивать тяжёлые STT/TTS-модели в CI v1 (тесты на фикстурах и моках). Никаких `.env` в workflow.

---

## 5. Роль хоста

Хост — единственный долгоживущий GUI-процесс:

1. **UI (Mainframe-like):** секции Мозги, Голос, Память, Личность, журнал диалога, статус модулей, ввод текста, кнопки «говорить / стоп / микрофон». Без аватара.
2. **MCP-клиент** ко всем модулям.
3. **Супервизор процессов:** запуск, health-check, idle-timeout, перезапуск, учёт RSS.

### 5.1. Какие процессы всегда живы

| Процесс | В простое | Комментарий |
| --- | --- | --- |
| `host` (Avalonia) | да | цель: 60–90 МБ |
| `modules/voice` **wake** (лёгкий) | да, если wake включён | цель: 40–80 МБ; только KWS + захват микрофона |
| `modules/voice` **heavy** (STT+TTS) | нет | старт по wake или по кнопке «говорить» |
| `modules/personality` | нет | старт на реплику |
| `modules/memory` | нет | старт на реплику (поиск + запись после ответа) |
| `modules/brain` | нет | старт на реплику |

Если пользователь выключил «слушать wake-word», в простое остаётся только хост (ещё легче).

**Как уложиться в 200 МБ:** тяжёлый Parakeet (~1 ГБ) и Kokoro (~0,3–0,5 ГБ) **запрещено** держать резидентно. Wake — отдельный бинарь/entrypoint, без загрузки STT/TTS и без интерпретатора полного ML-стека, если получится (предпочтительно Rust или тонкая обвязка sherpa-onnx). Python допустим для wake только если измеренный RSS стабильно < 80 МБ.

### 5.2. Жизненный цикл

- **Старт по требованию.** Событие: `notifications/voice/wake`, хоткей, кнопка, текстовый ввод. Хост параллельно поднимает `voice-heavy` (если ещё не поднят), `memory`, `personality`, `brain`.
- **Idle-timeout.** Предложение по умолчанию: 45 с после конца TTS / последнего ввода. Сначала убиваются brain и personality, затем voice-heavy, затем memory (можно +15 с, чтобы дописать эмбеддинги). Таймауты — в манифесте, настраиваются.
- **Health-check.** Пока процесс жив: раз в 5–10 с MCP `ping` (если есть в SDK) или вызов `health`. Три провала подряд — kill + restart. stderr модуля пишется в лог хоста.
- **Перезапуск.** Экспоненциальный backoff (1 с, 2 с, 4 с, потолок 30 с), лимит 3 рестарта за 5 минут, дальше — ошибка в UI, wake при этом стараемся не трогать.
- **Останов приложения.** Сначала стоп TTS/микрофона, затем корректный shutdown MCP (закрыть stdin, подождать, затем kill process tree — как требует stdio-транспорт).

### 5.3. Оркестрация диалога

Хост — единственный режиссёр. Модули не вызывают друг друга. Псевдопоследовательность — в §6.

---

## 6. Поток данных одного диалога

```
[микрофон]
    → voice-wake (всегда)
    → notification wake
[хост]
    → поднимает voice-heavy, memory, personality, brain
    → voice.start_listen  (или heavy уже слушает «хвост» после wake, 20 с как у Capri)
    → VAD / end-of-utterance
    → voice.transcribe  + notifications partial_transcript
    → final transcript в UI
    → параллельно:
         memory.search(query=transcript, k=…)
         memory.get_profile()
         personality.compose(user_text, memories, profile)
    → brain.complete(messages, system=persona, tools=…)
         ↔ при 429/ошибке — следующий провайдер
         → notifications token/delta в UI (можно начинать TTS по предложениям)
    → voice.speak(text)  (стрим чанков, если TTS умеет)
    → memory.ingest(turn) + отложенная суммаризация
    → idle-таймер, выгрузка тяжёлых процессов
```

Текстовый ввод пропускает wake/STT, дальше тот же путь. Стоп (Esc / кнопка) отменяет listen и speak, прерывает стрим Мозгов.

---

## 7. MCP-контракты модулей

Версия контракта: `1.0`. Имена tools — стабильные; схемы лежат в `shared/contracts/`. Ниже — кратко (полные JSON Schema — в файлах контрактов).

Общий tool всех модулей:

- `health` → `{ "ok": boolean, "version": string, "rss_bytes": number, "detail": string }`

### 7.1. Голос (`modules/voice`)

Фактически два MCP-сервера (два процесса) с одним контрактом, разным subset:

**voice-wake (always-on)**

Tools:

- `wake.set_enabled` `{ enabled: boolean }`
- `wake.set_phrase` `{ phrase: string }` — если движок поддерживает (openWakeWord); для Zipformer KWS фраза задаётся при сборке/конфиге модели
- `wake.status` → `{ enabled, listening, engine, phrase }`

Notifications:

- `notifications/voice/wake` `{ "ts": iso8600, "phrase": string, "score": number }`
- `notifications/voice/error` `{ "code": string, "message": string }`

**voice-heavy (on demand)**

Tools:

- `listen.start` `{ "timeout_ms": number, "language": "auto"|"ru"|"en"|…, "followup": boolean }` — followup: слушать без wake (окно после wake, напр. 20 с)
- `listen.stop` `{}`
- `transcribe` `{ "utterance_id": string }` — если аудиобуфер уже на стороне модуля; **не** принимает raw PCM
- `speak` `{ "text": string, "voice": string, "speed": number, "interrupt": boolean }`
- `speak.stop` `{}`
- `voice.list` `{}` → список локальных голосов
- `models.status` → какие пакеты скачаны (Parakeet EN/Ultra, Kokoro, KWS)

Notifications:

- `notifications/voice/vad` `{ "state": "speech"|"silence", "utterance_id": string }`
- `notifications/voice/partial_transcript` `{ "utterance_id", "text", "language" }`
- `notifications/voice/final_transcript` `{ "utterance_id", "text", "language", "confidence" }`
- `notifications/voice/tts_audio_start` / `tts_audio_end` `{ "utterance_id" }` (сам PCM на хост не идёт)
- `notifications/voice/tts_viseme` — опционально, на будущее; в v1 можно не реализовывать

Resources:

- `voice://status` — сводка
- `voice://models` — установленные модели
- `voice://last-utterance/{id}` — путь к wav **на диске** (отладка), не байты в JSON

### 7.2. Личность (`modules/personality`)

Tools:

- `persona.get` `{}` → `{ "name", "style", "system_prompt", "rules": string[] }`
- `persona.set` `{ "name?", "style?", "system_prompt?", "rules?" }` — пользовательский override
- `persona.compose` `{ "user_text": string, "profile": object, "memories": MemoryHit[], "locale": string }` → `{ "system": string, "style_hints": string, "safety_prefix": string }`
- `persona.reset` `{}` — вернуть дефолт (как Capri «Reset to default»)

Resources:

- `persona://current` — текущий markdown/текст личности (редактируемый в UI)

Notifications: `notifications/personality/changed`

### 7.3. Мозги (`modules/brain`)

Tools:

- `complete` `{ "messages": ChatMessage[], "system": string, "stream": boolean, "max_tokens": number, "tools?": ToolDef[], "preferred_provider?": "nvidia"|"gemini"|"openrouter"|"auto" }` → итоговый `{ "text", "provider", "model", "usage", "finish_reason" }` (при `stream=true` текст также идёт нотификациями)
- `complete.cancel` `{ "request_id": string }`
- `providers.status` `{}` → ключи заданы (без секретов), лимиты если известны, last_error, circuit state
- `providers.set_order` `{ "order": string[] }`
- `models.list` `{ "provider?": string }`

Notifications:

- `notifications/brain/delta` `{ "request_id", "text" }`
- `notifications/brain/provider_fallback` `{ "from", "to", "reason" }`
- `notifications/brain/done` `{ "request_id", "text", "provider", "model", "usage" }`
- `notifications/brain/error` `{ "request_id", "code", "message", "retryable" }`

Resources:

- `brain://providers` — публичный статус
- `brain://limits` — квоты, если провайдер их отдаёт (например OpenRouter `/api/v1/key`)

### 7.4. Память (`modules/memory`)

Tools:

- `search` `{ "query": string, "k": number, "kinds?": ["profile"|"episode"|"summary"] }` → `{ "hits": [{ "id", "kind", "text", "score", "ts" }] }`
- `get_profile` `{}` → структурированные факты о пользователе + «заметки» (аналог me.md)
- `ingest` `{ "role": "user"|"assistant"|"system", "text": string, "ts": string, "session_id": string }`
- `remember` `{ "text": string, "kind": "profile"|"episode" }` — явное «запомни, что…»
- `forget` `{ "id": string }`
- `summarize_now` `{ "session_id?": string }` — форсировать суммаризацию (обычно вызывает Мозги *через хост*: память возвращает «нужен LLM-вызов», либо хост после диалога сам кормит `brain.complete` и пишет итог `memory.upsert_summary`). **В v1 суммаризация оркестрируется хостом**, чтобы модули не вызывали друг друга.
- `upsert_summary` `{ "session_id", "text", "covers_from", "covers_to" }`
- `export_notes` / чтение ресурса для UI-редактора

Resources:

- `memory://profile` — редактируемые заметки (markdown)
- `memory://sessions/{id}` — сырой лог сессии

Notifications: `notifications/memory/changed` `{ "op": "ingest"|"forget"|"summary" }`

### 7.5. Как передавать аудио: MCP или отдельный канал

**Решение: сырое аудио не гоняется через MCP.**

Обоснование:

- MCP поверх stdio — JSON-RPC, UTF-8, одно сообщение = одна строка без встроенных `\n`. Непрерывный PCM (16 кГц s16le ≈ 32 КБ/с) в base64 раздувается на ~33%, дробит stdio, мешает control-сообщениям и создаёт копирования в управляемом рантайме.
- Wake должен работать при мёртвом хосте-оркестраторе тяжёлых модулей: микрофон логично держать **внутри голосового модуля**.
- Хосту для UI достаточно текста, статусов и (опционально) пути к файлу записи.

Схема канала:

1. **Микрофон принадлежит voice-wake.** После wake wake-процесс либо (а) продолжает писать PCM в локальный Unix domain socket / named pipe, который подхватывает только что поднятый voice-heavy, либо (б) heavy открывает тот же capture device (хуже: разрыв и конфликт устройства). Предпочтительно **(а)**: короткий кольцевой буфер 2–3 с «до wake», чтобы не обрезать первую фразу.
2. **Динамик принадлежит voice-heavy.** Playback локально; хост получает только start/end.
3. **MCP** — исключительно команды и события (текст, статусы, ошибки).
4. Для отладки — wav на диск + resource с путём.

Кастомный транспорт MCP «для PCM» в v1 не вводим: это усложнит официальные SDK и Inspector.

---

## 8. Бюджет RAM

Целевой простой (wake включён): **< 200 МБ RSS суммарно**.

| Процесс | Простой | Под нагрузкой (одна реплика) | Примечание |
| --- | --- | --- | --- |
| host (Avalonia) | 60–90 МБ | 80–120 МБ | без тяжёлых изображений |
| voice-wake | 40–80 МБ | 40–80 МБ | Zipformer 3.3M / openWakeWord |
| voice-heavy | 0 (выгружен) | 1,2–1,8 ГБ без клона; **~3–4+ ГБ RAM и ~2 ГБ VRAM** с XTTS/F5 | Parakeet ~1,2 ГБ + лёгкий TTS (Kokoro/Piper/Silero) либо клонирующий стек вместо лёгкого TTS; не грузить оба TTS сразу; GPU только на время `speak` |
| personality | 0 | 40–70 МБ | Python MCP, без моделей |
| memory | 0 | 120–250 МБ | Python + эмбеддер; после ingest эмбеддер можно выгрузить |
| brain | 0 | 50–90 МБ | HTTP-клиент, без локальной LLM |
| **Итого** | **~100–170 МБ** | **~1,6–2,4 ГБ** без клона; **~3,5–5 ГБ + GPU** с XTTS/F5 | пик допустим; бюджет ТЗ — про простой |

Оптимизации под нагрузкой (желательно уже в v1, если измерения не влезут в разумный пик):

- грузить Kokoro *после* первого предложения LLM, выгружать Parakeet, если follow-up окно закрыто;
- не держать memory-эмбеддер, если профиль уже в кэше и новых ingest нет;
- не поднимать personality отдельно, если compose можно сделать за < 20 МБ — но отдельный процесс оставляем ради изоляции (пересмотр только по замерам).

Замер RSS — обязательный критерий готовности интеграционного поручения (`tools/ram-budget`).

---

## 9. Где точечно уместен Rust

Не «переписать всё», а горячие места с жёстким бюджетом памяти и низкой задержкой:

1. **voice-wake (приоритет v1):** захват микрофона + sherpa-onnx KWS (или openWakeWord ONNX). Без CPython в резидентном процессе — главный шанс удержать простой < 200 МБ.
2. **Аудиомост wake → STT:** кольцевой буфер и Unix socket / named pipe, без лишних копий.
3. Позже (не блокер v1): resampler / VAD (Silero в ONNX), тонкая обвязка sqlite-vec.

Не тащим в Rust в v1: Avalonia-UI, роутинг облачных API, суммаризацию, MCP-серверы Личности/Мозгов/Памяти (официальный Python SDK здесь выгоднее). STT/TTS оставляем за sherpa-onnx (C API), обёртка может быть Python в *on-demand* процессе, где гигабайт на Parakeet и так доминирует.

---

## 10. Стек по папкам (для кодеров)

- `host/`: .NET 8/9, Avalonia, пакет `ModelContextProtocol`.
- `modules/voice`: Rust-бинарь `voice-wake`; Python MCP-сервер `voice-heavy` (sherpa-onnx, Parakeet; TTS: Silero/Piper fallback + опционально XTTS-v2 или F5-TTS_RUSSIAN по локальному референсу).
- `modules/personality`, `modules/brain`, `modules/memory`: Python 3.11+, официальный `mcp`, stdio. Дефолт личности: Артём (`defaults/artem.md`).
- `modules/memory`: sqlite-vec + multilingual embeddings.
- `shared/contracts`: JSON Schema, semver контракта.
- `tools/`: загрузка моделей (с SHA-256, как у Capri), скрипт замера RSS, форматирование.

---

## 11. Открытые вопросы к пользователю

Без ответов можно собирать каркас, но нельзя заморозить модели и UX.

1. **Целевые ОС v1?** Только Windows, только Linux, или Windows+Linux сразу? (macOS в v1?) От этого зависят захват микрофона, named pipe vs Unix socket, хранение ключей, упаковка sherpa-onnx.
2. **Язык распознавания и ответа по умолчанию?** С учётом Артёма логичен **русский** (Parakeet Ultra содержит `ru`). Нужен ли параллельно английский?
3. **Фраза wake-word?** Своя (тогда, скорее, openWakeWord и датасет) или временная техническая на Zipformer KWS с заранее выбранной фразой?
4. **Оффлайн-мозги в v1?** ТЗ говорит «Мозги (облако)». Подтверждаем: без локальной LLM в первой версии, при отсутствии сети — честный отказ + возможность текстового черновика?
5. **Порядок провайдеров по умолчанию и какие ключи уже есть?** NVIDIA с территории РФ / ряда сетей может быть недоступен — нужно подтвердить.
6. **Личность.** Зафиксировано: Артём, тон в духе Metro / Last Light, без аватара на экране. Осталось уточнить: речь в первую очередь **по-русски** (голос Плахова как ориентир) или нужен и английский (Parson)? На «ты» по умолчанию?
7. **Лицензия репозитория `Oxifide-Assistant`?** Код репо — MIT (см. `LICENSE`); вопрос остаётся для моделей/весов. Это критично для TTS: XTTS-v2 (CPML) и F5-TTS (CC-BY-NC) — **некоммерческие**. Если репо/продукт предполагают коммерцию, дефолтный клон нельзя строить на них (тогда Piper + опциональный RVC на пользовательской модели, или иной Apache/MIT-движок).
8. **GitHub:** `madqurasdev-ops/Oxifide-Assistant`, публичный; открыто — кто ревьюит контракты и CI?
9. **Пиковый RAM / GPU:** подтверждаем, что 200 МБ — только простой; без клона пик ~1,5–2,5 ГБ; **с клонированием ~3–5 ГБ RAM и NVIDIA GPU (~2 ГБ VRAM, лучше 6+)**? Есть ли у целевой машины дискретная NVIDIA? Если нет — в v1 только Silero/Piper, клон откладываем.
10. **Нужен ли системный трей / автозапуск / глобальные хоткеи в v1,** и какие именно?
11. **Политика данных:** облачные free-тиры (NVIDIA, Gemini Free) могут использовать промпты для улучшения своих продуктов. Ок для v1? Нужен явный тоггл «не отправлять в провайдеров, которые учатся на данных»?
12. **Минимальное железо v1** (RAM машины, диск: уши Parakeet ~0,5 ГБ + клон XTTS/F5 ещё ~2–4 ГБ + PyTorch)?
13. **Откуда легальный референс голоса?** Подтверждаем: проект не принимает и не хранит рипы из игры; пользователь сам кладёт файлы в игнорируемый каталог. Какой движок клона предпочесть, если GPU есть: XTTS-v2 или F5-TTS_RUSSIAN?

---

## 12. Источники

Capri:

- https://github.com/lachydotmcg/capri-desktop (README, исходники `app/Ears.cs`, `app/Voice.cs`, `app/MemoryBook.cs`, `app/Mainframe.cs`)
- https://capriai.app/setup/ , https://capriai.app/help/
- https://capridesktop.com/ , https://capridesktop.com/features/

Модели и RAM:

- https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2
- https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3
- https://github.com/k2-fsa/sherpa-onnx
- https://github.com/k2-fsa/sherpa-onnx/issues/2626 (RAM Parakeet int8)
- https://github.com/dscripka/openWakeWord

MCP:

- https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
- https://github.com/modelcontextprotocol/python-sdk — https://py.sdk.modelcontextprotocol.io/
- https://github.com/modelcontextprotocol/csharp-sdk — https://csharp.sdk.modelcontextprotocol.io/concepts/getting-started.html

Провайдеры:

- https://docs.api.nvidia.com/nim/reference/llm-apis
- https://forums.developer.nvidia.com/t/nvidia-nim-faq/300317
- https://integrate.api.nvidia.com/v1 (base URL)
- https://ai.google.dev/gemini-api/docs/openai
- https://ai.google.dev/gemini-api/docs/pricing
- https://ai.google.dev/gemini-api/docs/rate-limits
- https://openrouter.ai/docs/api-reference/overview
- https://openrouter.ai/docs/api-reference/limits
- https://openrouter.ai/pricing

Metro / состав озвучки (только справка, не ассеты):

- https://metro.fandom.com/ru/wiki/%D0%90%D0%BA%D1%82%D1%91%D1%80%D1%8B_%D0%BE%D0%B7%D0%B2%D1%83%D1%87%D0%B8%D0%B2%D0%B0%D0%BD%D0%B8%D1%8F_Metro:_Last_Light
- https://www.imdb.com/title/tt2134101/fullcredits/

Клонирование TTS (RAM / скорость / RU / лицензии):

- https://dev.to/oleg_che_e5f5713b4bf33876/i-built-a-windows-app-that-runs-silero-xtts-v2-and-f5-tts-locally-sizes-speeds-and-the-gotchas-2a05
- https://huggingface.co/Misha24-10/F5-TTS_RUSSIAN
- https://faun.dev/toolbox/piper-vs-xtts/
- https://quantacloud.net/guides/open-source-tts-models
- https://codesota.com/guides/tts-models
- https://nexgpu.net/en/models/rvc/

### 13. Заметка о уже лежащем в workspace коде

На 26.11.2026 (Europe/Moscow) в `/workspace/voice-assistant` параллельно появился черновой код `modules/brain`, `modules/personality` (внутри него уже есть `memory.py` / эмбеддинги), зачатки `modules/voice` и единый файл `shared/contracts/mcp-contracts.json` (tools вроде `chat`, `build_context`, `listen` — другие имена, чем в схемах §7). Отдельного `modules/memory` в том коде нет. Это **не отменяет** решения архитектуры (память — отдельный модуль; имена tools как в §7). Поручение P0 должно **согласовать** контракты с уже написанным, не затирая полезное: память вынести из Личности.

