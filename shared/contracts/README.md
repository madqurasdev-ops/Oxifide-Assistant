# MCP-контракты v1 (версия 1.0)

**Источник правды** — файлы по модулям, сверенные с `docs/ARCHITECTURE.md` §7:

| Файл | Модуль / сервер |
|---|---|
| `common.json` | общие типы (`healthResult`, `chatMessage`, `memoryHit`, …) и соглашения |
| `voice.json` | `modules/voice` → `va-voice` |
| `personality.json` | `modules/personality` → `va-personality` |
| `brain.json` | `modules/brain` → `va-brain` |
| `memory.json` | `modules/memory` → `va-memory` |
| `manifest.schema.json` | схема манифеста процесса модуля (§4) |

**Генерируемые файлы (руками не править):**

- `mcp-contracts.json` — сводный бандл всех контрактов для инструментов;
- `host/src/VoiceAssistant.Core/Contracts/ContractNames.g.cs` — константы имён модулей / tools / событий для хоста
  (только `status: implemented`, так что хост физически не может вызвать planned-tool).

Оба пересобираются `python3 scripts/gen_contracts.py`.

## Поля tool

- `status`: `implemented` — сервер обязан регистрировать tool; `planned` — есть в §7, но в v1 не реализован (сервер его не регистрирует).
- `origin`: `§7` — из ARCHITECTURE §7; `extension` — расширение v1, нужное уже написанному коду.
- `input` / `output` — JSON Schema; поле с `"x-extension": true` — расширение §7-схемы.

## Соглашения

- Транспорт: MCP stdio (JSON-RPC 2.0, одна JSON-строка на сообщение). Хост шлёт `protocolVersion` `2025-06-18`.
- Результат tool: `structuredContent` (объект) + тот же JSON текстом в `content[0].text`.
- Ошибка tool: `isError: true`, текст `Error executing tool <name>: <Type>: <message>`.
- События §7 (`notifications/<module>/<event>`) в v1 идут стандартным `notifications/message` (level `info`),
  `data` = JSON `{"event": "<module>/<event>", ...payload}`.

## Проверка

```bash
python3 scripts/check_contracts.py            # статика + запуск всех серверов (нужны modules/*/.venv)
python3 scripts/check_contracts.py --static   # только статика (CI-джоб contracts)
```

Ловит: расхождение файлов с §7, устаревшие генерируемые файлы, tools сервера ≠ контракт (имена, свойства input,
required), вызовы хоста не тем модулем / planned-tool / строковым именем, события вне контракта, импорт одного модуля
другим. Плюс в каждом модуле `tests/test_contract.py` сверяет зарегистрированные tools in-process (падает в pytest/CI).

## Как менять контракт

1. Править `<module>.json` (и §7 в `docs/ARCHITECTURE.md`, если меняется имя из §7).
2. `python3 scripts/gen_contracts.py`.
3. Поправить сервер модуля и вызовы хоста; `python3 scripts/check_contracts.py`.
