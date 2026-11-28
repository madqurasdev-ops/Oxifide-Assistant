<#
.SYNOPSIS
  E01 - установка и первый запуск: предусловия, первый/повторный scripts\setup.ps1, torch 2.8.0+cu128 на RTX 5060, tray.png, хост, иконка в трее, сборка Setup.exe (по флагу).
.DESCRIPTION
  Windows PowerShell 5.1. Описание шагов и ожидаемый результат: SCENARIO.md. Контракт результата: ..\README.md.
  Результат: <OutDir>\E01-install-result.json (+ E01-install.log и артефакты). Код возврата: 0 - нет FAIL; 1 - есть FAIL; 2 - ошибка запуска.
  Первый запуск setup.ps1 долгий (10-40 минут: torch cu128 несколько ГБ + модели). Чистая установка (-CleanInstall = setup.ps1 -Force) РАЗРУШИТЕЛЬНА:
  пересоздаёт venv и пересобирает хост - только если явно попросили.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\E01-install.ps1 -RepoRoot C:\Oxifide-Assistant
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\E01-install.ps1 -RepoRoot C:\Oxifide-Assistant -SkipCleanInstall -NonInteractive
#>
[CmdletBinding()]
param(
    [string]$RepoRoot,
    [string]$OutDir,
    # Без вопросов: E01.07 (иконка в трее) остаётся MANUAL.
    [switch]$NonInteractive,
    # Не запускать первый setup.ps1 (E01.02 = SKIP): берём уже установленное.
    [switch]$SkipCleanInstall,
    # Чистая установка: setup.ps1 -Force (пересоздаёт venv, переустанавливает пакеты, пересобирает хост). Разрушительно, только явно.
    [switch]$CleanInstall,
    # Передать setup.ps1 флаг -SkipXtts (не качать XTTS-v2, ~1.9 ГБ). XTTS проверяет сценарий E05 кодера.
    [switch]$SkipXtts,
    # Передать setup.ps1 флаг -AgreeCpml: согласие с лицензией Coqui CPML (только некоммерческое использование) - без него (и без COQUI_TOS_AGREED=1 в .env/окружении)
    # установщик XTTS-v2 НЕ качает (строка итога SKIP). Решение о согласии принимает MadQura, скрипт сам флаг не ставит.
    [switch]$AgreeCpml,
    # Путь к setup.ps1. По умолчанию <RepoRoot>\scripts\setup.ps1.
    [string]$SetupScript,
    # Закреплённая версия torch (ожидается 2.8.0+cu128). Передаётся setup.ps1 -TorchVersion, если такой параметр есть.
    [string]$TorchVersion = '2.8.0',
    # Подстрока имени GPU (устройство 5060). Пусто - не проверять.
    [string]$WantDevice = '5060',
    # Минимальная версия драйвера NVIDIA (CUDA 12.8).
    [int]$MinDriver = 570,
    # Минимум свободного места на диске репозитория и моделей, ГБ.
    [int]$MinFreeGb = 20,
    # Таймаут одного запуска setup.ps1, минут.
    [int]$SetupTimeoutMin = 90,
    # Повторный setup.ps1 должен уложиться в столько минут.
    [int]$RepeatMaxMinutes = 10,
    # Путь к хосту. По умолчанию host\publish\VoiceAssistant.Host.exe.
    [string]$HostExe,
    # Сколько секунд хост должен прожить (E01.06).
    [int]$HostAliveSeconds = 20,
    # Порог RAM хоста в простое без модулей, МБ (E01.06).
    [int]$HostIdleRamLimitMb = 200,
    # Собрать Setup.exe через Inno Setup (E01.08). Без флага шаг SKIP.
    [switch]$BuildInstaller
)

$ErrorActionPreference = 'Stop'
. ([IO.Path]::Combine($PSScriptRoot, '..', 'common', 'E2e.ps1'))

$paramRecord = @{
    SkipCleanInstall = [bool]$SkipCleanInstall; CleanInstall = [bool]$CleanInstall; SkipXtts = [bool]$SkipXtts; AgreeCpml = [bool]$AgreeCpml
    TorchVersion = $TorchVersion; WantDevice = $WantDevice; MinDriver = $MinDriver; MinFreeGb = $MinFreeGb
    SetupTimeoutMin = $SetupTimeoutMin; RepeatMaxMinutes = $RepeatMaxMinutes; HostAliveSeconds = $HostAliveSeconds
    HostIdleRamLimitMb = $HostIdleRamLimitMb; BuildInstaller = [bool]$BuildInstaller
}
$ctx = Initialize-E2e -Scenario 'E01-install' -RepoRoot $RepoRoot -OutDir $OutDir -NonInteractive:$NonInteractive -Params $paramRecord
if (-not $ctx.RepoRoot) {
    Write-Host 'Не найден RepoRoot (нужны host\modules.json и modules\). Укажите -RepoRoot.' -ForegroundColor Red
    exit 2
}
$root = $ctx.RepoRoot
if (-not $SetupScript) { $SetupScript = [IO.Path]::Combine($root, 'scripts', 'setup.ps1') }
$script:E01 = @{ Host = $null; FirstSetupSeconds = $null; SetupParams = @() }

# ----------------------------------------------------------------------------- вспомогательное

function Get-E01SetupParams {
    # Имена параметров setup.ps1 (из AST): передаём только то, что установщик реально принимает.
    if (-not (Test-Path -LiteralPath $SetupScript)) { return @() }
    $tokens = $null; $errs = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($SetupScript, [ref]$tokens, [ref]$errs)
    if (-not $ast -or -not $ast.ParamBlock) { return @() }
    return @($ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath })
}

function Get-E01WindowsPowerShell {
    $p = [IO.Path]::Combine($env:SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    if (Test-Path -LiteralPath $p) { return $p }
    return 'powershell.exe'
}

function Get-E01ModelsDir {
    $d = [Environment]::GetEnvironmentVariable('VA_MODELS_DIR')
    if (-not $d) { $d = $ctx.Env['VA_MODELS_DIR'] }
    if ($d) { return [Environment]::ExpandEnvironmentVariables($d) }
    return [IO.Path]::Combine((Get-E2eDataDir), 'models')
}

function Get-E01HostExe {
    if ($HostExe) { return $HostExe }
    return [IO.Path]::Combine($root, 'host', 'publish', 'VoiceAssistant.Host.exe')
}

function Get-E01Fingerprint {
    # Отпечаток установки: штампы venv, ключевые модели, хост, .env (для проверки идемпотентности).
    $fp = [ordered]@{}
    foreach ($d in (Get-ChildItem -LiteralPath ([IO.Path]::Combine($root, 'modules')) -Directory -ErrorAction SilentlyContinue)) {
        $stamp = [IO.Path]::Combine($d.FullName, '.venv', '.oxifide-setup.stamp')
        if (Test-Path -LiteralPath $stamp) { $fp['stamp:' + $d.Name] = (Get-Item -LiteralPath $stamp).LastWriteTimeUtc.Ticks }
        $py = Get-E2eModulePython -Module $d.Name
        if (Test-Path -LiteralPath $py) { $fp['venv-python:' + $d.Name] = (Get-Item -LiteralPath $py).LastWriteTimeUtc.Ticks }
    }
    $md = Get-E01ModelsDir
    $files = @('base\model.bin', 'small\model.bin', 'xtts_v2\model.pth', 'xtts-v2\model.pth')
    foreach ($onnx in @(Get-ChildItem -LiteralPath $md -Filter '*.onnx' -File -ErrorAction SilentlyContinue)) { $files += $onnx.Name }
    foreach ($f in $files) {
        $p = [IO.Path]::Combine($md, $f)
        if (Test-Path -LiteralPath $p) { $i = Get-Item -LiteralPath $p; $fp['model:' + $f] = ('{0}/{1}' -f $i.Length, $i.LastWriteTimeUtc.Ticks) }
    }
    $he = Get-E01HostExe
    if (Test-Path -LiteralPath $he) { $fp['host-exe'] = (Get-Item -LiteralPath $he).LastWriteTimeUtc.Ticks }
    $envp = [IO.Path]::Combine($root, '.env')
    if (Test-Path -LiteralPath $envp) { $fp['.env'] = (Get-FileHash -LiteralPath $envp -Algorithm SHA256).Hash }
    return $fp
}

function Compare-E01Fingerprint {
    param($Before, $After)
    $diff = New-Object System.Collections.ArrayList
    foreach ($k in $Before.Keys) {
        if (-not $After.Contains($k)) { [void]$diff.Add($k + ': исчез'); continue }
        if ([string]$Before[$k] -ne [string]$After[$k]) { [void]$diff.Add($k + ': изменился') }
    }
    foreach ($k in $After.Keys) { if (-not $Before.Contains($k)) { [void]$diff.Add($k + ': появился') } }
    return @($diff)
}

function Invoke-E01Setup {
    param([string]$Name, [switch]$Force)
    $ps = Get-E01WindowsPowerShell
    $sp = @($script:E01.SetupParams)
    $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $SetupScript)
    if ($SkipXtts -and ($sp -contains 'SkipXtts')) { $a += '-SkipXtts' }
    if ($AgreeCpml -and ($sp -contains 'AgreeCpml')) { $a += '-AgreeCpml' }
    if ($TorchVersion -and ($sp -contains 'TorchVersion')) { $a += @('-TorchVersion', $TorchVersion) }
    if ($Force -and ($sp -contains 'Force')) { $a += '-Force' }
    Write-E2eLog ('запуск: {0} {1}' -f $ps, ($a -join ' '))
    $started = Get-Date
    $r = Invoke-E2eProcess -File $ps -Arguments $a -Name $Name -TimeoutSec ($SetupTimeoutMin * 60) -WorkDir $root -Tail -OemOutput
    $rows = New-Object System.Collections.ArrayList
    foreach ($line in ($r.Stdout -split "`r?`n")) {
        if ($line -match '^\s+(OK|FAIL|WARN|SKIP|INFO|DRY)\s+(\S.*)$') { [void]$rows.Add(@{ Status = $Matches[1]; Text = $Matches[2].Trim() }) }
    }
    $logCopy = $null
    $logDir = Get-E2eLogDir
    if (Test-Path -LiteralPath $logDir) {
        $lf = Get-ChildItem -LiteralPath $logDir -Filter 'setup-*.log' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -ge $started.AddMinutes(-1) } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($lf) {
            $dest = [IO.Path]::Combine($ctx.OutDir, ($Name + '.setup-log.txt'))
            [IO.File]::WriteAllText($dest, (Mask-E2eText ([IO.File]::ReadAllText($lf.FullName))), (New-Object Text.UTF8Encoding($false)))
            $logCopy = ($Name + '.setup-log.txt')
        }
    }
    return @{ Run = $r; Rows = @($rows); LogCopy = $logCopy; Started = $started }
}

function Test-E01Url {
    param([string]$Url)
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $req = [Net.WebRequest]::Create($Url)
        $req.Method = 'HEAD'
        $req.Timeout = 8000
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    }
    catch [Net.WebException] { if ($_.Exception.Response) { return $true } else { return $false } }
    catch { return $false }
}

function Stop-E01Host {
    if ($script:E01.Host -and -not $script:E01.Host.HasExited) {
        Write-E2eLog ('останавливаю хост PID {0}' -f $script:E01.Host.Id)
        Stop-E2eProcessTree -ProcessId $script:E01.Host.Id
    }
    $script:E01.Host = $null
}

# ----------------------------------------------------------------------------- прогон

try {
    $script:E01.SetupParams = Get-E01SetupParams
    Register-E2eCleanup -Name 'host' -Action { Stop-E01Host }

    # ------------------------------------------------------------------------- E01.01
    Invoke-E2eStep -Id 'E01.01' -Kind AUTO -Title 'Предусловия: Windows, драйвер NVIDIA >= 570, GPU 5060, место на диске, сеть, Python 3.11/.NET 8 (инфо)' `
        -Expected 'драйвер >= 570 и в имени GPU есть "5060"; свободно >= 20 ГБ; доступны download.pytorch.org и huggingface.co; Python 3.11 и .NET 8 могут отсутствовать (поставит setup.ps1)' -Body {
        if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'не Windows: сценарий E01 для Windows 10/11') }
        $errs = New-Object System.Collections.ArrayList
        $info = New-Object System.Collections.ArrayList
        $metrics = @{}
        # GPU
        $smi = (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue)
        $smiPath = $null
        if ($smi) { $smiPath = $smi.Source }
        else {
            foreach ($c in @([IO.Path]::Combine($env:SystemRoot, 'System32', 'nvidia-smi.exe'), [IO.Path]::Combine($env:ProgramFiles, 'NVIDIA Corporation', 'NVSMI', 'nvidia-smi.exe'))) { if (Test-Path -LiteralPath $c) { $smiPath = $c } }
        }
        if (-not $smiPath) { [void]$errs.Add('nvidia-smi не найден (драйвер NVIDIA не установлен?)') }
        else {
            $r = Invoke-E2eProcess -File $smiPath -Arguments @('--query-gpu=driver_version,name', '--format=csv,noheader') -Name 'e0101-nvidia-smi' -TimeoutSec 30
            $line = ($r.Stdout -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
            if ($r.ExitCode -ne 0 -or -not $line) { [void]$errs.Add('nvidia-smi rc=' + $r.ExitCode + ' ' + $r.Stderr.Trim()) }
            else {
                $parts = $line -split ',', 2
                $drv = $parts[0].Trim(); $gname = $parts[1].Trim()
                $metrics['driver'] = $drv; $metrics['gpu'] = $gname
                [void]$info.Add(('GPU "{0}", драйвер {1}' -f $gname, $drv))
                $major = 0
                if ($drv -match '^(\d+)') { $major = [int]$Matches[1] }
                if ($major -lt $MinDriver) { [void]$errs.Add(('драйвер {0} < {1} (нужен для CUDA 12.8)' -f $drv, $MinDriver)) }
                if ($WantDevice -and ($gname -notmatch [regex]::Escape($WantDevice))) { [void]$errs.Add(('в имени GPU нет "{0}"' -f $WantDevice)) }
            }
        }
        # диск
        foreach ($p in @($root, (Get-E01ModelsDir)) | Select-Object -Unique) {
            try {
                $di = New-Object IO.DriveInfo([IO.Path]::GetPathRoot($p))
                $gb = [math]::Round($di.AvailableFreeSpace / 1GB, 1)
                $metrics['free_gb_' + $di.Name.Substring(0, 1)] = $gb
                [void]$info.Add(('диск {0} свободно {1} ГБ' -f $di.Name, $gb))
                if ($gb -lt $MinFreeGb) { [void]$errs.Add(('на {0} свободно {1} ГБ < {2} ГБ' -f $di.Name, $gb, $MinFreeGb)) }
            } catch { [void]$info.Add('диск для ' + $p + ' не определён') }
        }
        # сеть (нужна только если будет установка)
        foreach ($u in @('https://download.pytorch.org/whl/cu128/', 'https://huggingface.co/')) {
            $ok = Test-E01Url $u
            [void]$info.Add(($u + ' ' + $(if ($ok) { 'доступен' } else { 'НЕдоступен' })))
            if (-not $ok -and -not $SkipCleanInstall) { [void]$errs.Add('нет доступа к ' + $u) }
        }
        # Python / .NET - только информация
        $py = $null
        foreach ($c in @(@('py', '-3.11'), @('python'))) {
            $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
            if (-not $cmd) { continue }
            $ex = @(); if ($c.Count -gt 1) { $ex = @($c[1]) }
            try { $v = (& $cmd.Source @ex --version 2>&1 | Out-String).Trim(); if ($v -match 'Python 3\.11') { $py = $v; break } } catch { Write-Verbose 'python-проверка' }
        }
        if ($py) { [void]$info.Add($py) } else { [void]$info.Add('Python 3.11 не найден (setup.ps1 поставит сам)') }
        $dn = Get-Command dotnet -ErrorAction SilentlyContinue
        if ($dn) {
            try { $sdks = (& $dn.Source --list-sdks 2>&1 | Out-String).Trim(); if ($sdks -match '(?m)^8\.') { [void]$info.Add('.NET SDK 8 есть') } else { [void]$info.Add('.NET SDK 8 не найден (setup.ps1 поставит, если нужна сборка хоста)') } } catch { Write-Verbose 'dotnet-проверка' }
        } else { [void]$info.Add('dotnet не найден (setup.ps1 поставит при необходимости)') }
        if (-not (Test-Path -LiteralPath $SetupScript)) { [void]$errs.Add('нет установщика: ' + $SetupScript) }
        else { [void]$info.Add('setup.ps1: параметры ' + ($script:E01.SetupParams -join ',')) }
        if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail (($errs -join '; ') + ' || ' + ($info -join '; ')) -Metrics $metrics) }
        return (New-StepResult -Status PASS -Detail ($info -join '; ') -Metrics $metrics)
    }

    # ------------------------------------------------------------------------- E01.02
    Invoke-E2eStep -Id 'E01.02' -Kind AUTO -Title 'Первый setup.ps1 (venv модулей, torch cu128, модели, .env, хост)' `
        -Expected 'rc=0; в итоговой таблице нет строк FAIL; созданы venv всех модулей; для CleanInstall - setup.ps1 -Force' -Body {
        if ($SkipCleanInstall) { return (New-StepResult -Status SKIP -Detail '-SkipCleanInstall: используем уже установленное') }
        if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'не Windows') }
        if (-not (Test-Path -LiteralPath $SetupScript)) { return (New-StepResult -Status FAIL -Detail ('нет ' + $SetupScript)) }
        if ($CleanInstall -and -not ($script:E01.SetupParams -contains 'Force')) { return (New-StepResult -Status FAIL -Detail 'запрошена чистая установка, но у setup.ps1 нет параметра -Force') }
        $r = Invoke-E01Setup -Name 'e0102-setup' -Force:$CleanInstall
        $script:E01.FirstSetupSeconds = $r.Run.Seconds
        $fails = @($r.Rows | Where-Object { $_.Status -eq 'FAIL' } | ForEach-Object { $_.Text })
        $warns = @($r.Rows | Where-Object { $_.Status -eq 'WARN' } | ForEach-Object { $_.Text })
        $xttsRow = @($r.Rows | Where-Object { $_.Text -match '^XTTS' } | ForEach-Object { $_.Status + ' ' + $_.Text }) -join ' '
        $torchBad = @($r.Rows | Where-Object { $_.Text -match '^torch\.cuda' -and $_.Status -ne 'OK' } | ForEach-Object { $_.Status + ' ' + $_.Text })
        if ($WantDevice -and $torchBad.Count -gt 0) { $fails = @($fails) + @('torch.cuda не OK на машине с GPU: ' + ($torchBad -join ' | ')) }
        $art = @((Get-E2eRelPath $r.Run.StdoutPath))
        if ($r.LogCopy) { $art += $r.LogCopy }
        $metrics = @{ seconds = $r.Run.Seconds; summary_rows = $r.Rows.Count; fails = $fails.Count; warns = $warns.Count }
        $detail = ('rc={0}, {1} c, строк итога {2}, WARN {3}{4}; XTTS: {5}' -f $r.Run.ExitCode, $r.Run.Seconds, $r.Rows.Count, $warns.Count, $(if ($CleanInstall) { ', режим -Force' } else { '' }), $(if ($xttsRow) { $xttsRow } else { 'нет строки в итоге' }))
        if ($warns.Count -gt 0) { $detail = $detail + ' [WARN: ' + ($warns -join ' | ') + ']' }
        if ($r.Run.TimedOut) { return (New-StepResult -Status FAIL -Detail ($detail + ' | таймаут ' + $SetupTimeoutMin + ' мин') -Artifacts $art -Metrics $metrics) }
        if ($r.Run.ExitCode -ne 0 -or $fails.Count -gt 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | FAIL: ' + ($fails -join ' | ')) -Artifacts $art -Metrics $metrics) }
        if ($r.Rows.Count -eq 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | не удалось разобрать итоговую таблицу setup.ps1') -Artifacts $art -Metrics $metrics) }
        return (New-StepResult -Status PASS -Detail $detail -Artifacts $art -Metrics $metrics)
    }

    # ------------------------------------------------------------------------- E01.03
    Invoke-E2eStep -Id 'E01.03' -Kind AUTO -Title 'Повторный setup.ps1 без -Force: идемпотентность (venv/модели/хост/.env не тронуты)' `
        -Expected ('rc=0; быстрее первого и <= {0} мин; в логе "уже установлены" для модулей; штампы venv, модели, host.exe и .env не менялись' -f $RepeatMaxMinutes) -Body {
        if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'не Windows') }
        if (-not (Test-Path -LiteralPath $SetupScript)) { return (New-StepResult -Status FAIL -Detail ('нет ' + $SetupScript)) }
        $before = Get-E01Fingerprint
        if ($before.Count -eq 0) { return (New-StepResult -Status FAIL -Detail 'нет установленных venv/моделей: нечего проверять на идемпотентность (сначала E01.02)') }
        $r = Invoke-E01Setup -Name 'e0103-setup-repeat'
        $after = Get-E01Fingerprint
        $diff = @(Compare-E01Fingerprint -Before $before -After $after)
        $fails = @($r.Rows | Where-Object { $_.Status -eq 'FAIL' } | ForEach-Object { $_.Text })
        $already = @(($r.Run.Stdout -split "`r?`n") | Where-Object { $_ -match 'уже установлены|уже собран|уже есть' }).Count
        $art = @((Get-E2eRelPath $r.Run.StdoutPath))
        if ($r.LogCopy) { $art += $r.LogCopy }
        $metrics = @{ seconds = $r.Run.Seconds; already_lines = $already; changed = $diff.Count }
        if ($script:E01.FirstSetupSeconds) { $metrics['first_seconds'] = $script:E01.FirstSetupSeconds }
        $detail = ('rc={0}, {1} c (первый: {2}), строк "уже ..." {3}, изменений отпечатка {4}' -f $r.Run.ExitCode, $r.Run.Seconds, $script:E01.FirstSetupSeconds, $already, $diff.Count)
        $errs = New-Object System.Collections.ArrayList
        if ($r.Run.TimedOut) { [void]$errs.Add('таймаут') }
        if ($r.Run.ExitCode -ne 0) { [void]$errs.Add('rc=' + $r.Run.ExitCode) }
        if ($fails.Count -gt 0) { [void]$errs.Add('FAIL: ' + ($fails -join ' | ')) }
        if ($diff.Count -gt 0) { [void]$errs.Add('тронуто при повторе: ' + ($diff -join ', ')) }
        if ($r.Run.Seconds -gt ($RepeatMaxMinutes * 60)) { [void]$errs.Add(('дольше {0} мин' -f $RepeatMaxMinutes)) }
        if ($script:E01.FirstSetupSeconds -and $r.Run.Seconds -ge $script:E01.FirstSetupSeconds) { [void]$errs.Add('не быстрее первого запуска') }
        if ($already -eq 0) { [void]$errs.Add('в выводе нет ни одной строки "уже установлены/собран/есть" - признак повторной полной установки') }
        if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | ' + ($errs -join '; ')) -Artifacts $art -Metrics $metrics) }
        return (New-StepResult -Status PASS -Detail $detail -Artifacts $art -Metrics $metrics)
    }

    # ------------------------------------------------------------------------- E01.04
    Invoke-E2eStep -Id 'E01.04' -Kind AUTO -Title 'voice venv: torch 2.8.0+cu128, CUDA доступна, RTX 5060 (sm_120), тензор на GPU' `
        -Expected ('torch.__version__ начинается с {0} и содержит +cu128; torch.cuda.is_available()=True; имя устройства содержит "{1}"; capability 12.0; матричное умножение на cuda верно' -f $TorchVersion, $WantDevice) -Body {
        if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'не Windows') }
        $py = Get-E2eModulePython -Module 'voice'
        if (-not (Test-Path -LiteralPath $py)) { return (New-StepResult -Status FAIL -Detail ('нет venv voice: ' + $py)) }
        $helper = [IO.Path]::Combine($script:E2eKitRoot, 'common', 'torch_check.py')
        $out = [IO.Path]::Combine($ctx.OutDir, 'e0104-torch.json')
        $a = @($helper, '--want-version', $TorchVersion, '--want-cuda-tag', 'cu128', '--out', $out)
        if ($WantDevice) { $a += @('--want-device', $WantDevice, '--want-capability', '12.0') }
        $r = Invoke-E2eProcess -File $py -Arguments $a -Name 'e0104-torch' -TimeoutSec 180
        $doc = Read-E2eJsonFile -Path $out
        if (-not $doc) { return (New-StepResult -Status FAIL -Detail ('torch_check.py не дал JSON: rc=' + $r.ExitCode + ' ' + $r.Stderr.Trim())) }
        if ($doc.error) { return (New-StepResult -Status FAIL -Detail $doc.error -Artifacts @('e0104-torch.json')) }
        $detail = ('torch {0} (CUDA {1}), cuda_available={2}, устройство "{3}", capability {4}' -f $doc.torch, $doc.torch_cuda, $doc.cuda_available, $doc.device, $doc.capability)
        if (-not $doc.ok) {
            $why = (@($doc.failed) -join '; ')
            if ($why -match 'version pin') { $why = $why + ' [пин torch 2.8.0+cu128 в установщике не сработал: проверьте -TorchVersion/ветку installer-windows-v2]' }
            return (New-StepResult -Status FAIL -Detail ($detail + ' | ' + $why) -Artifacts @('e0104-torch.json') -Metrics @{ torch = $doc.torch })
        }
        return (New-StepResult -Status PASS -Detail $detail -Artifacts @('e0104-torch.json') -Metrics @{ torch = $doc.torch; device = $doc.device })
    }

    # ------------------------------------------------------------------------- E01.05
    Invoke-E2eStep -Id 'E01.05' -Kind AUTO -Title 'Ассет трея tray.png на месте и вшит в сборку хоста' `
        -Expected 'есть host\src\VoiceAssistant.Host\Assets\tray.png (или host\Assets\tray.png), это PNG; в host\publish\VoiceAssistant.Host.dll есть ресурс tray.png (иначе хост падает FileNotFoundException)' -Body {
        $cands = @([IO.Path]::Combine($root, 'host', 'src', 'VoiceAssistant.Host', 'Assets', 'tray.png'), [IO.Path]::Combine($root, 'host', 'Assets', 'tray.png'), [IO.Path]::Combine($root, 'host', 'publish', 'Assets', 'tray.png'))
        $found = @($cands | Where-Object { Test-Path -LiteralPath $_ })
        $errs = New-Object System.Collections.ArrayList
        $info = New-Object System.Collections.ArrayList
        if ($found.Count -eq 0) { [void]$errs.Add('tray.png не найден: ' + ($cands -join ' | ')) }
        else {
            $b = [IO.File]::ReadAllBytes($found[0])
            $isPng = ($b.Length -gt 8 -and $b[0] -eq 0x89 -and $b[1] -eq 0x50 -and $b[2] -eq 0x4E -and $b[3] -eq 0x47)
            [void]$info.Add(('{0} ({1} байт, PNG={2})' -f $found[0], $b.Length, $isPng))
            if (-not $isPng -or $b.Length -lt 100) { [void]$errs.Add('tray.png не похож на PNG') }
        }
        $dll = [IO.Path]::Combine($root, 'host', 'publish', 'VoiceAssistant.Host.dll')
        if (Test-Path -LiteralPath $dll) {
            $s = [Text.Encoding]::GetEncoding(28591).GetString([IO.File]::ReadAllBytes($dll))
            if ($s.IndexOf('tray.png', [StringComparison]::OrdinalIgnoreCase) -ge 0) { [void]$info.Add('ресурс tray.png есть в VoiceAssistant.Host.dll') }
            else { [void]$errs.Add('в host\publish\VoiceAssistant.Host.dll нет ресурса tray.png (пересоберите хост)') }
        }
        else { [void]$info.Add('host\publish не собран - вшитость ассета не проверена (E01.06 это покажет)') }
        if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail (($errs -join '; ') + ' || ' + ($info -join '; '))) }
        return (New-StepResult -Status PASS -Detail ($info -join '; '))
    }

    # ------------------------------------------------------------------------- E01.06
    Invoke-E2eStep -Id 'E01.06' -Kind AUTO -Title 'Запуск хоста: жив N секунд, RAM в простое < 200 МБ, лог хоста пишется' `
        -Expected ('процесс VoiceAssistant.Host живёт >= {0} c; WorkingSet хоста < {1} МБ (процессов va_* нет: autostart=false); в host-YYYYMMDD.log есть "[host] start"' -f $HostAliveSeconds, $HostIdleRamLimitMb) -Body {
        if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'не Windows') }
        $exe = Get-E01HostExe
        if (-not (Test-Path -LiteralPath $exe)) { return (New-StepResult -Status FAIL -Detail ('нет хоста: ' + $exe + ' (setup.ps1 собирает host\publish)')) }
        $running = Get-Process -Name 'VoiceAssistant.Host' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($running) { return (New-StepResult -Status SKIP -Detail ('VoiceAssistant.Host уже запущен (PID {0}): закройте и повторите шаг' -f $running.Id)) }
        $logPath = [IO.Path]::Combine((Get-E2eLogDir), ('host-{0}.log' -f (Get-Date -Format 'yyyyMMdd')))
        $logBefore = 0
        if (Test-Path -LiteralPath $logPath) { $logBefore = (Get-Item -LiteralPath $logPath).Length }
        $p = Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) -PassThru
        $script:E01.Host = $p
        $samples = New-Object System.Collections.ArrayList
        $sw = [Diagnostics.Stopwatch]::StartNew()
        while ($sw.Elapsed.TotalSeconds -lt $HostAliveSeconds) {
            Start-Sleep -Seconds 2
            if ($p.HasExited) { return (New-StepResult -Status FAIL -Detail ('хост завершился через {0} c, код {1} (смотрите лог хоста и Просмотр событий Windows)' -f [math]::Round($sw.Elapsed.TotalSeconds, 0), $p.ExitCode)) }
            $m = Get-E2eProcessRamMb -ProcessId $p.Id
            if ($m) { [void]$samples.Add($m.WorkingSetMb) }
        }
        $ws = @($samples | Sort-Object)
        $max = 0; if ($ws.Count -gt 0) { $max = $ws[$ws.Count - 1] }
        $last = 0; if ($samples.Count -gt 0) { $last = $samples[$samples.Count - 1] }
        $mods = @(Get-E2eModuleProcesses -RootPid $p.Id)
        $logOk = $false
        if (Test-Path -LiteralPath $logPath) {
            $fs = New-Object IO.FileStream($logPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
            try { $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8); $txt = $sr.ReadToEnd() } finally { $fs.Dispose() }
            $logOk = ($txt -match '\[host\] start ') -and ((Get-Item -LiteralPath $logPath).Length -gt $logBefore)
        }
        $metrics = @{ host_ws_max_mb = $max; host_ws_last_mb = $last; module_procs = $mods.Count; alive_seconds = $HostAliveSeconds }
        $detail = ('жив {0} c, WorkingSet макс {1} МБ (порог {2}), последний {3} МБ, процессов модулей {4}, лог хоста пишется: {5}' -f $HostAliveSeconds, $max, $HostIdleRamLimitMb, $last, $mods.Count, $logOk)
        $errs = New-Object System.Collections.ArrayList
        if ($max -ge $HostIdleRamLimitMb) { [void]$errs.Add('RAM хоста в простое >= порога') }
        if (-not $logOk) { [void]$errs.Add('в логе хоста нет свежей строки "[host] start" (' + $logPath + ')') }
        if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | ' + ($errs -join '; ')) -Metrics $metrics) }
        return (New-StepResult -Status PASS -Detail $detail -Metrics $metrics)
    }

    # ------------------------------------------------------------------------- E01.07
    Invoke-E2eStep -Id 'E01.07' -Kind MANUAL -Title 'Иконка в трее видна (подсказка «Голосовой ассистент», клик открывает окно)' `
        -Expected 'в области уведомлений Windows (в т.ч. за стрелкой ^) есть иконка ассистента; наведение показывает подсказку; клик открывает/скрывает окно' -Body {
        try {
            if (-not $script:E01.Host -or $script:E01.Host.HasExited) {
                if ($ctx.NonInteractive) { return (New-StepResult -Status MANUAL -Detail 'хост не запущен (E01.06 не прошёл/пропущен) - проверьте иконку в трее вручную') }
                return (New-StepResult -Status SKIP -Detail 'хост не запущен (E01.06 не прошёл/пропущен)')
            }
            return (Read-E2eAnswer -Question 'Иконка ассистента видна в трее?' -Hint 'Хост сейчас запущен скриптом. Посмотрите в области уведомлений (^), наведите курсор, кликните.')
        }
        finally { Stop-E01Host }
    }

    # ------------------------------------------------------------------------- E01.08
    Invoke-E2eStep -Id 'E01.08' -Kind AUTO -Title 'Сборка Setup.exe (Inno Setup, installer\oxifide.iss)' `
        -Expected 'ISCC.exe найден; компиляция rc=0; создан Oxifide-Assistant-Setup-*.exe размером > 1 МБ; .env и .venv в пакет не попадают (Excludes в .iss)' -Body {
        if (-not $BuildInstaller) { return (New-StepResult -Status SKIP -Detail 'без -BuildInstaller') }
        if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'не Windows') }
        $iss = [IO.Path]::Combine($root, 'installer', 'oxifide.iss')
        if (-not (Test-Path -LiteralPath $iss)) { return (New-StepResult -Status FAIL -Detail ('нет ' + $iss)) }
        $iscc = $null
        $c0 = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        if ($c0) { $iscc = $c0.Source }
        foreach ($c in @([IO.Path]::Combine(${env:ProgramFiles(x86)}, 'Inno Setup 6', 'ISCC.exe'), [IO.Path]::Combine($env:ProgramFiles, 'Inno Setup 6', 'ISCC.exe'), [IO.Path]::Combine($env:LOCALAPPDATA, 'Programs', 'Inno Setup 6', 'ISCC.exe'))) {
            if (-not $iscc -and (Test-Path -LiteralPath $c)) { $iscc = $c }
        }
        if (-not $iscc) { return (New-StepResult -Status FAIL -Detail 'ISCC.exe не найден (winget install JRSoftware.InnoSetup)') }
        $outDirIss = [IO.Path]::Combine($ctx.OutDir, 'installer-out')
        [void](New-Item -ItemType Directory -Force -Path $outDirIss)
        $r = Invoke-E2eProcess -File $iscc -Arguments @('/DAppVersion=0.0.0-e2e', ('/DSourceDir=' + $root), ('/DOutputDir=' + $outDirIss), $iss) -Name 'e0108-iscc' -TimeoutSec 1800 -WorkDir ([IO.Path]::Combine($root, 'installer'))
        $exe = @(Get-ChildItem -LiteralPath $outDirIss -Filter 'Oxifide-Assistant-Setup-*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1)
        $art = @((Get-E2eRelPath $r.StdoutPath))
        if ($r.ExitCode -ne 0) { return (New-StepResult -Status FAIL -Detail ('ISCC rc=' + $r.ExitCode + ' ' + $r.Stderr.Trim()) -Artifacts $art) }
        if ($exe.Count -eq 0) { return (New-StepResult -Status FAIL -Detail 'ISCC rc=0, но Setup.exe не создан' -Artifacts $art) }
        $mb = [math]::Round($exe[0].Length / 1MB, 1)
        $note = ''
        if ($exe[0].Length -gt 1GB) { $note = ' ВНИМАНИЕ: больше 1 ГБ - в пакет попало лишнее (модели/venv?)' }
        # Setup.exe не копируется в OutDir отчёта (большой, может содержать не то) - только размер и SHA256
        $hash = (Get-FileHash -LiteralPath $exe[0].FullName -Algorithm SHA256).Hash
        if ($mb -lt 1) { return (New-StepResult -Status FAIL -Detail ('Setup.exe подозрительно мал: ' + $mb + ' МБ') -Artifacts $art) }
        return (New-StepResult -Status PASS -Detail ('{0}: {1} МБ, SHA256 {2}, сборка {3} c.{4} Сам Setup.exe в отчёт не копируется (лежит в {5}); установка из него - ручной шаг.' -f $exe[0].Name, $mb, $hash, $r.Seconds, $note, $outDirIss) -Artifacts $art -Metrics @{ setup_mb = $mb })
    }
}
finally {
    Invoke-E2eCleanup
}
$exitCode = Save-E2eResult
exit $exitCode
