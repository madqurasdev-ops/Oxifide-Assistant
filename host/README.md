# Host (Avalonia, .NET 8)

- `VoiceAssistant.Core` — без UI: `Mcp/McpClient`, `Modules/ModuleManager` + `modules.json`, `Pipeline/AssistantPipeline`, `Contracts`.
- `VoiceAssistant.Host` — Avalonia 11.3 + CommunityToolkit.Mvvm: окно-компаньон (индикатор состояния, лента, ввод,
  push-to-talk, стоп речи), панель **Mainframe** (модули: состояние/pid/RAM/старт-стоп, тумблеры wake-word и озвучки,
  RAM хоста), трей (показать/скрыть, слушать, выход). Закрытие окна прячет его в трей.
- `modules.json` ищется через `VA_MODULES_CONFIG` или вверх от папки приложения; `.env` — в корне репо.

```bash
dotnet build VoiceAssistant.sln
dotnet test VoiceAssistant.sln        # нужны venv модулей: scripts/setup_dev.sh
dotnet run --project src/VoiceAssistant.Host
```
