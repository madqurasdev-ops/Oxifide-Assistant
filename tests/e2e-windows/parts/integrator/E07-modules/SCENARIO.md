# E07 — взаимодействие модулей

Скрипт: `E07-modules.ps1` (PowerShell 5.1). Результат: `<OutDir>\E07-modules-result.json`. Контракт — `../README.md`.
Предусловия: пройден E01 (venv всех модулей, модели, собранный `host\publish\VoiceAssistant.Host.exe`), закрыт запущенный хост. Для music — Dotify
установлен и умеет играть. Время полного прогона: ~15–25 мин (E07.03 ждёт выгрузку по простою до ~6 мин; `-SkipIdleWait` убирает это ожидание).

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\E07-modules.ps1 -RepoRoot C:\Oxifide-Assistant
# без диалогов (только автошаги; E07.03/04/05/08 станут MANUAL/SKIP): добавьте -NonInteractive -SkipMusic -SkipIdleWait
```

Параметры: `-SkipMusic` (E07.06–08 SKIP) · `-SkipIdleWait` · `-HostExe` · `-UseRunningHost` · `-KillModule brain|voice|personality|memory` (по умолчанию brain) ·
`-KillDelaySec 2` · `-VoiceComponents stt` (можно `stt,tts`) · `-MinUnloadRecoveryPercent 30` · `-IdleMarginSec 30` · `-MusicBackend auto|dotyfi|smtc|keys|stub` ·
`-DotyfiAppIds dotify,dotyfi` · `-MusicWatchSeconds 75`.

Что есть в хосте (для понимания шагов): модули стартуют **по требованию** (`autostart=false` у всех), выгружаются супервизором по `idleTimeoutSeconds`
(voice 120 с, personality/brain 300 с, memory 315 с, music 120 с; проверка каждые `idleCheckIntervalSeconds`=5 с; voice не выгружается, пока включено
слово активации). Лог хоста: `%LOCALAPPDATA%\VoiceAssistant\logs\host-YYYYMMDD.log` (или `VA_DATA_DIR\logs`).

| id | вид | что делает скрипт / человек | ожидаемый результат | как диагностировать FAIL |
|---|---|---|---|---|
| **E07.01** | AUTO | Для каждого модуля из `host\modules.json` (+ `music`, если есть папка `modules\music`): `common\mcp_health.py` поднимает `.venv\Scripts\python.exe -m va_<m>` с временным `VA_DATA_DIR`, делает `initialize` → `tools/list` → `tools/call health`; сверяет со `shared\contracts\<m>.json` | `health.ok=true`; `serverInfo.name = va-<m>`; все tools со `status: implemented` из контракта есть в `tools/list`; старт ≤ 30 с; RSS модуля записан (`metrics.<m>_rss_mb`) | `e0701-<m>.json` (`error`, `stderr_tail`); нет venv → `setup.ps1`; нет tools → расхождение контракта и кода |
| **E07.02** | AUTO | Один MCP-сеанс с `voice` без хоста: RSS → `models.status` → `models.preload{components}` → RSS → `models.status` → `models.unload` → пауза 3 с → RSS → `models.status` (RSS — OS WorkingSet процесса) | после preload `loaded.<c>=true`, после unload `false`; если модель заняла ≥ 50 МБ, после unload вернулось ≥ 30 % (`-MinUnloadRecoveryPercent`); метрики `rss_start/loaded/unloaded_mb`, `delta_mb`, `recovered_percent` | `e0702-voice.json`: ошибка `preload` (нет модели/пакета) или память не вернулась (аллокатор держит — тогда смотрите `loaded` и решайте, порог ли это) |
| **E07.03** | AUTO + человек | Запускает хост; снимает базу (процессов `va_*` быть не должно, RAM хоста). Человек шлёт текстовое сообщение → скрипт ждёт появления модулей (≤ 90 с), через 20 с снимает RAM каждого модуля (сумма WorkingSet процессов с `-m va_<m>`). Затем (без `-SkipIdleWait`) ждёт до `max(idleTimeoutSeconds)+5+запас` с, фиксируя, через сколько секунд исчез каждый модуль | модули поднялись ≤ 30 с после сообщения; все исчезли ≤ `idle + 5 + 30` с; в логе хоста есть `stopping (idle > Ns)`; RAM модулей/хоста записаны. `-NonInteractive` → `MANUAL` (в хосте нет CLI-триггера диалога) | `e0703-host-log-excerpt.txt`; voice остаётся при включённом wake — это дизайн, выключите wake и повторите; «не выгрузился» — смотреть `KeepAlive`/`idleTimeoutSeconds` |
| **E07.04** | AUTO + человек | Модуль (по умолчанию `brain`) должен работать (иначе человек шлёт «привет»). Человек жмёт Enter и **сразу** отправляет длинный запрос; через `-KillDelaySec` скрипт делает `Stop-Process -Force` всем процессам этого модуля. Ждёт 25 с, читает новые строки лога хоста | хост жив; в логе ≤ 15 с: `[<m>] crashed: exit code …` и `[<m>] state=Crashed …`; есть строки `[pipeline] …` (фраза о сбое: по коду — «Мозги сейчас не отвечают: …»/«…не ответили вовремя») | `e0704-host-log-excerpt.txt`; нет `[pipeline]` → запрос закончился раньше убийства (повторить с более длинным запросом) либо склейка не логирует фразу |
| **E07.05** | MANUAL | Вопросы: (1) фраза о сбое прозвучала/появилась в чате и индикатор вернулся в Idle («Готова»/«Жду слово активации»)? (2) следующее сообщение получает обычный ответ (модуль поднялся заново)? | y / y. Состояние Idle в логе хоста не пишется — только визуально | ответ `n` + комментарий попадает в `detail` |
| **E07.06** | AUTO + человек | `smtc_sessions.py --list` (python venv music, PyWinRT). Если Dotify не найден — просит запустить Dotify и включить трек, ждёт до 90 с; при необходимости даёт выбрать app id из списка | в SMTC есть сессия, `SourceAppUserModelId` которой содержит `dotify`/`dotyfi`; **найденный app id записан в `detail` и `metrics.app_id`** + готовая строка `VA_MUSIC_DOTYFI_APP_IDS=…` для `.env` | `e0706-smtc-list.json`; Dotify не в списке → плеер не публикует SMTC (тогда backend `keys` без состояния) или app id другой |
| **E07.07** | AUTO (+ человек просит включить трек) | MCP-сеанс с `va_music` (`VA_MUSIC_BACKEND`, `VA_MUSIC_DOTYFI_APP_IDS` из параметров): `health` → `now_playing` → `play` (подготовка) → `now_playing` → `pause` → `now_playing` → `play` → `now_playing` | старт `playing`; после `pause` — `paused`; после `play` — `playing`; в `detail` backend, `health.candidates`, app. backend `keys` (состояние неизвестно) → `MANUAL` | `e0707-music.json`; `error.code=unavailable` — плеер не запущен/нет сессии; `not_supported` — backend не умеет |
| **E07.08** | AUTO + человек | Нужны: music в `host\modules.json`, Dotify играет, **модуль music уже запущен** (человек пишет «что сейчас играет?» — хост ставит паузу только если music `IsRunning`). `smtc_sessions.py --watch 75` пишет PlaybackStatus; человек шлёт запрос с длинным голосовым ответом; скрипт разбирает временную линию и лог хоста | `playing → paused` (во время озвучки) `→ playing` (после ответа); в логе нет `music duck skipped` / `music resume failed` | `e0708-smtc-watch.json`, `e0708-host-log-excerpt.txt`. «Не вставала на паузу» — music не запущен/не зарегистрирован или ответ не озвучивался; «не возобновилась» — `ResumeMusicAsync` |

## Известные ограничения (не баги скрипта)

* Нет текстового/CLI-триггера диалога и нет строки смены состояния (`Idle/Listening/Thinking/Speaking`) в логе хоста — поэтому E07.03/04/05/08
  требуют человека, а «возврат в Idle» проверяется глазами. Список просьб к склейке — в `../STATUS.md`.
* Пауза музыки в `AssistantPipeline` ставится только при запущенном процессе music (`DuckMusicAsync`: `IsRegistered && IsRunning`); music стартует по
  требованию (tool-вызов из Мозгов) — E07.08 учитывает это отдельным подготовительным шагом.
* Фраза при убитом модуле по коду нейтральная (`UserFacingErrors`), «в характере Артёма» она не гарантируется — в `E07.05` это спрашивается как
  наблюдение, а не как жёсткое требование.
* RAM модуля = сумма WorkingSet всех процессов с `-m va_<модуль>` (venv-лаунчер Windows и worker-процессы voice считаются вместе, ±несколько МБ).
