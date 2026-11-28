# Windows-установщик (Inno Setup 6)

`oxifide.iss` упаковывает файлы приложения и после копирования запускает `scripts\setup.ps1`
(Python 3.11, venv модулей, PyTorch **2.8.0+cu128**, модели, `.env`). Ставится per-user, без админа.

Команда сборки совпадает с `.github/workflows/release.yml` (int/docker-release, `b369176`):

```powershell
# 1) чистая копия репозитория (как git archive в workflow)
$ver = "0.1.0"
$stage = "Oxifide-Assistant-$ver"
git archive --format=zip -o "$env:TEMP\src.zip" HEAD
Expand-Archive "$env:TEMP\src.zip" -DestinationPath $stage
# 2) готовый хост (SDK из global.json). Тогда setup.ps1 не ставит .NET SDK у пользователя (-SkipHostBuild).
dotnet publish host\src\VoiceAssistant.Host\VoiceAssistant.Host.csproj -c Release -r win-x64 --self-contained true `
  -p:DebugType=None -p:Version=$ver -o "$stage\host\publish"
# 3) Inno Setup 6: уже есть на windows-latest как
#    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe", иначе  choco install innosetup
#    (как в release.yml: если ISCC нет — choco install innosetup -y --no-progress)
New-Item -ItemType Directory -Force dist | Out-Null
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" `
  "/DAppVersion=$ver" "/DSourceDir=$PWD\$stage" "/DOutputDir=$PWD\dist" installer\oxifide.iss
# -> dist\Oxifide-Assistant-Setup-0.1.0.exe
```

Параметры препроцессора (ровно те, что передаёт `release.yml`):

| Define | В workflow | По умолчанию в `.iss` |
|---|---|---|
| `AppVersion` | `$env:VERSION` из тега `v*` | `0.1.0` |
| `SourceDir` | `$PWD\$env:STAGE` (git archive + `host\publish`) | `..` (корень репо) |
| `OutputDir` | `$PWD\dist` | `installer\Output` (относительно `.iss`) |

Имя файла: `Oxifide-Assistant-Setup-<ver>.exe` — как в заголовке `release.yml`.
Без `host\publish` в `SourceDir` установщик тоже работает: `setup.ps1` сам поставит .NET SDK 8.0 и соберёт хост.

Портативный zip из того же workflow (`Oxifide-Assistant-<ver>-win-x64.zip`): распаковать и запустить `setup.cmd`.

Секреты не входят в пакет: `git archive` берёт только то, что в git (`.env` / `.env.*` в `.gitignore`, шаблон `.env.example` — да).
В `[Files]` дополнительно `Excludes: .env,.env.*` на случай, если `SourceDir` — рабочее дерево, и отдельная строка Source для `.env.example`.
При обновлении и деинсталляции существующий `{app}\.env` не перезаписывается и не удаляется (ключи не теряем).

Задачи мастера: ярлык на рабочем столе, «PyTorch для CPU» (`-Cpu`), «не ставить [xtts] / не качать XTTS» (`-SkipXtts`),
«согласен с Coqui CPML — скачать XTTS-v2» (`-AgreeCpml`). Без согласия веса XTTS не качаются.
