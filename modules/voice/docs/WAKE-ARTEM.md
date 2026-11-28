# Wake-word «Артём»

## Что выбрано для v1
**Vosk `vosk-model-small-ru-0.22` в режиме грамматики** — без обучения, работает сразу на русском.
Распознаватель (`KaldiRecognizer` + `SetWords`) получает грамматику `["артём", <~150 слов-заполнителей>, "[unk]"]`
(`src/va_voice/resources/wake_garbage_ru.txt`). Заполнители — частые и созвучные слова: без них Vosk «притягивает»
к единственному слову грамматики почти любую речь. Срабатывание = слово `артём` в результате с
`conf >= [wake].threshold` (по умолчанию 0.8). Хвост той же фразы («Артём, включи музыку») обрезается по `end`
слова и идёт в запись команды, поэтому команду можно говорить на одном дыхании.

| Движок | `[wake].engine` | extra | модель (вне репо) | порог по умолчанию |
|---|---|---|---|---|
| Vosk small-ru, грамматика (**по умолчанию**) | `vosk` | `.[wake]` | `download_wake_model.py vosk` (45 МБ zip) | 0.8 (conf слова) |
| sherpa-onnx KWS, zipformer small-ru int8 | `sherpa` | `.[wake-sherpa]` | `download_wake_model.py sherpa` | 0.25 (`keywords_threshold`) |
| openWakeWord | `openwakeword` | `.[wake-oww]` | имя/путь в `[wake].models` | 0.5 |

Env (из `.env` / настроек хоста): `VA_WAKE_ENGINE`, `VA_WAKE_MODEL` (путь или имя папки в `$VA_MODELS_DIR`),
`VA_MODELS_DIR`, `VA_VOICE_UTTERANCE_DIR`.

### Установка (Windows)
```powershell
cd modules\voice
uv venv .venv -p 3.11; uv pip install -p .venv -e ".[wake,vad,dev]"
.venv\Scripts\python.exe tools\download_wake_model.py vosk      # -> %LOCALAPPDATA%\VoiceAssistant\models\vosk-model-small-ru-0.22
# альтернатива полегче: tools\download_wake_model.py sherpa  +  VA_WAKE_ENGINE=sherpa
.venv\Scripts\python.exe -m va_voice.wake_server                # процесс voice-wake (stdio MCP)
```
Linux/dev: те же команды с `.venv/bin/python`; без микрофона — `VOICE_AUDIO_BACKEND=null` или `file:<wav 16 кГц mono>`.

## Процесс voice-wake
`python -m va_voice.wake_server` — отдельный лёгкий процесс: свой stdlib-MCP (без `mcp`/pydantic), без numpy/torch
для Vosk, один поток микрофона. Контракт: `voice.json`, `processes: ["voice-wake", …]`, tools с `process: voice-wake`.

| Tool | Вход | Выход |
|---|---|---|
| `health` | — | `{ok, version, rss_bytes, detail}` (`ok=false`, если движок в ошибке, напр. нет модели) |
| `wake.set_enabled` | `enabled` | `{enabled}` — `true` = (пере)взвести после срабатывания |
| `wake.set_phrase` | `phrase` (через запятую) | `{phrase, supported}` (openWakeWord: `supported=false`) |
| `wake.status` | — | `{enabled, listening, engine, phrase, state, threshold, model, model_loaded, detections, error, capture_followup}` |

Цикл: `listening` → «Артём» → `voice/wake {ts, phrase, score, utterance_id}` → запись команды (webrtc/energy VAD, до
`followup_timeout_s` на начало речи) → WAV `<VA_VOICE_UTTERANCE_DIR>/<utterance_id>.wav` →
`voice/vad {state: "silence", utterance_id, duration_s}` (`duration_s = 0` — ничего не сказали) → `paused`, пока хост не
вызовет `wake.set_enabled(true)` (one-shot: ответ ассистента через TTS не будит его самого; микрофон во время хода
держит один процесс). Хост распознаёт команду `voice.transcribe(utterance_id)` — основной процесс ищет id сначала в RAM,
потом в hand-off папке (`src/va_voice/utterances.py`; хранятся последние 8 файлов). Сырые PCM через MCP не идут.
Ошибки (нет модели/пакета, отвалился микрофон) — stderr + `wake.status.error` / `health.ok=false`:
`voice/error` в контракте v1.0 ещё `planned`, поэтому не шлётся.

### Что нужно Стыковщику (контракт не правил)
1. `shared/contracts/voice.json`: у `wake.set_enabled`, `wake.set_phrase`, `wake.status` — `"status": "implemented"`
   (схемы входа уже совпадают; тест `test_wake_tools_match_contract_voice_wake_process`). Расширения:
   - `wake.status.output.properties` += `state` (`off|listening|capturing|paused|error`), `threshold`, `model`,
     `model_loaded`, `detections`, `error`, `capture_followup` — все `"x-extension": true`;
   - `notifications/voice/wake.payload.properties` += `"utterance_id": {"type": "string", "x-extension": true}`;
   - `notifications/voice/vad`: `"process": "both"` (voice-wake шлёт `silence` с `utterance_id`, `duration_s`);
   - `transcribe.description`: «utterance_id — фраза из RAM основного процесса или записанная voice-wake».
   - по желанию `notifications/voice/error` → `implemented` (тогда voice-wake начнёт слать ошибки событием).
2. Реестр модулей сейчас = ровно модули контрактов (`check_module_registry`), а voice-wake — второй процесс модуля
   voice. Варианты: (а) разрешить в `host/modules.json` поле `"contract": "voice"` / `"process": "voice-wake"` и
   учесть его в `contractlib.check_module_registry` и генераторе (`ModuleNames.VoiceWake`, `VoiceWakeTools.*`);
   (б) отдельный контракт `voice-wake.json` с этими 4 tools. Запись для `host/modules.json`:
   ```jsonc
   {
     "name": "voice-wake",
     "displayName": "Голос: «Артём»",
     "workingDirectory": "../modules/voice",
     "command": ".venv/bin/python",
     "commandWindows": ".venv\\Scripts\\python.exe",
     "args": ["-m", "va_voice.wake_server"],
     "idleTimeoutSeconds": 60,
     "autostart": false,          // хост сам поднимает его при WakeWordEnabled=true и держит KeepAlive
     "restartOnCrash": true,
     "startupTimeoutSeconds": 20
   }
   ```
3. `scripts/setup_dev.sh`: `make_venv "$ROOT/modules/voice" 3.11 "$VOICE_EXTRAS"` → extras по умолчанию `dev,wake,vad`
   (vosk ~ 7 МБ wheel; модель качается отдельно). `scripts/test_all.sh` / CI-матрица `python-modules` — без изменений
   (новые тесты в `modules/voice/tests`, модель им не нужна; `vosk` не обязателен — тесты на фейковом движке).
   Для установщика: `tools\download_wake_model.py vosk` после создания venv.

## Замеры (box, Linux x86_64, Python 3.11; RSS через /proc, МиБ)
| Что | RSS | PSS |
|---|---|---|
| voice-wake, Vosk small-ru (модель загружена, слушает) | 211–213 | ~213 |
| voice-wake, sherpa-onnx zipformer small-ru int8 | ~131 | ~128 |
| sherpa-onnx KWS gigaspeech 3.3M (размер «настоящей» KWS-модели, англ.) | ~82 | — |
| va-voice (основной, `mcp`) пустой | ~72 | — |
| va-voice + Vosk в том же процессе (режим v1.0, `listen.start(followup=false)`) | ~258 | — |
| хост (Avalonia, .NET 8) в простое | 186–195 | 113–138 |
| **хост + voice-wake (Vosk)**, 60 с простоя, остальные модули выгружены | **~413** | **~353** |
| **хост + voice-wake (sherpa)**, то же | **~328** | **~267** |

Цель «простой < 200 МБ» в сумме не достигается: сам хост уже ~190 МБ RSS (~135 МБ PSS). Vosk «весит» из-за
HCLr.fst/Gr.fst графа (убрать Gr.fst нельзя — модель не грузится). Легче: `engine = "sherpa"` (−80 МБ), а в v2 —
собственная KWS-модель ~3 М параметров (~80 МБ процесс). CPU voice-wake в простое ~5 % одного ядра (Ryzen 5 5600X
будет меньше).

## Точность (синтетика Piper, 4 голоса ru: irina/denis/dmitri/ruslan; набор 2 — отложенный)
| Движок | набор 1: найдено / ложные | набор 2: найдено / ложные |
|---|---|---|
| Vosk, грамматика `["артём","[unk]"]` | 16/16, 23/32 | 16/16, 11–12/40 |
| **Vosk + заполнители (по умолчанию)** | — | **15/16, 2/40** («Это отличный аромат кофе») |
| Vosk без грамматики (свободная LM) | 7/16, 0/32 (медленно) | — |
| sherpa zipformer small-ru int8, th 0.25 | 12/16, 2/32 («Артемида») | 15/16, 1/40 |

Корпус приёмки `/workspace/test-logs/wav` (30 файлов Piper, 3 голоса; 11 «должен», 19 «не должен»), каждый файл — отдельный
процесс voice-wake (Vosk-распознаватель между файлами «помнит» прошлое: прогон подряд в одном процессе даёт другие цифры), потом
`transcribe(utterance_id)` на whisper base. Заполнители «отель, атем, арсений» + порог 0.8 (было 0.9): **11/11 «Артём…» найдено, 1/19
ложных** («артель», ruslan); до правки (заполнители без этих слов, порог 0.9): 10/11 (голый «Артём» ruslan, conf 0.876 — ниже порога)
и 3/19 ложных («артель» ×2, «отём»). При пороге 0.7 возвращается ложное на «артель» (dmitri). Подбор по тем же файлам, т.е. оценка
оптимистична: живой микрофон ещё не проверен. Лог: `/workspace/test-logs/e2e-wake-stt/`.

**Грамматика только `["артём","[unk]"]` (без заполнителей) для этого корпуса не годится:** 11/11, но 10/19 ложных («артист», «артемида»,
«атом», «артур», «артель», «отём» — Vosk отдаёт им conf = 1.0, порог 0.9…0.99 ничего не режет). «артем» (с «е») нет в словаре
small-ru — Vosk его игнорирует. Заполнители остаются. Остаток — «артель» (ruslan): даже свободная LM Vosk слышит там «артём» с conf 1.0.

**Остаточное ложное: `false_artel__ruslan` («артель», Piper ruslan).** Разобрано 28.11: Vosk отдаёт `артём` с conf 1.0 и при грамматике, и при
свободной LM, и в n-best (единственная гипотеза, лог-правдоподобие 99 против 87 у настоящего «Артём» ruslan), длительность слова 0.48 с
лежит внутри разброса настоящих (0.33–0.69 с) — порог по conf/длительности/правдоподобию его не отделяет. sherpa-onnx KWS на том же файле
тоже срабатывает (порог 0.25–0.30; выше — теряет настоящие «Артём», причём результаты между прогонами плавают). Отличает только вторая
модель: Whisper base/small слышат «Артил»; но он тяжёлый и в лёгкий wake-процесс не входит (вариант: проверять первое слово
`transcribe` на хосте — отдельное решение). В тестах: `test_corpus_artel_ruslan_does_not_wake` — `xfail(strict=True)`: когда починят,
XPASS станет ошибкой и отметку нужно снять. Рядом регрессионные wav в `tests/wavs/` (нужна модель Vosk, иначе skip).

**Задержка.** Раньше решение принималось по final-результату Vosk, т.е. после тишины-эндпоинта (медиана 1.21–1.48 с после конца слова).
`[wake].partial_confirm_ms = 160` (по умолчанию): когда в partial-результате слово держится 160 мс аудио, распознаватель досрочно
финализируется (`FinalResult()`), и дальше обычная проверка пословного `conf >= threshold` — медиана **0.29 с**, точность та же.
`0` — выключить. Таблица до/после по manifest (каждый wav — отдельный процесс): `/workspace/test-logs/wake-eval-before-after.md`,
скрипт `tools/wake_eval.py`.

Vosk почти всегда отдаёт conf = 1.0, так что порог слабо влияет; ложные срабатывания режутся словами-заполнителями
(их можно дополнить своим файлом: `vosk_garbage = "path"`). Синтетика ≠ живой микрофон: нужен прогон Тестировщика на
реальных записях (разные расстояния, шум, ТВ на фоне).

## Русские KWS-модели и обучение (v2)
- Готовых русских KWS-моделей в релизах sherpa-onnx (`kws-models`) нет: только gigaspeech (EN), wenetspeech (ZH),
  zh-en. Русский стриминговый транcдьюсер `sherpa-onnx-streaming-zipformer-small-ru-vosk(-int8)-2025-08-16` работает с
  `KeywordSpotter` zero-shot (BPE: «артём» → `▁а р т ём`) — это и есть движок `sherpa`.
- openWakeWord: русских предобученных моделей нет; обучение синтетикой (Piper ru) возможно, но пакет тянет
  onnxruntime + модели-эмбеддеры (~145 МБ на импорт).
- **Путь v2 (обучение):** icefall `egs/*/KWS` — дообучить маленький zipformer-KWS (~3.3 М параметров, как gigaspeech
  KWS) на русской речи (Common Voice ru / Golos / SOVA + синтетика «Артём» Piper/XTTS с аугментацией шумом и RIR),
  экспорт в ONNX int8 (`export-onnx.py`), подключение через `engine = "sherpa"` + `sherpa_model = <папка>` — код уже
  готов. Обучение на RTX 5060 Ti (Blackwell) требует PyTorch с CUDA 12.8 (`--index-url .../cu128`) и k2/lhotse под ту же
  версию; ожидаемо ~80 МБ RSS у процесса wake и лучшая устойчивость к созвучным словам. torch нужен только для
  обучения, не в рантайме.
