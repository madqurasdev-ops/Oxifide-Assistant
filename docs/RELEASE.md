# Релиз (GitHub Release по тегу)

`.github/workflows/release.yml`, `windows-latest`, только `GITHUB_TOKEN` (`permissions: contents: write`).

```bash
git tag v0.1.0 && git push origin v0.1.0        # v0.2.0-rc1 и т. п. → pre-release
```
Шаги: `git archive HEAD` → `Oxifide-Assistant-<ver>/` (без .git/.venv/секретов) → `dotnet publish` хоста
`win-x64 --self-contained` в `host\publish` (SDK из `global.json`: 8.0.x, rollForward latestFeature) → артефакты:

| Файл | Что это |
|---|---|
| `Oxifide-Assistant-<ver>-win-x64.zip` | портативный: распаковать, запустить `setup.cmd` (venv, PyTorch, модели, `.env`); хост уже собран |
| `Oxifide-Assistant-Setup-<ver>.exe` | Inno Setup (`installer/oxifide.iss`, см. `installer/README.md`); шаг пропускается, если `.iss` нет в коммите |
| `SHA256SUMS` | `sha256sum -c SHA256SUMS` |

ISCC берётся из `C:\Program Files (x86)\Inno Setup 6`, если его нет на раннере — `choco install innosetup`.
Пробный прогон без релиза: Actions → release → Run workflow (`version`, по умолчанию `0.0.0-dev`), файлы — в артефактах запуска.
