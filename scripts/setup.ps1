<#
.SYNOPSIS
  Установщик Oxifide-Assistant для Windows: одна команда ставит всё.

.DESCRIPTION
  Шаги (каждый идемпотентен, повторный запуск докачивает/доустанавливает только недостающее):
    1. Python 3.11 — именно 3.11 для всех модулей (ищет существующий: py -3.11, стандартные пути, PATH; иначе winget, иначе официальный инсталлятор).
    2. .NET SDK 8.0 (канон проекта; нужен для сборки хоста; winget Microsoft.DotNet.SDK.8, иначе официальный dotnet-install.ps1).
    3. venv на каждый модуль modules\*\ с pyproject.toml или requirements*.txt (подхватывает memory/music, когда появятся).
       Для voice сначала ставится PyTorch, закреплённый на 2.8.0: CUDA 12.8 (cu128, RTX 50xx/Blackwell) при наличии
       NVIDIA GPU, иначе CPU. torch >= 2.9 тянет torchcodec (+ FFmpeg DLL на Windows) и ломает coqui-tts 0.28.
       Extra [xtts] ставится, только если он есть в pyproject модуля voice и не передан -SkipXtts
       (ветка голоса с XTTS может быть ещё не слита — установщик это переживает).
    4. Модели в папку моделей (вне репозитория): faster-whisper tiny/base/small, Piper (голос из voice.example.toml,
       иначе irina), Vosk small-ru, пред-обученные wake-модели openWakeWord.
       XTTS-v2 качается только при COQUI_TOS_AGREED=1 или -AgreeCpml (лицензия Coqui CPML, некоммерческая)
       и только если нет -SkipXtts. Если есть modules/voice/scripts/fetch_voice_models.py — вызывается он,
       иначе встроенная загрузка в models\xtts_v2.
    5. .env из .env.example (существующий не затирается, только дописываются недостающие пути).
    6. Сборка хоста (dotnet publish, self-contained win-x64) в host\publish и ярлыки на рабочем столе и в меню Пуск.
    7. Итоговая проверка: импорты в каждом venv, torch.cuda для voice, наличие моделей. Резюме и лог.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -DryRun
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Cpu -SkipXtts -ModelsDir D:\oxifide-models
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    # Не скачивать модели (только окружение и хост).
    [switch]$SkipModels,
    # Не скачивать XTTS-v2 (~1.9 ГБ, лицензия Coqui CPML - только некоммерческое использование).
    [switch]$SkipXtts,
    # Принудительно CPU-сборка PyTorch, даже если есть NVIDIA GPU.
    [switch]$Cpu,
    # Папка моделей. По умолчанию %LOCALAPPDATA%\VoiceAssistant\models (так ищет модуль voice). Пишется в .env как VA_MODELS_DIR.
    [string]$ModelsDir,
    # Папка данных (логи, память, референс голоса). По умолчанию %LOCALAPPDATA%\VoiceAssistant.
    [string]$DataDir,
    # Размеры faster-whisper для загрузки.
    [string[]]$WhisperModels = @('tiny', 'base', 'small'),
    # Голоса Piper (ru_RU-<name>-medium). По умолчанию — model из modules/voice/voice.example.toml, иначе irina.
    [string[]]$PiperVoices,
    # Ставить только эти модули (по имени папки в modules\). По умолчанию все найденные.
    [string[]]$Only,
    # Не проверять/не ставить Python и .NET (использовать то, что найдено).
    [switch]$SkipPrereqs,
    # Не собирать хост (например, в релизной сборке хост уже лежит в host\publish).
    [switch]$SkipHostBuild,
    # Не создавать ярлыки.
    [switch]$NoShortcut,
    # Добавить dev-зависимости (pytest) в venv модулей.
    [switch]$Dev,
    # Согласие с Coqui Public Model License (https://coqui.ai/cpml, только некоммерческое использование).
    # Без этого (и без COQUI_TOS_AGREED=1 в окружении или .env) веса XTTS-v2 не скачиваются.
    [switch]$AgreeCpml,
    # Если extra [xtts] в pyproject ещё нет: доустановить пакет coqui-tts в venv voice. При наличии [xtts] не нужно.
    [switch]$WithXttsRuntime,
    # Версия torch/torchaudio (без суффикса +cu128/+cpu). По умолчанию 2.8.0 — проверенная с coqui-tts 0.28.
    [string]$TorchVersion = '2.8.0',
    # Явный путь к python.exe 3.11.
    [string]$PythonExe,
    # Пересоздать venv, переустановить пакеты, пересобрать хост. Существующий .env не перезаписывается.
    [switch]$Force,
    # Только показать, что будет сделано, ничего не меняя.
    [switch]$DryRun,
    # Вывести найденные модули и выйти.
    [switch]$ListModules
)

$ErrorActionPreference = 'Stop'
# powershell -File передаёт "a,b" одной строкой — разбираем списки сами
function Split-ListArg([string[]]$Value) { return @($Value | ForEach-Object { $_ -split '[,;\s]+' } | Where-Object { $_ }) }
$Only = Split-ListArg $Only
$WhisperModels = Split-ListArg $WhisperModels
$PiperVoices = Split-ListArg $PiperVoices
if (-not $TorchVersion) { $TorchVersion = $TorchPinDefault }
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest в Windows PowerShell 5.1 иначе очень медленный
if ($WhatIfPreference) { $DryRun = $true }

# ----------------------------------------------------------------------------- окружение
$script:OnWindows = $true
if ($PSVersionTable.PSEdition -eq 'Core') {
    $isWinVar = Get-Variable -Name IsWindows -ErrorAction SilentlyContinue
    if ($isWinVar) { $script:OnWindows = [bool]$isWinVar.Value }
}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { Write-Verbose 'TLS 1.2 уже включён' }

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonVersionWanted = '3.11'
$TorchIndexCuda = 'https://download.pytorch.org/whl/cu128'
$TorchIndexCpu = 'https://download.pytorch.org/whl/cpu'
$TorchPinDefault = '2.8.0'            # канон с coqui-tts 0.28 / Blackwell cu128; >=2.9 требует torchcodec
$TorchModules = @('voice')            # модули, которым нужен PyTorch
$MinNvidiaDriver = 570                # минимум для CUDA 12.8
$StampVersion = 'oxifide-setup-2'
$FetchVoiceModelsRel = [IO.Path]::Combine('modules', 'voice', 'scripts', 'fetch_voice_models.py')
$XttsDirName = 'xtts_v2'              # как в core/voice-tts ([tts.xtts] model_dir) и fetch_voice_models.py
$XttsFiles = @('config.json', 'vocab.json', 'speakers_xtts.pth', 'LICENSE.txt', 'model.pth')
$XttsRepos = @('coqui/XTTS-v2', 'tts-hub/XTTS-v2')
$FetchPiperVoices = @('denis', 'dmitri')  # голоса, которые умеет fetch_voice_models.py

function Get-DefaultDataDir {
    if ($script:OnWindows) {
        $base = $env:LOCALAPPDATA
        if (-not $base) { $base = [Environment]::GetFolderPath('LocalApplicationData') }
        return [IO.Path]::Combine($base, 'VoiceAssistant')
    }
    $xdg = $env:XDG_DATA_HOME
    if (-not $xdg) { $xdg = [IO.Path]::Combine($HOME, '.local', 'share') }
    return [IO.Path]::Combine($xdg, 'voice-assistant')
}

if (-not $DataDir) { $DataDir = Get-DefaultDataDir }
$ModelsDirExplicit = [bool]$ModelsDir
if (-not $ModelsDir) { $ModelsDir = [IO.Path]::Combine($DataDir, 'models') }
$DataDir = [IO.Path]::GetFullPath($DataDir)
$ModelsDir = [IO.Path]::GetFullPath($ModelsDir)
$LogDir = [IO.Path]::Combine($DataDir, 'logs')
$VoiceRefDir = [IO.Path]::Combine($DataDir, 'voices')
$HostPublishDir = [IO.Path]::Combine($RepoRoot, 'host', 'publish')
$HostProject = [IO.Path]::Combine($RepoRoot, 'host', 'src', 'VoiceAssistant.Host', 'VoiceAssistant.Host.csproj')
$FetchVoiceModels = [IO.Path]::Combine($RepoRoot, $FetchVoiceModelsRel)
$HasFetchVoiceModels = Test-Path -LiteralPath $FetchVoiceModels
$XttsModelDir = [IO.Path]::Combine($ModelsDir, $XttsDirName)

function Get-DefaultPiperVoiceList {
    $toml = [IO.Path]::Combine($RepoRoot, 'modules', 'voice', 'voice.example.toml')
    if (Test-Path -LiteralPath $toml) {
        foreach ($l in (Get-Content -LiteralPath $toml)) {
            if ($l -match '^\s*model\s*=\s*"ru_RU-([A-Za-z0-9_]+)-medium\.onnx"') { return ,@($Matches[1]) }
        }
    }
    return ,@('irina')
}
if ($PiperVoices.Count -eq 0) { $PiperVoices = Get-DefaultPiperVoiceList }

function Test-CoquiAgreed {
    if ($SkipXtts) { return $false }
    if ($AgreeCpml) { return $true }
    if ($env:COQUI_TOS_AGREED -eq '1') { return $true }
    $map = Read-EnvFile ([IO.Path]::Combine($RepoRoot, '.env'))
    return ($map.ContainsKey('COQUI_TOS_AGREED') -and $map['COQUI_TOS_AGREED'] -eq '1')
}

$ImportCheckPy = @'
import importlib, sys
bad = []
for name in sys.argv[1:]:
    try:
        importlib.import_module(name)
    except Exception as e:
        bad.append('%s: %s' % (name, str(e)[:200]))
print('imports ok: ' + ', '.join(sys.argv[1:]) if not bad else 'FAILED: ' + '; '.join(bad))
sys.exit(1 if bad else 0)
'@

$TorchCheckPy = @'
import torch
ok = torch.cuda.is_available()
print('torch', torch.__version__, 'cuda', torch.version.cuda, 'available', ok)
if ok:
    print('device', torch.cuda.get_device_name(0), 'capability', torch.cuda.get_device_capability(0))
    x = torch.ones(64, 64, device='cuda')
    print('matmul on GPU', float((x @ x).sum()))
raise SystemExit(0 if ok else 3)
'@

# ----------------------------------------------------------------------------- лог и вывод
$script:Results = New-Object System.Collections.ArrayList
$script:Failed = $false

function Write-Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" -ForegroundColor Cyan }
function Write-Info([string]$Text) { Write-Host "    $Text" }
function Write-Ok([string]$Text) { Write-Host "    [ok] $Text" -ForegroundColor Green }
function Write-Warn2([string]$Text) { Write-Host "    [!] $Text" -ForegroundColor Yellow }
function Write-Bad([string]$Text) { Write-Host "    [x] $Text" -ForegroundColor Red }
function Write-Dry([string]$Text) { Write-Host "    [dry-run] $Text" -ForegroundColor DarkGray }

function Add-Result([string]$Step, [string]$Status, [string]$Detail) {
    if ($DryRun -and $Status -eq 'OK') { $Status = 'DRY' }
    [void]$script:Results.Add([pscustomobject]@{ Step = $Step; Status = $Status; Detail = $Detail })
    if ($Status -eq 'FAIL') { $script:Failed = $true }
}

function Format-Arg([string]$a) { if ($a -match '[\s"]') { return '"' + ($a -replace '"', '\"') + '"' } return $a }

# Запуск внешней команды: вывод (stdout+stderr) идёт в консоль и в лог, возвращает код выхода.
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments = @(), [switch]$AllowFail, [switch]$NoDry)
    $line = (@($Exe) + $Arguments | ForEach-Object { Format-Arg $_ }) -join ' '
    if ($DryRun -and -not $NoDry) { Write-Dry $line; return 0 }
    Write-Info "> $line"
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host ("      " + $_.ToString()) }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
    if ($null -eq $code) { $code = 0 }
    if ($code -ne 0 -and -not $AllowFail) { throw "Команда завершилась с кодом ${code}: $line" }
    return $code
}

# Запуск с захватом stdout (для проверок версий). Ошибки глотаются, возвращается $null.
function Get-NativeOutput {
    param([string]$Exe, [string[]]$Arguments = @())
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @Arguments 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        return (($out | ForEach-Object { $_.ToString() }) -join "`n").Trim()
    } catch { return $null } finally { $ErrorActionPreference = $old }
}

# Запуск Python-кода из временного .py: Windows PowerShell 5.1 портит кавычки и переводы строк в аргументах native-команд.
function Invoke-PyCode {
    param([string]$Python, [string]$Code, [string[]]$Arguments = @(), [string]$Label = 'python-snippet')
    if ($DryRun) { Write-Dry "$Python <$Label.py> $($Arguments -join ' ')"; return 0 }
    $tmp = [IO.Path]::Combine([IO.Path]::GetTempPath(), "oxifide-$Label-$PID.py")
    [IO.File]::WriteAllText($tmp, $Code, (New-Object System.Text.UTF8Encoding($false)))
    try { return (Invoke-Native $Python (@($tmp) + $Arguments) -AllowFail) }
    finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
}

function New-Dir([string]$Path) {
    if (Test-Path -LiteralPath $Path) { return }
    if ($DryRun) { Write-Dry "mkdir $Path"; return }
    [void](New-Item -ItemType Directory -Force -Path $Path)
}

function Get-VenvPython([string]$ModulePath) {
    if ($script:OnWindows) { return [IO.Path]::Combine($ModulePath, '.venv', 'Scripts', 'python.exe') }
    return [IO.Path]::Combine($ModulePath, '.venv', 'bin', 'python')
}

# ----------------------------------------------------------------------------- модули
function Get-PyprojectExtraList([string]$Pyproject) {
    $extras = @()
    $inSection = $false
    foreach ($l in (Get-Content -LiteralPath $Pyproject)) {
        if ($l -match '^\s*\[(.+)\]\s*$') { $inSection = ($Matches[1].Trim() -eq 'project.optional-dependencies'); continue }
        if ($inSection -and $l -match '^\s*"?([A-Za-z0-9_.-]+)"?\s*=') { $extras += $Matches[1] }
    }
    return , $extras
}

function Get-AssistantModuleList {
    $root = [IO.Path]::Combine($RepoRoot, 'modules')
    $list = @()
    if (-not (Test-Path -LiteralPath $root)) { return , $list }
    foreach ($d in (Get-ChildItem -LiteralPath $root -Directory | Sort-Object Name)) {
        $pyproject = [IO.Path]::Combine($d.FullName, 'pyproject.toml')
        $hasPyproject = Test-Path -LiteralPath $pyproject
        $reqs = @(Get-ChildItem -LiteralPath $d.FullName -File -Filter 'requirements*.txt' | Sort-Object @{ Expression = { $_.Name -ne 'requirements.txt' } }, Name | ForEach-Object { $_.FullName })
        if (-not $hasPyproject -and $reqs.Count -eq 0) { continue }
        if ($Only -and ($Only -notcontains $d.Name)) { continue }
        $extras = @()
        if ($hasPyproject) { $extras = Get-PyprojectExtraList $pyproject }
        $packages = @()
        $src = [IO.Path]::Combine($d.FullName, 'src')
        if (Test-Path -LiteralPath $src) {
            $packages = @(Get-ChildItem -LiteralPath $src -Directory | Where-Object { Test-Path -LiteralPath ([IO.Path]::Combine($_.FullName, '__init__.py')) } | ForEach-Object { $_.Name })
        }
        $install = @()
        if ($extras -contains 'all') { $install += 'all' }
        if ($Dev -and ($extras -contains 'dev')) { $install += 'dev' }
        # [xtts] появляется только после слияния ветки голоса; если extra нет — просто не ставим.
        if (-not $SkipXtts -and ($extras -contains 'xtts')) { $install += 'xtts' }
        # requirements.txt — основной; requirements-dev.txt и т.п. — только с -Dev
        $reqsToUse = @($reqs | Where-Object { $Dev -or ([IO.Path]::GetFileName($_) -eq 'requirements.txt') })
        $list += [pscustomobject]@{
            Name         = $d.Name
            Path         = $d.FullName
            HasPyproject = $hasPyproject
            Requirements = $reqsToUse
            Extras       = $extras
            Install      = $install
            Packages     = $packages
            NeedsTorch   = ($TorchModules -contains $d.Name)
        }
    }
    return , $list
}

# ----------------------------------------------------------------------------- Python
function Test-PythonCandidate([string]$Exe) {
    if (-not $Exe) { return $null }
    if ($Exe -match 'WindowsApps') { return $null }   # заглушка Microsoft Store
    $v = Get-NativeOutput $Exe @('-c', "import sys;print('%d.%d|%s' % (sys.version_info[0], sys.version_info[1], sys.executable))")
    if (-not $v) { return $null }
    $parts = $v.Split('|')
    if ($parts[0] -eq $PythonVersionWanted) { return $parts[1] }
    return $null
}

function Find-Python311 {
    if ($PythonExe) { return (Test-PythonCandidate $PythonExe) }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $p = Get-NativeOutput 'py' @("-$PythonVersionWanted", '-c', 'import sys;print(sys.executable)')
        if ($p) { $ok = Test-PythonCandidate $p; if ($ok) { return $ok } }
    }
    $cands = @()
    if ($script:OnWindows) {
        if ($env:LOCALAPPDATA) { $cands += [IO.Path]::Combine($env:LOCALAPPDATA, 'Programs', 'Python', 'Python311', 'python.exe') }
        if ($env:ProgramFiles) { $cands += [IO.Path]::Combine($env:ProgramFiles, 'Python311', 'python.exe') }
        $cands += 'C:\Python311\python.exe'
        $cands += 'python3.11', 'python', 'python3'
    } else {
        $cands += 'python3.11', 'python3', 'python'
    }
    foreach ($c in $cands) {
        if ($c -match '[\\/]' -and -not (Test-Path -LiteralPath $c)) { continue }
        if ($c -notmatch '[\\/]') {
            $cmd = Get-Command $c -ErrorAction SilentlyContinue | Select-Object -First 1
            if (-not $cmd) { continue }
            $c = $cmd.Source
        }
        $ok = Test-PythonCandidate $c
        if ($ok) { return $ok }
    }
    return $null
}

function Install-Python311 {
    if (-not $script:OnWindows) { throw "Python $PythonVersionWanted не найден. На Linux поставьте его сами (например: uv python install 3.11)." }
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Info 'Ставлю Python 3.11 через winget (для текущего пользователя)...'
        [void](Invoke-Native 'winget' @('install', '-e', '--id', 'Python.Python.3.11', '--scope', 'user', '--silent',
                '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity') -AllowFail)
        if ($DryRun) { return }
        $p = Find-Python311
        if ($p) { return }
        Write-Warn2 'winget не дал Python 3.11, пробую официальный инсталлятор python.org'
    }
    $url = 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe'
    $exe = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'python-3.11.9-amd64.exe')
    Save-Url $url $exe
    if ($DryRun) { Write-Dry "$exe /quiet InstallAllUsers=0 PrependPath=0 Include_launcher=1 Include_test=0"; return }
    $proc = Start-Process -FilePath $exe -ArgumentList '/quiet', 'InstallAllUsers=0', 'PrependPath=0', 'Include_launcher=1', 'Include_test=0' -Wait -PassThru
    if ($proc.ExitCode -ne 0) { throw "Инсталлятор Python завершился с кодом $($proc.ExitCode)" }
}

# ----------------------------------------------------------------------------- .NET
function Find-DotNetSdk {
    $cands = @()
    $cmd = Get-Command dotnet -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { $cands += $cmd.Source }
    if ($script:OnWindows) {
        if ($env:ProgramFiles) { $cands += [IO.Path]::Combine($env:ProgramFiles, 'dotnet', 'dotnet.exe') }
        if ($env:LOCALAPPDATA) { $cands += [IO.Path]::Combine($env:LOCALAPPDATA, 'Microsoft', 'dotnet', 'dotnet.exe') }
    } else {
        $cands += [IO.Path]::Combine($HOME, '.dotnet', 'dotnet')
    }
    foreach ($c in ($cands | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $c)) { continue }
        $sdks = Get-NativeOutput $c @('--list-sdks')
        if (-not $sdks) { continue }
        foreach ($line in $sdks.Split("`n")) {
            if ($line -match '^8\.0\.') { return $c }   # канон проекта: .NET 8.0
        }
    }
    return $null
}

function Install-DotNetSdk {
    if ($script:OnWindows -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Info 'Ставлю .NET 8 SDK через winget (может появиться запрос UAC)...'
        [void](Invoke-Native 'winget' @('install', '-e', '--id', 'Microsoft.DotNet.SDK.8', '--silent',
                '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity') -AllowFail)
        if ($DryRun) { return }
        if (Find-DotNetSdk) { return }
        Write-Warn2 'winget не дал .NET SDK, пробую официальный dotnet-install.ps1 (в профиль пользователя, без прав администратора)'
    }
    $installDir = if ($script:OnWindows) { [IO.Path]::Combine($env:LOCALAPPDATA, 'Microsoft', 'dotnet') } else { [IO.Path]::Combine($HOME, '.dotnet') }
    $ps1 = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'dotnet-install.ps1')
    Save-Url 'https://dot.net/v1/dotnet-install.ps1' $ps1
    if ($DryRun) { Write-Dry "dotnet-install.ps1 -Channel 8.0 -InstallDir $installDir"; return }
    & $ps1 -Channel 8.0 -InstallDir $installDir -NoPath
}

# ----------------------------------------------------------------------------- загрузки
function Get-RemoteLength([string]$Url) {
    try {
        $r = Invoke-WebRequest -Uri $Url -Method Head -UseBasicParsing -MaximumRedirection 10 -TimeoutSec 30
        $len = $r.Headers['Content-Length']
        if ($len -is [array]) { $len = $len[-1] }
        if ($len) { return [int64]$len }
    } catch { Write-Verbose "HEAD $Url : $_" }
    return -1
}

# Скачивание с докачкой: curl.exe (есть в Windows 10 1803+) или Invoke-WebRequest. Существующий файл нужного размера не трогается.
function Save-Url([string]$Url, [string]$Dest, [int64]$ExpectedLength = 0) {
    if (Test-Path -LiteralPath $Dest) {
        $have = (Get-Item -LiteralPath $Dest).Length
        if ($have -gt 0) {
            if ($ExpectedLength -le 0) { $ExpectedLength = Get-RemoteLength $Url }
            if ($ExpectedLength -le 0 -or $have -eq $ExpectedLength) { Write-Info "есть: $([IO.Path]::GetFileName($Dest))"; return }
            Write-Warn2 "размер не совпадает ($have != $ExpectedLength), перекачиваю $([IO.Path]::GetFileName($Dest))"
        }
    }
    if ($DryRun) { Write-Dry "download $Url -> $Dest"; return }
    New-Dir ([IO.Path]::GetDirectoryName($Dest))
    $part = "$Dest.part"
    Write-Info "качаю $Url"
    $curl = $null
    if ($script:OnWindows) { $c = Get-Command curl.exe -ErrorAction SilentlyContinue; if ($c) { $curl = $c.Source } }
    else { $c = Get-Command curl -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1; if ($c) { $curl = $c.Source } }
    if ($curl) {
        $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try { & $curl -L --fail --retry 5 --retry-delay 3 -C - -sS -o $part $Url; $code = $LASTEXITCODE } finally { $ErrorActionPreference = $old }
        if ($code -ne 0) { throw "Не удалось скачать $Url (curl код $code). Запустите установщик ещё раз — загрузка продолжится." }
    } else {
        Invoke-WebRequest -Uri $Url -OutFile $part -UseBasicParsing
    }
    if (Test-Path -LiteralPath $Dest) { Remove-Item -LiteralPath $Dest -Force }
    Move-Item -LiteralPath $part -Destination $Dest
}

# ----------------------------------------------------------------------------- GPU
function Get-NvidiaInfo {
    $info = [pscustomobject]@{ Present = $false; Name = ''; Driver = ''; DriverMajor = 0 }
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $smi -and $script:OnWindows -and $env:SystemRoot) {
        $p = [IO.Path]::Combine($env:SystemRoot, 'System32', 'nvidia-smi.exe')
        if (Test-Path -LiteralPath $p) { $smi = Get-Item -LiteralPath $p }
    }
    if ($smi) {
        $path = if ($smi.Source) { $smi.Source } else { $smi.FullName }
        $out = Get-NativeOutput $path @('--query-gpu=name,driver_version', '--format=csv,noheader')
        if ($out) {
            $first = $out.Split("`n")[0].Split(',')
            $info.Present = $true
            $info.Name = $first[0].Trim()
            if ($first.Count -gt 1) { $info.Driver = $first[1].Trim() }
            if ($info.Driver -match '^(\d+)') { $info.DriverMajor = [int]$Matches[1] }
            return $info
        }
    }
    if ($script:OnWindows) {
        try {
            $gpu = Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1
            if ($gpu) { $info.Present = $true; $info.Name = $gpu.Name }
        } catch { Write-Verbose "CIM: $_" }
    }
    return $info
}

# ----------------------------------------------------------------------------- venv модуля
function Get-ModuleStamp($Module, [string]$TorchVariant) {
    $files = @()
    if ($Module.HasPyproject) { $files += [IO.Path]::Combine($Module.Path, 'pyproject.toml') }
    $files += $Module.Requirements
    $parts = @($StampVersion, ($Module.Install -join ','), $TorchVariant, $TorchVersion, [string]$WithXttsRuntime)
    foreach ($f in $files) { $parts += (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash }
    return ($parts -join '|')
}

function Install-ModuleVenv($Module, [string]$Python, $Gpu) {
    $venvDir = [IO.Path]::Combine($Module.Path, '.venv')
    $venvPy = Get-VenvPython $Module.Path
    $stampFile = [IO.Path]::Combine($venvDir, '.oxifide-setup.stamp')

    $torchVariant = ''
    $torchIndex = ''
    if ($Module.NeedsTorch) {
        if ($Cpu -or -not $Gpu.Present) { $torchVariant = 'cpu'; $torchIndex = $TorchIndexCpu }
        else { $torchVariant = 'cu128'; $torchIndex = $TorchIndexCuda }
    }

    # venv: переиспользуем, если это Python 3.11; иначе пересоздаём
    $recreate = $Force
    if ((Test-Path -LiteralPath $venvPy) -and -not $recreate) {
        if (-not (Test-PythonCandidate $venvPy)) { Write-Warn2 'venv не на Python 3.11 или сломан — пересоздаю'; $recreate = $true }
    }
    if ($recreate -and (Test-Path -LiteralPath $venvDir)) {
        if ($DryRun) { Write-Dry "remove $venvDir" } else { Remove-Item -LiteralPath $venvDir -Recurse -Force }
    }
    if ($recreate -or -not (Test-Path -LiteralPath $venvPy)) {
        [void](Invoke-Native $Python @('-m', 'venv', $venvDir))
    } else { Write-Info 'venv уже есть' }

    $stamp = Get-ModuleStamp $Module $torchVariant
    if (-not $Force -and -not $DryRun -and (Test-Path -LiteralPath $stampFile) -and ((Get-Content -LiteralPath $stampFile -Raw).Trim() -eq $stamp)) {
        Write-Ok "зависимости $($Module.Name) уже установлены (нет изменений в pyproject/requirements)"
        return $torchVariant
    }

    $pip = @('-m', 'pip')
    $q = @('--disable-pip-version-check', '--progress-bar', 'off')
    [void](Invoke-Native $venvPy ($pip + @('install', '--upgrade', 'pip', 'setuptools', 'wheel') + $q))

    if ($Module.NeedsTorch) {
        $suffix = if ($torchVariant -eq 'cu128') { '+cu128' } else { '+cpu' }
        $torchPkgs = @("torch==${TorchVersion}$suffix", "torchaudio==${TorchVersion}$suffix")
        Write-Info "PyTorch $TorchVersion$suffix ($torchVariant) с $torchIndex — несколько ГБ, наберитесь терпения..."
        Write-Info 'Версия 2.8.0 закреплена специально: 2.9+ требует torchcodec (FFmpeg DLL) и ломает coqui-tts 0.28.'
        [void](Invoke-Native $venvPy ($pip + @('install') + $torchPkgs + @('--index-url', $torchIndex) + $q))
    }

    # Дальше PyPI + индекс PyTorch как дополнительный: если какая-то зависимость тянет torch,
    # pip оставит уже стоящую сборку +cu128, а не заменит её CPU-версией с PyPI.
    $extra = @()
    if ($torchIndex) { $extra = @('--extra-index-url', $torchIndex) }
    foreach ($r in $Module.Requirements) {
        [void](Invoke-Native $venvPy ($pip + @('install', '-r', $r) + $extra + $q))
    }
    if ($Module.HasPyproject) {
        $target = $Module.Path
        if ($Module.Install.Count -gt 0) { $target = "$($Module.Path)[$($Module.Install -join ',')]" }
        [void](Invoke-Native $venvPy ($pip + @('install', '-e', $target) + $extra + $q))
    }
    if ($Module.NeedsTorch -and $WithXttsRuntime -and ($Module.Extras -notcontains 'xtts')) {
        Write-Info 'extra [xtts] в pyproject нет — ставлю coqui-tts по -WithXttsRuntime (фолбэк до слияния ветки голоса)'
        [void](Invoke-Native $venvPy ($pip + @('install', 'coqui-tts') + $extra + $q))
    }
    if (-not $DryRun) { Set-Content -LiteralPath $stampFile -Value $stamp -Encoding ASCII }
    return $torchVariant
}

# ----------------------------------------------------------------------------- .env
function Read-EnvFile([string]$Path) {
    $map = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $map }
    foreach ($l in (Get-Content -LiteralPath $Path)) {
        if ($l -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') { $map[$Matches[1]] = $Matches[2].Trim() }
    }
    return $map
}

function Update-EnvFile([string]$Path, [hashtable]$Values, [string[]]$OverwriteKeys) {
    $lines = New-Object System.Collections.ArrayList
    if (Test-Path -LiteralPath $Path) { foreach ($l in (Get-Content -LiteralPath $Path)) { [void]$lines.Add($l) } }
    $existing = Read-EnvFile $Path
    $append = @()
    foreach ($k in ($Values.Keys | Sort-Object)) {
        $v = $Values[$k]
        if ($existing.ContainsKey($k)) {
            $cur = $existing[$k]
            if ($cur -and ($OverwriteKeys -notcontains $k)) { Write-Info ".env: $k уже задан — не трогаю"; continue }
            if ($cur -eq $v) { continue }
            for ($i = 0; $i -lt $lines.Count; $i++) {
                if ($lines[$i] -match "^\s*$k\s*=") { $lines[$i] = "$k=$v" }
            }
            Write-Info ".env: $k=$v"
        } else {
            $append += "$k=$v"
            Write-Info ".env: + $k=$v"
        }
    }
    if ($append.Count -gt 0) {
        [void]$lines.Add('')
        [void]$lines.Add('# --- added by scripts/setup.ps1 (local paths, no secrets) ---')
        foreach ($a in $append) { [void]$lines.Add($a) }
    }
    if ($DryRun) { Write-Dry "write $Path"; return }
    $enc = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllLines($Path, [string[]]$lines.ToArray(), $enc)
}

# ----------------------------------------------------------------------------- ярлыки
function New-Shortcut([string]$LinkPath, [string]$Target, [string]$WorkDir) {
    if ($DryRun) { Write-Dry "shortcut $LinkPath -> $Target"; return }
    New-Dir ([IO.Path]::GetDirectoryName($LinkPath))
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut($LinkPath)
    $lnk.TargetPath = $Target
    $lnk.WorkingDirectory = $WorkDir
    $lnk.IconLocation = "$Target,0"
    $lnk.Description = 'Oxifide Assistant'
    $lnk.Save()
}


function Invoke-FetchVoiceModel {
    param([string[]]$FetchArgs, [string]$Python)
    $py = $Python
    if (-not $py) { $py = $script:python }
    $cmd = @($FetchVoiceModels) + $FetchArgs + @('--models-dir', $ModelsDir)
    if ($DryRun) { Write-Dry "$py $($cmd -join ' ')"; return 0 }
    return (Invoke-Native $py $cmd -AllowFail)
}

function Save-PiperVoice([string]$Name) {
    $onnx = "ru_RU-$Name-medium"
    Write-Info "Piper $onnx"
    if ($HasFetchVoiceModels -and ($FetchPiperVoices -contains $Name)) {
        $py = Get-VenvPython ([IO.Path]::Combine($RepoRoot, 'modules', 'voice'))
        if (-not (Test-Path -LiteralPath $py)) { $py = $script:python }
        $rc = Invoke-FetchVoiceModel @('--piper', '--voice', $Name) $py
        if ($rc -ne 0) { throw "fetch_voice_models.py --piper --voice $Name завершился с кодом $rc" }
        return
    }
    $hf = 'https://huggingface.co'
    foreach ($ext in @('onnx', 'onnx.json')) {
        Save-Url "$hf/rhasspy/piper-voices/resolve/main/ru/ru_RU/$Name/medium/$onnx.$ext" ([IO.Path]::Combine($ModelsDir, "$onnx.$ext"))
    }
}

function Save-XttsModel {
    if ($HasFetchVoiceModels) {
        $py = Get-VenvPython ([IO.Path]::Combine($RepoRoot, 'modules', 'voice'))
        if (-not (Test-Path -LiteralPath $py)) { $py = $script:python }
        # Согласие уже проверено; передаём и env, и флаг, чтобы скрипт не отказал.
        $prev = $env:COQUI_TOS_AGREED
        $env:COQUI_TOS_AGREED = '1'
        try {
            $rc = Invoke-FetchVoiceModel @('--xtts', '--agree-cpml') $py
        } finally {
            if ($null -eq $prev) { Remove-Item Env:COQUI_TOS_AGREED -ErrorAction SilentlyContinue } else { $env:COQUI_TOS_AGREED = $prev }
        }
        if ($rc -ne 0) { throw "fetch_voice_models.py --xtts завершился с кодом $rc" }
        return
    }
    Write-Info "XTTS-v2 -> $XttsModelDir (~1.9 ГБ; лицензия Coqui CPML — только некоммерческое использование)"
    $hf = 'https://huggingface.co'
    $ok = $false
    $last = $null
    foreach ($repo in $XttsRepos) {
        try {
            foreach ($f in $XttsFiles) {
                Save-Url "$hf/$repo/resolve/main/$f" ([IO.Path]::Combine($XttsModelDir, $f))
            }
            $ok = $true
            break
        } catch {
            $last = $_.Exception.Message
            Write-Warn2 "$repo не скачался: $last"
        }
    }
    if (-not $ok) { throw "XTTS-v2 не скачался: $last" }
    if (-not $DryRun) {
        [IO.File]::WriteAllText(
            ([IO.Path]::Combine($XttsModelDir, 'tos_agreed.txt')),
            'I have read, understood and agreed to the Terms and Conditions.',
            (New-Object System.Text.UTF8Encoding($false)))
    }
}

# ============================================================================= main
$modules = Get-AssistantModuleList
if ($ListModules) {
    foreach ($m in $modules) {
        $reqNames = ($m.Requirements | ForEach-Object { [IO.Path]::GetFileName($_) }) -join ','
        Write-Output ("{0}`tpyproject={1}`textras=[{2}]`tinstall=[{3}]`trequirements=[{4}]`tpackages=[{5}]`ttorch={6}" -f
            $m.Name, $m.HasPyproject, ($m.Extras -join ','), ($m.Install -join ','), $reqNames, ($m.Packages -join ','), $m.NeedsTorch)
    }
    return
}

$transcript = $false
if (-not $DryRun) { New-Dir $LogDir }
$logFile = [IO.Path]::Combine($LogDir, ('setup-{0}.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss')))
if (Test-Path -LiteralPath $LogDir) {
    try { Start-Transcript -LiteralPath $logFile -Force | Out-Null; $transcript = $true } catch { Write-Verbose "transcript: $_" }
}

$exitCode = 0
try {
    Write-Host 'Oxifide-Assistant: установка' -ForegroundColor White
    Write-Info "Репозиторий: $RepoRoot"
    Write-Info "Данные:      $DataDir"
    Write-Info "Модели:      $ModelsDir"
    Write-Info ("Модули:      " + (($modules | ForEach-Object { $_.Name }) -join ', '))
    Write-Info ("PyTorch:     $TorchVersion (cu128 при NVIDIA, иначе cpu)")
    Write-Info ("fetch_voice_models.py: " + $(if ($HasFetchVoiceModels) { 'есть' } else { 'нет (ветка голоса не слита — встроенная загрузка)' }))
    Write-Info ("Piper:       " + (($PiperVoices | ForEach-Object { "ru_RU-$_-medium" }) -join ', '))
    if ($DryRun) { Write-Warn2 'DRY-RUN: ничего не устанавливается и не скачивается' }

    # --- 1. Python ------------------------------------------------------------
    Write-Step "Python $PythonVersionWanted"
    $python = Find-Python311
    if (-not $python -and -not $SkipPrereqs) { Install-Python311; $python = Find-Python311 }
    $script:python = $python
    if ($python) { Write-Ok $python; Add-Result 'Python 3.11' 'OK' $python }
    elseif ($DryRun) { $python = 'python3.11'; Write-Dry 'Python будет установлен'; Add-Result 'Python 3.11' 'DRY' 'будет установлен' }
    else { throw "Python $PythonVersionWanted не найден и не установился. Поставьте его с python.org и запустите установщик снова." }

    # --- 2. .NET ----------------------------------------------------------------
    $needHostBuild = (-not $SkipHostBuild) -and (Test-Path -LiteralPath $HostProject)
    $dotnet = $null
    Write-Step '.NET SDK 8.0'
    if ($needHostBuild) {
        $dotnet = Find-DotNetSdk
        if (-not $dotnet -and -not $SkipPrereqs) { Install-DotNetSdk; $dotnet = Find-DotNetSdk }
        if ($dotnet) { Write-Ok $dotnet; Add-Result '.NET SDK' 'OK' $dotnet }
        elseif ($DryRun) { $dotnet = 'dotnet'; Add-Result '.NET SDK' 'DRY' 'будет установлен' }
        else { Write-Bad '.NET SDK 8 не найден — хост не будет собран'; Add-Result '.NET SDK' 'FAIL' 'не найден' }
    } else { Write-Info 'сборка хоста не нужна (-SkipHostBuild или нет исходников) — пропуск'; Add-Result '.NET SDK' 'SKIP' '' }

    # --- 3. venv модулей ------------------------------------------------------
    $gpu = Get-NvidiaInfo
    Write-Step 'GPU'
    if ($gpu.Present) {
        Write-Ok "NVIDIA: $($gpu.Name) (драйвер $($gpu.Driver))"
        if ($gpu.DriverMajor -gt 0 -and $gpu.DriverMajor -lt $MinNvidiaDriver) {
            Write-Warn2 "Драйвер $($gpu.Driver) старше $MinNvidiaDriver — CUDA 12.8 не заработает. Обновите драйвер NVIDIA (GeForce Experience / nvidia.com)."
        }
    } else { Write-Info 'NVIDIA GPU не найден — PyTorch будет CPU-сборкой' }
    if ($Cpu) { Write-Info '-Cpu: принудительно CPU-сборка PyTorch' }

    $torchVariants = @{}
    foreach ($m in $modules) {
        Write-Step "Модуль $($m.Name)"
        try {
            $tv = Install-ModuleVenv $m $python $gpu
            $torchVariants[$m.Name] = $tv
            Add-Result "venv $($m.Name)" 'OK' (Get-VenvPython $m.Path)
        } catch {
            Write-Bad $_.Exception.Message
            Add-Result "venv $($m.Name)" 'FAIL' $_.Exception.Message
        }
    }

    # --- 4. модели --------------------------------------------------------------
    Write-Step "Модели -> $ModelsDir"
    if ($SkipModels) { Write-Info '-SkipModels — пропуск'; Add-Result 'Модели' 'SKIP' '' }
    else {
        New-Dir $ModelsDir
        $hf = 'https://huggingface.co'
        # faster-whisper: модуль voice берёт <models>\<size>, если такая папка есть (иначе качает сам в <models>\whisper)
        foreach ($size in $WhisperModels) {
            try {
                Write-Info "faster-whisper $size"
                foreach ($f in @('config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt')) {
                    Save-Url "$hf/Systran/faster-whisper-$size/resolve/main/$f" ([IO.Path]::Combine($ModelsDir, $size, $f))
                }
                Add-Result "whisper $size" 'OK' ([IO.Path]::Combine($ModelsDir, $size))
            } catch { Write-Bad $_.Exception.Message; Add-Result "whisper $size" 'FAIL' $_.Exception.Message }
        }
        # Piper: [tts] model в voice.example.toml / voice.toml относительно папки моделей
        if ($HasFetchVoiceModels) { Write-Info "модели TTS: modules/voice/scripts/fetch_voice_models.py (ветка голоса найдена)" }
        else { Write-Info 'fetch_voice_models.py нет — встроенная загрузка Piper (ветка голоса ещё не слита)' }
        foreach ($v in $PiperVoices) {
            try {
                Save-PiperVoice $v
                Add-Result "piper ru_RU-$v-medium" 'OK' ''
            } catch { Write-Bad $_.Exception.Message; Add-Result "piper ru_RU-$v-medium" 'FAIL' $_.Exception.Message }
        }
        # Vosk small-ru (лёгкий офлайн STT / фолбэк)
        try {
            $voskName = 'vosk-model-small-ru-0.22'
            $voskDir = [IO.Path]::Combine($ModelsDir, $voskName)
            Write-Info "Vosk $voskName"
            if (Test-Path -LiteralPath ([IO.Path]::Combine($voskDir, 'am'))) { Write-Info 'есть' }
            else {
                $zip = [IO.Path]::Combine($ModelsDir, "$voskName.zip")
                Save-Url "https://alphacephei.com/vosk/models/$voskName.zip" $zip
                if ($DryRun) { Write-Dry "unzip $zip -> $ModelsDir" }
                else { Expand-Archive -LiteralPath $zip -DestinationPath $ModelsDir -Force; Remove-Item -LiteralPath $zip -Force }
            }
            Add-Result 'vosk small-ru' 'OK' $voskDir
        } catch { Write-Bad $_.Exception.Message; Add-Result 'vosk small-ru' 'FAIL' $_.Exception.Message }
        # XTTS-v2 (coqui). Лицензия Coqui Public Model License: только некоммерческое использование.
        # Не качаем без явного согласия: -AgreeCpml или COQUI_TOS_AGREED=1 (окружение / .env).
        if ($SkipXtts) { Write-Info 'XTTS-v2: -SkipXtts — пропуск'; Add-Result 'XTTS-v2' 'SKIP' 'пропущен по флагу' }
        elseif (-not (Test-CoquiAgreed)) {
            Write-Warn2 'XTTS-v2 не скачивается без согласия с Coqui CPML (https://coqui.ai/cpml, только некоммерческое использование).'
            Write-Warn2 'Повторите с -AgreeCpml или запишите COQUI_TOS_AGREED=1 в .env, затем запустите установщик снова.'
            Add-Result 'XTTS-v2' 'SKIP' 'нет COQUI_TOS_AGREED=1 / -AgreeCpml'
        }
        else {
            try {
                Save-XttsModel
                Add-Result 'XTTS-v2' 'OK' $XttsModelDir
            } catch { Write-Bad $_.Exception.Message; Add-Result 'XTTS-v2' 'FAIL' $_.Exception.Message }
        }
        # openWakeWord: пред-обученные модели кладутся в пакет внутри venv voice (так их ищет wake.py)
        $voice = $modules | Where-Object { $_.Name -eq 'voice' } | Select-Object -First 1
        if ($voice) {
            $vpy = Get-VenvPython $voice.Path
            if ($DryRun -or (Test-Path -LiteralPath $vpy)) {
                $code = Invoke-PyCode $vpy "import openwakeword.utils as u`nu.download_models()`nprint('openWakeWord models ok')" -Label 'oww-download'
                if ($code -eq 0) { Add-Result 'openWakeWord' 'OK' '' } else { Add-Result 'openWakeWord' 'WARN' 'скачаются при первом запуске' }
            }
        }
    }

    # --- 5. .env -----------------------------------------------------------------
    Write-Step '.env'
    $envPath = [IO.Path]::Combine($RepoRoot, '.env')
    $envExample = [IO.Path]::Combine($RepoRoot, '.env.example')
    if (-not (Test-Path -LiteralPath $envPath)) {
        if ($DryRun) { Write-Dry "copy .env.example -> .env" }
        elseif (Test-Path -LiteralPath $envExample) { Copy-Item -LiteralPath $envExample -Destination $envPath; Write-Ok '.env создан из .env.example' }
        else { New-Item -ItemType File -Path $envPath | Out-Null }
    } else { Write-Info '.env уже есть — не затираю (в том числе при -Force), только дописываю недостающие пути' }
    New-Dir $VoiceRefDir
    $envValues = @{
        VA_DATA_DIR       = $DataDir
        VA_MODELS_DIR     = $ModelsDir
        VA_VOICE_REF      = $VoiceRefDir
        VA_VOSK_MODEL_DIR = [IO.Path]::Combine($ModelsDir, 'vosk-model-small-ru-0.22')
        VA_XTTS_MODEL_DIR = $XttsModelDir
    }
    $overwrite = @()
    if ($ModelsDirExplicit) { $overwrite += 'VA_MODELS_DIR', 'VA_VOSK_MODEL_DIR', 'VA_XTTS_MODEL_DIR' }
    if ($PSBoundParameters.ContainsKey('DataDir')) { $overwrite += 'VA_DATA_DIR' }
    if ($AgreeCpml) { $envValues['COQUI_TOS_AGREED'] = '1'; $overwrite += 'COQUI_TOS_AGREED' }
    Update-EnvFile $envPath $envValues $overwrite
    $readme = [IO.Path]::Combine($VoiceRefDir, 'README.txt')
    if (-not $DryRun -and -not (Test-Path -LiteralPath $readme)) {
        Set-Content -LiteralPath $readme -Encoding UTF8 -Value @(
            'Сюда можно положить СВОЙ референс голоса (wav) или свою обученную модель голоса.',
            'Путь задан в .env как VA_VOICE_REF. Установщик ничего сюда не скачивает.',
            'Не кладите аудио, на которое у вас нет прав (например, извлечённое из игр).')
    }
    $envNow = Read-EnvFile $envPath
    $missingKeys = @('NVIDIA_API_KEY', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY') | Where-Object { -not $envNow[$_] }
    if ($missingKeys.Count -eq 3) { Add-Result '.env' 'WARN' "впишите хотя бы один ключ в $envPath (NVIDIA_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY)" }
    else { Add-Result '.env' 'OK' $envPath }

    # --- 6. хост -------------------------------------------------------------------
    Write-Step 'Хост (Avalonia)'
    $hostExeName = if ($script:OnWindows) { 'VoiceAssistant.Host.exe' } else { 'VoiceAssistant.Host' }
    $hostExe = [IO.Path]::Combine($HostPublishDir, $hostExeName)
    if ($needHostBuild -and $dotnet) {
        $rid = if ($script:OnWindows) { 'win-x64' } else { 'linux-x64' }
        $upToDate = $false
        if ((Test-Path -LiteralPath $hostExe) -and -not $Force) {
            $exeTime = (Get-Item -LiteralPath $hostExe).LastWriteTimeUtc
            $newest = Get-ChildItem -LiteralPath ([IO.Path]::Combine($RepoRoot, 'host', 'src')) -Recurse -File |
                Where-Object { $_.FullName -notmatch '[\\/](bin|obj)[\\/]' } |
                Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
            if ($newest -and $newest.LastWriteTimeUtc -le $exeTime) { $upToDate = $true }
        }
        if ($upToDate) { Write-Ok 'хост уже собран и не менялся' ; Add-Result 'Хост' 'OK' $hostExe }
        else {
            # SDK 8.0: если в корне есть global.json (канон репо) — публикуем из корня; иначе временный pin вне репо.
            $pinDir = $null
            $globalJson = [IO.Path]::Combine($RepoRoot, 'global.json')
            if (Test-Path -LiteralPath $globalJson) { Push-Location -LiteralPath $RepoRoot }
            else {
                $pinDir = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'oxifide-sdk8')
                New-Dir $pinDir
                if (-not $DryRun) {
                    [IO.File]::WriteAllText([IO.Path]::Combine($pinDir, 'global.json'),
                        '{ "sdk": { "version": "8.0.100", "rollForward": "latestFeature", "allowPrerelease": false } }',
                        (New-Object System.Text.UTF8Encoding($false)))
                    Push-Location -LiteralPath $pinDir
                }
            }
            try {
                [void](Invoke-Native $dotnet @('publish', $HostProject, '-c', 'Release', '-r', $rid, '--self-contained', 'true',
                        '-o', $HostPublishDir, '-p:DebugType=None', '-nologo'))
                Add-Result 'Хост' 'OK' $hostExe
            } catch { Write-Bad $_.Exception.Message; Add-Result 'Хост' 'FAIL' $_.Exception.Message }
            finally { if ((Test-Path -LiteralPath $globalJson) -or ($pinDir -and -not $DryRun)) { Pop-Location } }
        }
    } elseif (Test-Path -LiteralPath $hostExe) { Write-Ok "готовый хост: $hostExe"; Add-Result 'Хост' 'OK' $hostExe }
    elseif ($needHostBuild) { Add-Result 'Хост' 'FAIL' 'нет .NET SDK' }
    else { Add-Result 'Хост' 'SKIP' '' }

    if ($script:OnWindows -and -not $NoShortcut) {
        if ((Test-Path -LiteralPath $hostExe) -or $DryRun) {
            try {
                $desktop = [Environment]::GetFolderPath('Desktop')
                $programs = [Environment]::GetFolderPath('Programs')
                New-Shortcut ([IO.Path]::Combine($desktop, 'Oxifide Assistant.lnk')) $hostExe $HostPublishDir
                New-Shortcut ([IO.Path]::Combine($programs, 'Oxifide Assistant.lnk')) $hostExe $HostPublishDir
                Add-Result 'Ярлыки' 'OK' 'рабочий стол + меню Пуск'
            } catch { Write-Bad $_.Exception.Message; Add-Result 'Ярлыки' 'WARN' $_.Exception.Message }
        }
    }

    # --- 7. проверка ---------------------------------------------------------------
    Write-Step 'Проверка'
    foreach ($m in $modules) {
        $vpy = Get-VenvPython $m.Path
        if (-not $DryRun -and -not (Test-Path -LiteralPath $vpy)) { Add-Result "import $($m.Name)" 'FAIL' 'нет venv'; continue }
        $imports = @('mcp') + $m.Packages
        if ($m.Name -eq 'voice') { $imports += 'faster_whisper', 'piper', 'openwakeword', 'webrtcvad', 'sounddevice', 'numpy', 'torch', 'torchaudio' }
        $rc = Invoke-PyCode $vpy $ImportCheckPy $imports -Label "import-$($m.Name)"
        if ($rc -eq 0) { Add-Result "import $($m.Name)" 'OK' ($imports -join ', ') } else { Add-Result "import $($m.Name)" 'FAIL' ($imports -join ', ') }

        if ($m.NeedsTorch) {
            $want = $torchVariants[$m.Name]
            if ($DryRun) { Add-Result "torch.cuda ($($m.Name))" 'DRY' "будет проверена сборка $want" }
            else {
                $rc = Invoke-PyCode $vpy $TorchCheckPy -Label 'torch-check'
                if ($rc -eq 0) { Add-Result "torch.cuda ($($m.Name))" 'OK' 'CUDA доступна' }
                elseif ($want -eq 'cu128') { Add-Result "torch.cuda ($($m.Name))" 'WARN' 'GPU есть, но torch.cuda недоступна: обновите драйвер NVIDIA (>= 570) и перезапустите установщик' }
                else { Add-Result "torch.cuda ($($m.Name))" 'INFO' 'CPU-сборка' }
            }
        }
    }
    if (-not $SkipModels -and -not $DryRun) {
        $need = @()
        foreach ($s in $WhisperModels) { $need += [IO.Path]::Combine($ModelsDir, $s, 'model.bin') }
        foreach ($v in $PiperVoices) { $need += [IO.Path]::Combine($ModelsDir, "ru_RU-$v-medium.onnx"), [IO.Path]::Combine($ModelsDir, "ru_RU-$v-medium.onnx.json") }
        $need += [IO.Path]::Combine($ModelsDir, 'vosk-model-small-ru-0.22', 'am')
        if ((-not $SkipXtts) -and (Test-CoquiAgreed)) { $need += [IO.Path]::Combine($XttsModelDir, 'model.pth') }
        $missing = @($need | Where-Object { -not (Test-Path -LiteralPath $_) })
        if ($missing.Count -eq 0) { Add-Result 'Модели на месте' 'OK' "$($need.Count) файлов/папок" }
        else { Add-Result 'Модели на месте' 'FAIL' ('нет: ' + ($missing -join '; ')) }
    }
} catch {
    Write-Bad $_.Exception.Message
    Add-Result 'Установка' 'FAIL' $_.Exception.Message
} finally {
    Write-Host ''
    Write-Host '==================== Итог ====================' -ForegroundColor White
    foreach ($r in $script:Results) {
        $color = switch ($r.Status) { 'OK' { 'Green' } 'FAIL' { 'Red' } 'WARN' { 'Yellow' } default { 'Gray' } }
        Write-Host ('  {0,-5} {1,-28} {2}' -f $r.Status, $r.Step, $r.Detail) -ForegroundColor $color
    }
    if ($script:Failed) {
        $exitCode = 1
        Write-Host ''
        Write-Host 'Есть ошибки. Исправьте их (см. выше) и запустите установщик снова — готовое он пропустит.' -ForegroundColor Red
    } else {
        Write-Host ''
        Write-Host 'Готово. Запуск: ярлык "Oxifide Assistant" на рабочем столе.' -ForegroundColor Green
        Write-Host 'Ключи облачных моделей впишите в .env в папке установки (хватит одного из трёх).'
    }
    if ($transcript) { try { Stop-Transcript | Out-Null } catch { Write-Verbose 'transcript stop' }; Write-Host "Лог: $logFile" }
}
exit $exitCode
