# MCP-контракты v1

`mcp-contracts.json` — единый источник правды: имена серверов, tools с input/output JSON-схемами, события.

- Транспорт: MCP stdio (JSON-RPC 2.0, одна JSON-строка на сообщение). Хост шлёт `protocolVersion` `2025-06-18`.
- Результат tool: `structuredContent` (объект) + тот же JSON текстом в `content[0].text`.
- Ошибка tool: `isError: true`, текст `Error executing tool <name>: <Type>: <message>`.
- События: `notifications/message` (level `info`), `data` = JSON-строка `{"event": "...", ...}`.

При изменении контракта обновить: этот JSON, `host/src/VoiceAssistant.Core/Contracts/Contracts.cs`,
README модуля; затем `python3 scripts/check_contracts.py`.
