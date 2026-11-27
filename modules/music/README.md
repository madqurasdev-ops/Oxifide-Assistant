# Music (va-music)

MCP-сервер управления музыкой. Цель — плеер **DotyFi** (официальное написание — **Dotify**, https://dotify.fun),
с фолбэком на любую медиасессию Windows и на системные медиаклавиши. Контракт: `shared/contracts/music.json`.

## Tools
| Tool | Вход | Выход (кроме health — конверт `{ok, supported, backend, error?}`) |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail, backend, requested, capabilities[], candidates[{name, available, detail}]}` |
| `play` | `query?`, `uri?` | без аргументов — продолжить; `query`/`uri` — только у backend с `play_query`/`play_uri` |
| `pause` / `next` / `prev` | — | `{accepted, status, track?, app?}` (у `keys`: `{accepted, status:"unknown", sent, note?}`) |
| `search` | `query`, `limit=10` | `{tracks:[{title, artist, album, uri, duration_s}]}` |
| `now_playing` | — | `{status: playing\|paused\|stopped\|unknown, track\|null, position_s?, app?}` |

Если backend чего-то не умеет — **не ошибка MCP**, а `ok=false, supported=false,
error={code:"not_supported", message:"'search' не поддерживается backend 'dotyfi': …"}`. Так Личность может честно
сказать пользователю, что не так. `error.code="unavailable"` (retryable) — плеер не запущен / нет медиасессии;
`"timeout"` — WinRT не ответил за `VA_MUSIC_TIMEOUT_S`.

## Backends (`VA_MUSIC_BACKEND`)
| backend | Где | Что умеет | Как |
|---|---|---|---|
| `dotyfi` | Windows | play(resume)/pause/next/prev/now_playing **только для сессии Dotify** | SMTC-сессия, у которой `SourceAppUserModelId` содержит `VA_MUSIC_DOTYFI_APP_IDS` (по умолч. `dotify,dotyfi`) |
| `smtc` | Windows | то же для любой медиасессии (текущей или `VA_MUSIC_SMTC_APP`) | `GlobalSystemMediaTransportControlsSessionManager` через PyWinRT |
| `keys` | Windows | play/pause (одна клавиша-переключатель), next, prev; без состояния и названия трека | `keybd_event(VK_MEDIA_PLAY_PAUSE / NEXT / PREV)` |
| `stub` | везде | всё, включая search и play по запросу, на встроенной мини-библиотеке | in-memory, для тестов/CI/Linux |
| `auto` (по умолч.) | | Windows: `dotyfi → smtc → keys`; не-Windows: `stub` | перепроверяется **на каждом вызове** — запустили Dotify, и команды сразу идут ему |

`search` и `play(query)` у `dotyfi`/`smtc`/`keys` возвращают `not_supported`: у SMTC нет поиска, а публичного API
поиска у Dotify не найдено (см. ниже). Когда API подтвердится — реализовать в `backends/dotyfi.py`, MCP-поверхность не меняется.

Windows-зависимости (`winrt-runtime`, `winrt-Windows.Media.Control`, `winrt-Windows.Foundation[.Collections]`)
помечены `sys_platform == 'win32'` — на Linux модуль ставится и тестируется без них.

```bash
uv venv -p 3.11 .venv && uv pip install -p .venv/bin/python -e '.[dev]'   # Windows: .venv\Scripts\python.exe
.venv/bin/pytest -q
VA_MUSIC_BACKEND=stub python3 ../../scripts/smoke_mcp.py .venv/bin/python va_music health '{}' play '{"query":"кино"}' now_playing '{}'
```

Проверка на Windows вручную (нужен запущенный Dotify, который что-то играет):
`python ..\..\scripts\smoke_mcp.py .venv\Scripts\python.exe va_music health "{}" now_playing "{}" pause "{}" play "{}"`.
В `health.candidates` видно, нашёлся ли Dotify в SMTC и под каким app id; если app id другой — поправить `VA_MUSIC_DOTYFI_APP_IDS`.

## Разведка: что такое DotyFi (27.11.2026)
- «DotyFi»/«Dotyfi» — разговорное написание **Dotify** (вопрос «Dotyfi, вирус ли?» на otvet.mail.ru про тот же
  плеер из TikTok с установкой через Telegram: https://otvet.mail.ru/question/267894323).
  Сайт https://dotify.fun, FAQ https://dotify.fun/en/faq, канал https://t.me/nodotify (+ @devdotify, @chatdotify).
  Агрегатор: Яндекс Музыка, SoundCloud, Spotify, YouTube, VK, Apple Music и др.; Windows (.exe/.msi), macOS, Linux, Android, iOS.
  Закрытый исходный код; не путать с `HaoyangChen/Dotify` (учебное Android-приложение) и Python-библиотекой dotify.
- Десктоп — **Tauri 2** (Rust + WebView2 на Windows): так видно по Linux-пакету `dotify.fun/Dotify.deb` v2.4.1
  (статический разбор, не запускался) и по заголовкам `origin: http://tauri.localhost`, `Microsoft Edge WebView2`
  в неофициальной документации https://dotify-docs.vercel.app/ .
- **Публичного/документированного API управления плеером не найдено.**
  - В changelog 2.1.8 (11.01.2026, https://t.me/nodotify/351) есть строка «Добавлено локальное API для управления плеером»,
    но ни порта, ни эндпоинтов нигде не описано. В бинарнике 2.4.1 (Linux) локального HTTP-сервера управления
    не нашлось: есть только локальный прокси аудиопотока `127.0.0.1:<случайный порт>` (`/stream/...`) и socks-прокси
    sing-box `127.0.0.1:10808` — это не API управления. Возможно, API есть только в Windows-сборке или удалено — не проверено.
  - https://dotify-docs.vercel.app/ — неофициальное описание **облачного** API `api.dotify.fun` (JWT, чат, друзья,
    синхронизация, стрим), восстановленное по трафику. Плеером на ПК оно не управляет.
  - Discord RPC — есть, но только **публикует** текущий трек в Discord (крейт `discord-rich-presence`), управлять через него нельзя.
  - Deep link `dotify://` зарегистрирован, но в бинарнике видны только `dotify://oauth/...`; открытие файлов `.dotifyplaylist`/`.dotifypreset`.
  - Глобальные хоткеи (настраиваемые бинды в приложении), OBS-виджет «текущий трек» (`overlay.html`), трей, мини-плеер.
  - SMTC: явных упоминаний нет; WebView2 может отдавать медиасессию Windows сам — **на ПК пользователя не проверено**.
    Отсюда схема: `dotyfi` = SMTC с фильтром по Dotify, иначе `smtc`, иначе медиаклавиши.

## Регистрация в хосте (делается при склейке, в этой ветке не трогали)
1. `host/modules.json` — запись по образцу brain:
   `{"name":"music","displayName":"Музыка","workingDirectory":"../modules/music","command":".venv/bin/python",
   "commandWindows":".venv\\Scripts\\python.exe","args":["-m","va_music"],"idleTimeoutSeconds":120,
   "autostart":false,"restartOnCrash":true,"startupTimeoutSeconds":20}`. Модуль лёгкий (~70 МБ RSS на Linux), держать не нужно.
2. `host/src/VoiceAssistant.Core/Contracts/Contracts.cs` — константы `music`: `health, play, pause, next, prev, search, now_playing`.
3. `scripts/check_contracts.py` — добавить `music: va_music` в `PACKAGES` (после сведения контрактов — `shared/contracts/music.json`).
4. Установщик / `test_all.sh` / CI-матрица — venv на Python 3.11 для `modules/music`, `pip install -e .[dev]`, `pytest -q`.
5. Маршрутизация намерений: Мозги/Личность получают tools `music.*` как function-calling (или интент «включи/пауза/дальше/что играет»)
   → хост `ModuleManager.CallAsync("music", …)`; при `supported=false` озвучить `error.message`.
   Перед `voice.speak` по желанию звать `music.pause`, после — `music.play` (ducking), если `now_playing.status=="playing"`.
6. Env из `.env`: `VA_MUSIC_BACKEND`, `VA_MUSIC_DOTYFI_APP_IDS`, `VA_MUSIC_SMTC_APP`, `VA_MUSIC_TIMEOUT_S`.
