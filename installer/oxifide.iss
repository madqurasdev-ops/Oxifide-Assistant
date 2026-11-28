; Oxifide-Assistant — Inno Setup 6 script.
; Согласовано с .github/workflows/release.yml (ветка int/docker-release, b369176):
;   iscc /DAppVersion=<ver> /DSourceDir=$PWD\<stage> /DOutputDir=$PWD\dist installer\oxifide.iss
; где <stage> — git archive HEAD + готовый хост в host\publish
;   (dotnet publish -c Release -r win-x64 --self-contained true -p:DebugType=None -o <stage>\host\publish).
; Артефакт: dist\Oxifide-Assistant-Setup-<ver>.exe
;
; После копирования файлов запускается scripts\setup.ps1 (Python 3.11, venv, PyTorch 2.8.0+cu128, модели, .env).
; Права администратора не нужны (per-user).

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir ".."
#endif
#ifndef OutputDir
  #define OutputDir "Output"
#endif
#define AppName "Oxifide Assistant"
#define AppExe "host\publish\VoiceAssistant.Host.exe"

[Setup]
AppId={{6B1E7F0A-3C5D-4E2B-9A8F-0D1C2B3A4E5F}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Oxifide
AppPublisherURL=https://github.com/madqurasdev-ops/Oxifide-Assistant
DefaultDirName={localappdata}\Programs\Oxifide-Assistant
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=Oxifide-Assistant-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
; venv и модели качаются при установке; с PyTorch 2.8.0+cu128 и XTTS-v2 нужно ~10 ГБ
ExtraDiskSpaceRequired=10737418240
LicenseFile={#SourceDir}\LICENSE

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "cpu"; Description: "Без GPU: PyTorch 2.8.0 для CPU (по умолчанию 2.8.0+cu128, если найдена видеокарта NVIDIA)"; Flags: unchecked
Name: "skipxtts"; Description: "Не ставить extra [xtts] и не скачивать XTTS-v2"; Flags: unchecked
Name: "agreecpml"; Description: "Скачать XTTS-v2: я согласен с Coqui Public Model License (https://coqui.ai/cpml, только некоммерческое использование)"; Flags: unchecked

[Files]
; .env и .env.* не пакуются (ключи рядом с modules.json).
; Маска .env.* захватывает и .env.example — шаблон возвращаем отдельной строкой Source.
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; \
  Excludes: ".git,.github,.venv,.env,.env.*,obj,bin,.pytest_cache,__pycache__,*.pyc,\stage,\installer\Output,\dist"
Source: "{#SourceDir}\.env.example"; DestDir: "{app}"; Flags: ignoreversion

[Dirs]
Name: "{app}\host\publish"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}\host\publish"
Name: "{autoprograms}\{#AppName} — переустановить компоненты"; Filename: "{app}\setup.cmd"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName} — настройки (.env)"; Filename: "notepad.exe"; Parameters: """{app}\.env"""
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}\host\publish"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; \
  Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\setup.ps1"" -NoShortcut {code:SetupArgs}"; \
  WorkingDir: "{app}"; StatusMsg: "Установка Python, модулей и моделей (может занять 10–30 минут)..."; Flags: waituntilterminated
Filename: "notepad.exe"; Parameters: """{app}\.env"""; Description: "Открыть .env и вписать API-ключ (NVIDIA / Gemini / OpenRouter)"; Flags: postinstall nowait skipifsilent
Filename: "{app}\{#AppExe}"; Description: "Запустить {#AppName}"; Flags: postinstall nowait skipifsilent unchecked; Check: HostExists

[UninstallDelete]
; Окружения модулей и собранный хост. Модели и данные пользователя (%LOCALAPPDATA%\VoiceAssistant) НЕ удаляются.
; .env не удаляется и не перезаписывается при обновлении или деинсталляции (ключи пользователя сохраняются).
Type: filesandordirs; Name: "{app}\modules\*\.venv"
Type: filesandordirs; Name: "{app}\host\publish"

[Code]
function SetupArgs(Param: String): String;
begin
  Result := '';
  if WizardIsTaskSelected('cpu') then Result := Result + ' -Cpu';
  if WizardIsTaskSelected('skipxtts') then
    Result := Result + ' -SkipXtts'
  else if WizardIsTaskSelected('agreecpml') then
    Result := Result + ' -AgreeCpml';
  { готовый хост в пакете (release.yml кладёт его в SourceDir\host\publish) — не собирать }
  if FileExists(ExpandConstant('{app}\{#AppExe}')) then Result := Result + ' -SkipHostBuild';
end;

function HostExists(): Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\{#AppExe}'));
end;
