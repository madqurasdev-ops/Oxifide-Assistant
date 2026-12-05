<#
.SYNOPSIS
  E07 - взаимодействие модулей: health MCP, запуск по требованию и выгрузка (RAM), убитый модуль, music (DotyFi/SMTC), пауза музыки на время ответа.
.DESCRIPTION
  Windows PowerShell 5.1. Описание шагов и ожидаемого результата: SCENARIO.md. Контракт результата: ..\README.md.
  Результат: <OutDir>\E07-modules-result.json (+ E07-modules.log и артефакты). Код возврата: 0 - нет FAIL; 1 - есть FAIL; 2 - ошибка запуска.
  Каждый шаг независим; ручные шаги при -NonInteractive остаются MANUAL (не провал).
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\E07-modules.ps1 -RepoRoot C:\Oxifide-Assistant
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\E07-modules.ps1 -RepoRoot C:\Oxifide-Assistant -NonInteractive -SkipMusic -SkipIdleWait
#>
[CmdletBinding()]
param(
    # Корень установленного репозитория (там host\modules.json и modules\). По умолчанию ищется от текущей папки.
    [string]$RepoRoot,
    # Куда писать результат. По умолчанию <кит>\results\<дата-время>.
    [string]$OutDir,
    # Без вопросов: ручные шаги остаются MANUAL.
    [switch]$NonInteractive,
    # Пропустить все шаги music (E07.06-E07.08).
    [switch]$SkipMusic,
    # Не ждать выгрузки по простою (E07.03 проверяет только запуск по требованию). Полный простой ждёт до 5-6 минут.
    [switch]$SkipIdleWait,
    # Путь к хосту. По умолчанию host\publish\VoiceAssistant.Host.exe в RepoRoot.
    [string]$HostExe,
    # Использовать уже запущенный хост (не запускать и не останавливать).
    [switch]$UseRunningHost,
    # Какой модуль убивать в E07.04 (voice | personality | brain | memory).
    [string]$KillModule = 'brain',
    # Задержка между Enter в консоли и убийством модуля, секунд (E07.04).
    [int]$KillDelaySec = 2,
    # Компоненты voice для проверки загрузки/выгрузки (E07.02): stt, tts, vad, wake. По умолчанию только stt (быстро и без XTTS).
    [string[]]$VoiceComponents = @('stt'),
    # Минимальная доля вернувшейся памяти после выгрузки, %, если модель заняла >= 50 МБ (E07.02).
    [int]$MinUnloadRecoveryPercent = 30,
    # Запас к idleTimeoutSeconds при ожидании выгрузки, секунд (E07.03).
    [int]$IdleMarginSec = 30,
    # Backend music: auto | dotyfi | smtc | keys | stub. Пусто - как в .env / по умолчанию (auto).
    [string]$MusicBackend,
    # Подстроки app id Dotify (VA_MUSIC_DOTYFI_APP_IDS). По умолчанию dotify,dotyfi.
    [string]$DotyfiAppIds = 'dotify,dotyfi',
    # Сколько секунд писать PlaybackStatus при проверке паузы на время ответа (E07.08).
    [int]$MusicWatchSeconds = 75
)

$ErrorActionPreference = 'Stop'
. ([IO.Path]::Combine($PSScriptRoot, '..', 'common', 'E2e.ps1'))

$VoiceComponents = @($VoiceComponents | ForEach-Object { $_ -split '[,;\s]+' } | Where-Object { $_ })
$paramRecord = @{
    SkipMusic = [bool]$SkipMusic; SkipIdleWait = [bool]$SkipIdleWait; UseRunningHost = [bool]$UseRunningHost
    KillModule = $KillModule; KillDelaySec = $KillDelaySec; VoiceComponents = ($VoiceComponents -join ',')
    MinUnloadRecoveryPercent = $MinUnloadRecoveryPercent; IdleMarginSec = $IdleMarginSec
    MusicBackend = $MusicBackend; DotyfiAppIds = $DotyfiAppIds; MusicWatchSeconds = $MusicWatchSeconds
}
$ctx = Initialize-E2e -Scenario 'E07-modules' -RepoRoot $RepoRoot -OutDir $OutDir -NonInteractive:$NonInteractive -Params $paramRecord
if (-not $ctx.RepoRoot) {
    Write-Host 'Не найден RepoRoot (нужны host\modules.json и modules\). Укажите -RepoRoot.' -ForegroundColor Red
    exit 2
}
$root = $ctx.RepoRoot
$script:E07 = @{ Host = $null; HostStartedByUs = $false; HostLogStart = 0; Registry = $null; Watchers = (New-Object System.Collections.ArrayList) }

# ----------------------------------------------------------------------------- вспомогательное

function Read-E07Registry {
    $p = [IO.Path]::Combine($root, 'host', 'modules.json')
    $t = [IO.File]::ReadAllText($p)
    $t = [regex]::Replace($t, '(?m)^\s*//.*$', '')      # JSONC: комментарии на отдельных строках
    return ($t | ConvertFrom-Json)
}

function Get-E07ModuleDefs {
    <# Модули из host\modules.json; music добавляется, если папка modules\music есть, а в реестре её ещё нет. #>
    $reg = $script:E07.Registry
    $defs = New-Object System.Collections.ArrayList
    foreach ($m in @($reg.modules)) { [void]$defs.Add($m) }
    $hasMusic = @($defs | Where-Object { $_.name -eq 'music' }).Count -gt 0
    if (-not $hasMusic -and (Test-Path -LiteralPath ([IO.Path]::Combine($root, 'modules', 'music')))) {
        [void]$defs.Add([pscustomobject]@{ name = 'music'; idleTimeoutSeconds = 120; autostart = $false; notInRegistry = $true })
    }
    return @($defs)
}

function Get-E07HostLogPath { return [IO.Path]::Combine((Get-E2eLogDir), ('host-{0}.log' -f (Get-Date -Format 'yyyyMMdd'))) }

function Read-E07HostLog {
    # Все строки сегодняшнего лога хоста (читаем с FileShare.ReadWrite, хост пишет в него).
    $p = Get-E07HostLogPath
    if (-not (Test-Path -LiteralPath $p)) { return @() }
    $fs = New-Object IO.FileStream($p, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8)
        $lines = New-Object System.Collections.ArrayList
        while (($l = $sr.ReadLine()) -ne $null) { [void]$lines.Add($l) }
        return @($lines)
    }
    finally { $fs.Dispose() }
}

function Get-E07HostLogSince {
    param([int]$FromLine)
    $all = @(Read-E07HostLog)
    if ($all.Count -le $FromLine) { return @() }
    return @($all[$FromLine..($all.Count - 1)])
}

function Save-E07Text {
    param([string]$Name, [string[]]$Lines)
    $p = [IO.Path]::Combine($ctx.OutDir, $Name)
    [IO.File]::WriteAllText($p, (Mask-E2eText ($Lines -join [Environment]::NewLine)), (New-Object Text.UTF8Encoding($false)))
    return $Name
}

function Get-E07HostProcess {
    $p = Get-Process -Name 'VoiceAssistant.Host' -ErrorAction SilentlyContinue | Select-Object -First 1
    return $p
}

function Start-E07Host {
    <# Возвращает процесс хоста или $null (причина в $script:E07.HostError). Запускает один раз, дальше переиспользует. #>
    if ($script:E07.Host -and -not $script:E07.Host.HasExited) { return $script:E07.Host }
    $script:E07.HostError = $null
    $running = Get-E07HostProcess
    if ($running) {
        if (-not $UseRunningHost) {
            $script:E07.HostError = 'хост уже запущен (PID {0}); закройте его или передайте -UseRunningHost' -f $running.Id
            return $null
        }
        $script:E07.Host = $running
        $script:E07.HostLogStart = @(Read-E07HostLog).Count
        return $running
    }
    if ($UseRunningHost) { $script:E07.HostError = 'указан -UseRunningHost, но VoiceAssistant.Host не запущен'; return $null }
    $exe = $HostExe
    if (-not $exe) { $exe = [IO.Path]::Combine($root, 'host', 'publish', 'VoiceAssistant.Host.exe') }
    if (-not (Test-Path -LiteralPath $exe)) { $script:E07.HostError = 'нет файла хоста: ' + $exe + ' (соберите хост: setup.ps1 или dotnet publish)'; return $null }
    $script:E07.HostLogStart = @(Read-E07HostLog).Count
    $p = Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) -PassThru
    $script:E07.Host = $p
    $script:E07.HostStartedByUs = $true
    Register-E2eCleanup -Name 'host' -Action {
        if ($script:E07.HostStartedByUs -and $script:E07.Host -and -not $script:E07.Host.HasExited) {
            Write-E2eLog ('останавливаю хост PID {0}' -f $script:E07.Host.Id)
            Stop-E2eProcessTree -ProcessId $script:E07.Host.Id
        }
    }
    Start-Sleep -Seconds 6
    if ($p.HasExited) { $script:E07.HostError = 'хост завершился сразу после старта (код {0}); смотрите лог хоста' -f $p.ExitCode; return $null }
    return $p
}

function Wait-E07ModuleProcs {
    <# Ждёт появления процессов модулей (любых или заданных). Возвращает список процессов на момент успеха или пусто. #>
    param([int]$HostPid, [string[]]$Names, [int]$TimeoutSec = 60)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
        $procs = @(Get-E2eModuleProcesses -RootPid $HostPid)
        if ($Names -and $Names.Count -gt 0) { $procs = @($procs | Where-Object { $Names -contains $_.Module }) }
        if ($procs.Count -gt 0) { return $procs }
        Start-Sleep -Seconds 2
    }
    return @()
}

function Format-E07Ram {
    param([hashtable]$Ram)
    $parts = foreach ($k in ($Ram.Keys | Sort-Object)) { '{0}={1} МБ' -f $k, $Ram[$k] }
    return ($parts -join ', ')
}

function Find-E07Step {
    param($Doc, [string]$Label)
    foreach ($s in @($Doc.steps)) { if ($s.label -eq $Label) { return $s } }
    return $null
}

function Get-E07MusicEnv {
    $e = Get-E2eModuleEnv -Module 'music' -TempData
    if ($MusicBackend) { $e['VA_MUSIC_BACKEND'] = $MusicBackend }
    $e['VA_MUSIC_DOTYFI_APP_IDS'] = $DotyfiAppIds
    return $e
}

function Get-E07LoadedMap {
    param($StatusStep)
    $m = @{}
    if ($StatusStep -and $StatusStep.result -and $StatusStep.result.loaded) {
        foreach ($p in $StatusStep.result.loaded.PSObject.Properties) { $m[$p.Name] = [bool]$p.Value }
    }
    return $m
}

try {
# ----------------------------------------------------------------------------- E07.01 health всех MCP-серверов

Invoke-E2eStep -Id 'E07.01' -Kind AUTO -Title 'Health MCP каждого модуля (initialize -> tools/list -> health) + сверка с контрактом' `
    -Expected 'каждый модуль из host\modules.json (и music) отвечает health ok=true, serverInfo.name=va-<модуль>, все implemented-tools контракта есть в tools/list, старт < 30 c' -Body {
    $script:E07.Registry = Read-E07Registry
    $defs = Get-E07ModuleDefs
    $problems = New-Object System.Collections.ArrayList
    $okList = New-Object System.Collections.ArrayList
    $metrics = @{}
    $artifacts = New-Object System.Collections.ArrayList
    foreach ($d in $defs) {
        $name = [string]$d.name
        $modDir = [IO.Path]::Combine($root, 'modules', $name)
        if (-not (Test-Path -LiteralPath $modDir)) {
            if ($name -eq 'music') { [void]$okList.Add('music: папки modules\music нет (ветка не влита) - пропуск'); continue }
            [void]$problems.Add($name + ': нет папки modules\' + $name); continue
        }
        $py = Get-E2eModulePython -Module $name
        if (-not (Test-Path -LiteralPath $py)) { [void]$problems.Add($name + ': нет venv (' + $py + ') - запустите scripts\setup.ps1'); continue }
        $env2 = Get-E2eModuleEnv -Module $name -TempData
        if ($name -eq 'music') { $env2 = Get-E07MusicEnv }
        $r = Invoke-E2eMcp -Module ('va_' + $name) -Name ('e0701-' + $name) -ServerPython $py -Cwd $modDir -Env $env2 -TimeoutSec 240
        [void]$artifacts.Add((Get-E2eRelPath $r.OutFile))
        $doc = $r.Doc
        if (-not $doc) { [void]$problems.Add($name + ': нет ответа хелпера (rc=' + $r.Run.ExitCode + ' ' + $r.Run.Stderr.Trim() + ')'); continue }
        if ($doc.error) { [void]$problems.Add($name + ': сервер не поднялся: ' + $doc.error + ' | ' + ([string]$doc.stderr_tail).Trim()); continue }
        $h = Find-E07Step $doc 'health'
        $errs = New-Object System.Collections.ArrayList
        if (-not $h -or -not $h.ok) { [void]$errs.Add('health ok=false') }
        if ($doc.serverInfo.name -ne ('va-' + $name)) { [void]$errs.Add('serverInfo.name=' + $doc.serverInfo.name + ' (ожидалось va-' + $name + ')') }
        if ($doc.startup_seconds -gt 30) { [void]$errs.Add('старт ' + $doc.startup_seconds + ' c > 30') }
        $contractPath = [IO.Path]::Combine($root, 'shared', 'contracts', ($name + '.json'))
        if (Test-Path -LiteralPath $contractPath) {
            $c = [IO.File]::ReadAllText($contractPath) | ConvertFrom-Json
            $have = @($doc.tools)
            $missing = New-Object System.Collections.ArrayList
            foreach ($tp in $c.tools.PSObject.Properties) {
                if ($tp.Value.status -eq 'implemented' -and ($have -notcontains $tp.Name)) { [void]$missing.Add($tp.Name) }
            }
            if ($missing.Count -gt 0) { [void]$errs.Add('нет tools из контракта: ' + ($missing -join ',')) }
        }
        else { [void]$errs.Add('нет контракта shared\contracts\' + $name + '.json') }
        $rss = ''
        if ($h -and $h.result -and $h.result.rss_bytes) { $rss = [math]::Round($h.result.rss_bytes / 1MB, 1); $metrics[$name + '_rss_mb'] = $rss }
        $metrics[$name + '_startup_s'] = $doc.startup_seconds
        $extra = ''
        if ($name -eq 'music' -and $h -and $h.result) { $extra = ' backend=' + $h.result.backend }
        if ($errs.Count -gt 0) { [void]$problems.Add($name + ': ' + ($errs -join '; ')) }
        else { [void]$okList.Add(('{0}: ok, старт {1} c, RSS {2} МБ{3}' -f $name, $doc.startup_seconds, $rss, $extra)) }
    }
    $detail = ($okList -join ' | ')
    if ($problems.Count -gt 0) { return (New-StepResult -Status FAIL -Detail (($problems -join ' | ') + ' || ok: ' + $detail) -Artifacts @($artifacts) -Metrics $metrics) }
    if ($okList.Count -eq 0) { return (New-StepResult -Status SKIP -Detail 'нет модулей для проверки' -Artifacts @($artifacts)) }
    return (New-StepResult -Status PASS -Detail $detail -Artifacts @($artifacts) -Metrics $metrics)
}

# ----------------------------------------------------------------------------- E07.02 voice: загрузка/выгрузка моделей и RAM (через MCP)

Invoke-E2eStep -Id 'E07.02' -Kind AUTO -Title 'voice: models.preload -> RAM -> models.unload -> RAM (через MCP, без хоста)' `
    -Expected 'после preload loaded[<компонент>]=true, после unload false; если модель заняла >= 50 МБ, вернулось >= MinUnloadRecoveryPercent % (по умолчанию 30%)' -Body {
    $py = Get-E2eModulePython -Module 'voice'
    if (-not (Test-Path -LiteralPath $py)) { return (New-StepResult -Status FAIL -Detail ('нет venv voice: ' + $py)) }
    $comp = '["' + ($VoiceComponents -join '","') + '"]'
    $steps = '[{"op":"rss","label":"start"},' +
        '{"op":"call","tool":"models.status","args":{},"label":"status0"},' +
        ('{"op":"call","tool":"models.preload","args":{"components":' + $comp + '},"timeout":420,"label":"preload"},') +
        '{"op":"rss","label":"loaded"},{"op":"call","tool":"models.status","args":{},"label":"status1"},' +
        ('{"op":"call","tool":"models.unload","args":{"components":' + $comp + '},"timeout":60,"label":"unload"},') +
        '{"op":"sleep","seconds":3},{"op":"rss","label":"unloaded"},{"op":"call","tool":"models.status","args":{},"label":"status2"}]'
    $r = Invoke-E2eMcp -Module 'va_voice' -Name 'e0702-voice' -ServerPython $py -Cwd ([IO.Path]::Combine($root, 'modules', 'voice')) -Env (Get-E2eModuleEnv -Module 'voice' -TempData) -Steps $steps -TimeoutSec 600
    $art = @((Get-E2eRelPath $r.OutFile))
    $doc = $r.Doc
    if (-not $doc) { return (New-StepResult -Status FAIL -Detail ('нет ответа хелпера: ' + $r.Run.Stderr) -Artifacts $art) }
    if ($doc.error) { return (New-StepResult -Status FAIL -Detail ('voice не поднялся: ' + $doc.error + ' ' + $doc.stderr_tail) -Artifacts $art) }
    $pre = Find-E07Step $doc 'preload'
    if (-not $pre -or -not $pre.ok) {
        $why = ''
        if ($pre) { $why = ([string]$pre.error) + ' ' + ($pre.result | ConvertTo-Json -Depth 4 -Compress) }
        return (New-StepResult -Status FAIL -Detail ('models.preload(' + ($VoiceComponents -join ',') + ') не удался: ' + $why) -Artifacts $art)
    }
    $ram0 = (Find-E07Step $doc 'start').working_set_mb
    $ram1 = (Find-E07Step $doc 'loaded').working_set_mb
    $ram2 = (Find-E07Step $doc 'unloaded').working_set_mb
    $l1 = Get-E07LoadedMap (Find-E07Step $doc 'status1')
    $l2 = Get-E07LoadedMap (Find-E07Step $doc 'status2')
    $errs = New-Object System.Collections.ArrayList
    foreach ($c in $VoiceComponents) {
        if (-not $l1[$c]) { [void]$errs.Add('после preload loaded.' + $c + '=false') }
        if ($l2[$c]) { [void]$errs.Add('после unload loaded.' + $c + '=true') }
    }
    $metrics = @{ rss_start_mb = $ram0; rss_loaded_mb = $ram1; rss_unloaded_mb = $ram2 }
    $note = ''
    if ($null -ne $ram0 -and $null -ne $ram1 -and $null -ne $ram2) {
        $delta = $ram1 - $ram0
        $back = $ram1 - $ram2
        $metrics['delta_mb'] = [math]::Round($delta, 1); $metrics['recovered_mb'] = [math]::Round($back, 1)
        if ($delta -ge 50) {
            $pct = [math]::Round(100.0 * $back / $delta, 0)
            $metrics['recovered_percent'] = $pct
            if ($pct -lt $MinUnloadRecoveryPercent) { [void]$errs.Add(('вернулось только {0}% ({1} из {2} МБ), порог {3}%' -f $pct, [math]::Round($back, 0), [math]::Round($delta, 0), $MinUnloadRecoveryPercent)) }
        }
        else { $note = ' (модель < 50 МБ: порог возврата памяти не применялся)' }
    }
    else { $note = ' (RSS процесса не удалось измерить)' }
    $detail = ('RAM voice: старт {0} МБ -> загружено {1} МБ -> после unload {2} МБ; components={3}{4}' -f $ram0, $ram1, $ram2, ($VoiceComponents -join ','), $note)
    $s1 = Find-E07Step $doc 'status1'
    if ($s1 -and $s1.result -and $s1.result.tts) {
        # контракт voice-tts 06e6541: models.status.tts = {engine_requested, engine_active, fallback{code,...}}
        $fb = ''
        if ($s1.result.tts.fallback) { $fb = ' fallback=' + $s1.result.tts.fallback.code }
        $detail = $detail + ('; tts: запрошен {0}, активен {1}{2}' -f $s1.result.tts.engine_requested, $s1.result.tts.engine_active, $fb)
    }
    if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | ' + ($errs -join '; ')) -Artifacts $art -Metrics $metrics) }
    return (New-StepResult -Status PASS -Detail $detail -Artifacts $art -Metrics $metrics)
}

# ----------------------------------------------------------------------------- E07.03 хост: запуск по требованию и выгрузка по простою

Invoke-E2eStep -Id 'E07.03' -Kind AUTO -Title 'Хост: модули не запущены в простое -> поднимаются по требованию -> выгружаются по idleTimeoutSeconds (RAM)' `
    -Expected 'на старте процессов va_* нет (autostart=false); после первого сообщения поднимаются нужные модули (<= 30 c каждый); после простоя idleTimeoutSeconds + 5 c (+ запас) процессов va_* нет, в логе "stopping (idle > Ns)"' -Body {
    $hp = Start-E07Host
    if (-not $hp) { return (New-StepResult -Status SKIP -Detail ('хост недоступен: ' + $script:E07.HostError)) }
    $base = @(Get-E2eModuleProcesses -RootPid $hp.Id)
    $hostRam0 = Get-E2eProcessRamMb -ProcessId $hp.Id
    $baseNames = @($base | ForEach-Object { $_.Module } | Sort-Object -Unique)
    $metrics = @{ host_rss_start_mb = $hostRam0.WorkingSetMb }
    $baseDetail = 'старт: процессов модулей ' + $base.Count + ' (' + ($baseNames -join ',') + '), RAM хоста ' + $hostRam0.WorkingSetMb + ' МБ'
    if ($ctx.NonInteractive) {
        return (New-StepResult -Status MANUAL -Detail ($baseDetail + '. Запуск по требованию нельзя вызвать без диалога (нет CLI/триггера в хосте): шаг пройдите без -NonInteractive.') -Metrics $metrics)
    }
    Write-Host ''
    Write-Host '    В окне ассистента отправьте текстовое сообщение (например «привет»), дождитесь ответа.' -ForegroundColor Cyan
    [void](Read-Host '    Нажмите Enter здесь ПЕРЕД отправкой - скрипт начнёт следить за процессами (ждёт до 90 c)')
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $appeared = @(Wait-E07ModuleProcs -HostPid $hp.Id -Names @() -TimeoutSec 90)
    if ($appeared.Count -eq 0) { return (New-StepResult -Status FAIL -Detail ($baseDetail + '. За 90 c после сообщения ни один модуль не поднялся.') -Metrics $metrics) }
    $tFirst = [math]::Round($sw.Elapsed.TotalSeconds, 1)
    Write-Host '    Модуль поднялся. Ждём 20 с, пока закончится диалог (дождитесь ответа в окне)...' -ForegroundColor Cyan
    Start-Sleep -Seconds 20
    $procs = @(Get-E2eModuleProcesses -RootPid $hp.Id)
    $ram = Get-E2eModuleRam -ModuleProcesses $procs
    $names = @($procs | ForEach-Object { $_.Module } | Sort-Object -Unique)
    $hostRam1 = Get-E2eProcessRamMb -ProcessId $hp.Id
    $metrics['first_module_after_s'] = $tFirst; $metrics['host_rss_loaded_mb'] = $hostRam1.WorkingSetMb
    foreach ($k in $ram.Keys) { $metrics['module_' + $k + '_ws_mb'] = $ram[$k] }
    $detail = $baseDetail + '. По требованию: первый модуль через ' + $tFirst + ' c; запущены: ' + (Format-E07Ram $ram) + '; хост ' + $hostRam1.WorkingSetMb + ' МБ'
    if ($SkipIdleWait) {
        return (New-StepResult -Status PASS -Detail ($detail + '. Выгрузка по простою не проверялась (-SkipIdleWait).') -Metrics $metrics)
    }
    $idleOf = @{}
    foreach ($d in (Get-E07ModuleDefs)) { $idleOf[[string]$d.name] = [int]$d.idleTimeoutSeconds }
    $maxIdle = 0
    foreach ($n in $names) { if ($idleOf.ContainsKey($n) -and $idleOf[$n] -gt $maxIdle) { $maxIdle = $idleOf[$n] } }
    $interval = 5
    if ($script:E07.Registry.idleCheckIntervalSeconds) { $interval = [int]$script:E07.Registry.idleCheckIntervalSeconds }
    $budget = $maxIdle + $interval + $IdleMarginSec
    Write-Host ('    Ждём выгрузку по простою: до {0} c (max idleTimeoutSeconds={1}). Ничего не нажимайте в ассистенте.' -f $budget, $maxIdle) -ForegroundColor Cyan
    $gone = @{}
    $swIdle = [Diagnostics.Stopwatch]::StartNew()
    while ($swIdle.Elapsed.TotalSeconds -lt $budget) {
        $cur = @(Get-E2eModuleProcesses -RootPid $hp.Id)
        $curNames = @($cur | ForEach-Object { $_.Module } | Sort-Object -Unique)
        foreach ($n in $names) { if (($curNames -notcontains $n) -and -not $gone.ContainsKey($n)) { $gone[$n] = [math]::Round($swIdle.Elapsed.TotalSeconds, 0) } }
        if ($cur.Count -eq 0) { break }
        Start-Sleep -Seconds 5
    }
    $left = @(Get-E2eModuleProcesses -RootPid $hp.Id)
    $leftNames = @($left | ForEach-Object { $_.Module } | Sort-Object -Unique)
    $logLines = @(Get-E07HostLogSince -FromLine $script:E07.HostLogStart)
    $idleLines = @($logLines | Where-Object { $_ -match 'stopping \(idle' })
    $art = @((Save-E07Text -Name 'e0703-host-log-excerpt.txt' -Lines $logLines))
    $hostRam2 = Get-E2eProcessRamMb -ProcessId $hp.Id
    $metrics['host_rss_after_idle_mb'] = $hostRam2.WorkingSetMb
    foreach ($k in $gone.Keys) { $metrics['unloaded_' + $k + '_after_s'] = $gone[$k] }
    $goneTxt = (($gone.Keys | Sort-Object | ForEach-Object { '{0} через {1} c (idle={2})' -f $_, $gone[$_], $idleOf[$_] }) -join ', ')
    $detail = $detail + '. Простой: выгружены ' + $goneTxt + '; RAM хоста после ' + $hostRam2.WorkingSetMb + ' МБ; строк "stopping (idle" в логе: ' + $idleLines.Count
    if ($leftNames.Count -gt 0) {
        $hint = ''
        if ($leftNames -contains 'voice') { $hint = ' Если включено слово активации, voice по дизайну не выгружается (KeepAlive): выключите его и повторите.' }
        return (New-StepResult -Status FAIL -Detail ($detail + '. Не выгружены за ' + $budget + ' c: ' + ($leftNames -join ',') + '.' + $hint) -Artifacts $art -Metrics $metrics)
    }
    if ($idleLines.Count -eq 0) { return (New-StepResult -Status FAIL -Detail ($detail + '. Процессы исчезли, но в логе хоста нет "stopping (idle > Ns)" (смотрите e0703-host-log-excerpt.txt; лог: ' + (Get-E07HostLogPath) + ')') -Artifacts $art -Metrics $metrics) }
    return (New-StepResult -Status PASS -Detail $detail -Artifacts $art -Metrics $metrics)
}

# ----------------------------------------------------------------------------- E07.04 убитый модуль (авто-часть)

Invoke-E2eStep -Id 'E07.04' -Kind AUTO -Title ('Убитый модуль (' + $KillModule + '): хост жив, в логе crashed/state=Crashed, фраза о недоступности') `
    -Expected 'после Stop-Process хост продолжает работать (процесс жив), в логе хоста <= 15 c: "[<модуль>] crashed: exit code" и "state=Crashed"; в логе pipeline есть пользовательская фраза о сбое модуля' -Body {
    $hp = Start-E07Host
    if (-not $hp) { return (New-StepResult -Status SKIP -Detail ('хост недоступен: ' + $script:E07.HostError)) }
    if ($ctx.NonInteractive) {
        return (New-StepResult -Status MANUAL -Detail 'убийство модуля нужно делать во время ответа на реальное сообщение; без диалога (нет CLI/триггера) недоступно: пройдите без -NonInteractive')
    }
    $procs = @(Get-E2eModuleProcesses -RootPid $hp.Id | Where-Object { $_.Module -eq $KillModule })
    if ($procs.Count -eq 0) {
        Write-Host ('    Модуль {0} сейчас не запущен (выгружен по простою или ещё не вызывался).' -f $KillModule) -ForegroundColor Cyan
        Write-Host '    Отправьте в окне ассистента короткое сообщение («привет»), дождитесь ответа.' -ForegroundColor Cyan
        [void](Read-Host '    Нажмите Enter здесь, когда ответ получен')
        $procs = @(Wait-E07ModuleProcs -HostPid $hp.Id -Names @($KillModule) -TimeoutSec 20)
    }
    if ($procs.Count -eq 0) { return (New-StepResult -Status FAIL -Detail ('модуль ' + $KillModule + ' не поднялся после сообщения: убивать нечего')) }
    $logFrom = @(Read-E07HostLog).Count
    Write-Host ''
    Write-Host ('    Сейчас: 1) нажмите Enter здесь, 2) СРАЗУ отправьте в ассистенте ДЛИННЫЙ запрос ("расскажи историю Москвы подробно");' ) -ForegroundColor Cyan
    Write-Host ('       через {0} c скрипт убьёт {1} (во время ответа).' -f $KillDelaySec, $KillModule) -ForegroundColor Cyan
    [void](Read-Host '    Готовы? Enter')
    Start-Sleep -Seconds $KillDelaySec
    $targets = @(Get-E2eModuleProcesses -RootPid $hp.Id | Where-Object { $_.Module -eq $KillModule })
    if ($targets.Count -eq 0) { return (New-StepResult -Status FAIL -Detail ('к моменту убийства ' + $KillModule + ' уже не работал (выгрузился?) - повторите шаг')) }
    $killedAt = Get-Date
    foreach ($t in $targets) { Stop-Process -Id $t.Pid -Force -ErrorAction SilentlyContinue }
    Write-E2eLog ('убит {0}: PID {1}' -f $KillModule, (($targets | ForEach-Object { $_.Pid }) -join ','))
    Write-Host '    Модуль убит. Наблюдайте окно ассистента (фраза в чате/голосом, индикатор). Ждём 25 c...' -ForegroundColor Cyan
    $crashed = $false
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $newLines = @()
    while ($sw.Elapsed.TotalSeconds -lt 25) {
        Start-Sleep -Seconds 1
        $newLines = @(Get-E07HostLogSince -FromLine $logFrom)
        if (@($newLines | Where-Object { $_ -match ('\[' + $KillModule + '\] crashed: exit code') }).Count -gt 0 -and $sw.Elapsed.TotalSeconds -ge 10) { $crashed = $true; break }
    }
    $newLines = @(Get-E07HostLogSince -FromLine $logFrom)
    $art = @((Save-E07Text -Name 'e0704-host-log-excerpt.txt' -Lines $newLines))
    $hostAlive = -not $hp.HasExited
    $crashLine = @($newLines | Where-Object { $_ -match ('\[' + $KillModule + '\] crashed: exit code') }).Count
    $stateLine = @($newLines | Where-Object { $_ -match ('\[' + $KillModule + '\] state=Crashed') }).Count
    $phraseLines = @($newLines | Where-Object { $_ -match '\[pipeline\]' })
    $restartLines = @($newLines | Where-Object { $_ -match ('\[' + $KillModule + '\] (restart #|started pid=)') })
    $metrics = @{ crashed_lines = $crashLine; state_crashed_lines = $stateLine; pipeline_lines = $phraseLines.Count; restart_or_start_lines = $restartLines.Count; host_alive = $hostAlive }
    $errs = New-Object System.Collections.ArrayList
    if (-not $hostAlive) { [void]$errs.Add('хост завершился после убийства модуля') }
    if ($crashLine -eq 0) { [void]$errs.Add('в логе нет "[' + $KillModule + '] crashed: exit code" (хост не заметил падение?)') }
    if ($stateLine -eq 0) { [void]$errs.Add('в логе нет "[' + $KillModule + '] state=Crashed"') }
    $phraseText = ''
    if ($phraseLines.Count -gt 0) { $phraseText = ' Фразы pipeline: ' + (($phraseLines | Select-Object -First 3 | ForEach-Object { ($_ -replace '^\S+ \S+ ', '') }) -join ' // ') }
    else { [void]$errs.Add('в логе нет строк [pipeline] (пользовательская фраза о сбое не залогирована: либо запрос завершился до убийства, либо склейка её не пишет)') }
    $detail = ('убит {0} в {1:HH:mm:ss}; хост жив={2}; crashed={3}, state=Crashed={4}, рестарт/старт после={5}.{6}' -f $KillModule, $killedAt, $hostAlive, $crashLine, $stateLine, $restartLines.Count, $phraseText)
    if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | ' + ($errs -join '; ')) -Artifacts $art -Metrics $metrics) }
    return (New-StepResult -Status PASS -Detail $detail -Artifacts $art -Metrics $metrics)
}

# ----------------------------------------------------------------------------- E07.05 фраза и возврат в Idle (ручной)

Invoke-E2eStep -Id 'E07.05' -Kind MANUAL -Title 'Убитый модуль: ассистент сказал/написал фразу и вернулся в Idle' `
    -Expected 'во время/после сбоя ассистент выдал короткую фразу о недоступности модуля (в чате и/или голосом), не завис и не замолчал; индикатор вернулся в «Готова»/«Жду слово активации»; следующее сообщение получает обычный ответ (модуль поднялся по требованию)' -Body {
    if ((Get-E2eStepStatus 'E07.04') -eq 'SKIP') { return (New-StepResult -Status SKIP -Detail 'E07.04 пропущен (нет хоста)') }
    $q1 = Read-E2eAnswer -Question 'Была ли фраза о сбое модуля (в чате/голосом) и вернулся ли индикатор в Idle («Готова»/«Жду слово активации»)?' -Hint 'Перепроверьте окно ассистента после E07.04. Фраза по коду хоста техническая («Мозги сейчас не отвечают: …»); если нужна фраза в характере Артёма - ответьте n и опишите.'
    if ($q1.Status -ne 'PASS') { return $q1 }
    return (Read-E2eAnswer -Question 'Новое сообщение теперь получает обычный ответ (модуль поднялся заново)?' -Hint 'Отправьте «привет» ещё раз.')
}

# ----------------------------------------------------------------------------- E07.06 SMTC: app id Dotify

Invoke-E2eStep -Id 'E07.06' -Kind AUTO -Title 'SMTC: сессии Windows и app id Dotify (ключ для VA_MUSIC_DOTYFI_APP_IDS)' `
    -Expected 'в списке SMTC-сессий есть SourceAppUserModelId, содержащий одну из подстрок DotyfiAppIds (dotify/dotyfi); найденный app id записан в отчёт' -Body {
    if ($SkipMusic) { return (New-StepResult -Status SKIP -Detail '-SkipMusic') }
    if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'SMTC есть только в Windows') }
    $py = Get-E2eModulePython -Module 'music'
    if (-not (Test-Path -LiteralPath $py)) { return (New-StepResult -Status FAIL -Detail ('нет venv music: ' + $py + ' (setup.ps1 должен создать venv для modules\music)')) }
    $helper = [IO.Path]::Combine($script:E2eKitRoot, 'common', 'smtc_sessions.py')
    $needles = @($DotyfiAppIds -split '[,;\s]+' | Where-Object { $_ })
    $out1 = [IO.Path]::Combine($ctx.OutDir, 'e0706-smtc-list.json')
    $r = Invoke-E2eProcess -File $py -Arguments @($helper, '--list', '--out', $out1) -Name 'e0706-smtc-list' -TimeoutSec 60
    $doc = Read-E2eJsonFile -Path $out1
    if (-not $doc) { return (New-StepResult -Status FAIL -Detail ('smtc_sessions.py не дал JSON: ' + $r.Stderr)) }
    if (-not $doc.supported) { return (New-StepResult -Status FAIL -Detail ('SMTC недоступен: ' + $doc.error + ' (PyWinRT в venv music: winrt-Windows.Media.Control)') -Artifacts @('e0706-smtc-list.json')) }
    $match = $null
    foreach ($s in @($doc.sessions)) { foreach ($n in $needles) { if ($s.app_id.ToLowerInvariant().Contains($n.ToLowerInvariant())) { $match = $s } } }
    if (-not $match -and -not $ctx.NonInteractive) {
        Write-Host '    Запустите Dotify и включите любой трек (должен играть). Жду сессию до 90 c...' -ForegroundColor Cyan
        $out2 = [IO.Path]::Combine($ctx.OutDir, 'e0706-smtc-wait.json')
        $null = Invoke-E2eProcess -File $py -Arguments @($helper, '--wait-for', $needles[0], '--wait-seconds', '90', '--out', $out2) -Name 'e0706-smtc-wait' -TimeoutSec 120
        $doc = Read-E2eJsonFile -Path $out2
        if ($doc -and $doc.matched) { $match = @($doc.matched)[0] }
        if (-not $match -and $doc) {
            # app id может быть другим: даём выбрать из списка
            Write-Host '    Сессии SMTC сейчас:' -ForegroundColor Cyan
            foreach ($s in @($doc.sessions)) { Write-Host ('      {0} [{1}] {2} - {3}' -f $s.app_id, $s.status, $s.artist, $s.title) }
            $pick = (Read-Host '    Введите app id Dotify из списка (подстрока) или пусто, если Dotify нет в списке').Trim()
            if ($pick) { foreach ($s in @($doc.sessions)) { if ($s.app_id.ToLowerInvariant().Contains($pick.ToLowerInvariant())) { $match = $s } } }
        }
    }
    $all = (@($doc.sessions) | ForEach-Object { '{0} [{1}]' -f $_.app_id, $_.status }) -join '; '
    if (-not $match) {
        if ($ctx.NonInteractive) { return (New-StepResult -Status MANUAL -Detail ('Dotify не найден в SMTC (включите трек в Dotify и повторите). Сессии: ' + $all) -Artifacts @('e0706-smtc-list.json')) }
        return (New-StepResult -Status FAIL -Detail ('сессии Dotify нет в SMTC. Сессии: ' + $all + '. Либо Dotify не публикует медиасессию (тогда backend=keys), либо другой app id.') -Artifacts @('e0706-smtc-list.json'))
    }
    $script:smtcAppId = $match.app_id
    $recommend = $match.app_id.ToLowerInvariant()
    $covered = $false
    foreach ($n in $needles) { if ($recommend.Contains($n.ToLowerInvariant())) { $covered = $true } }
    $detail = ('SourceAppUserModelId = "{0}" (status {1}, {2} - {3}). Для .env: VA_MUSIC_DOTYFI_APP_IDS={4}' -f $match.app_id, $match.status, $match.artist, $match.title, $recommend)
    if (-not $covered) { return (New-StepResult -Status FAIL -Detail ($detail + ' - НЕ покрывается текущими подстроками "' + $DotyfiAppIds + '": пропишите значение в .env') -Artifacts @('e0706-smtc-list.json')) }
    return (New-StepResult -Status PASS -Detail $detail -Artifacts @('e0706-smtc-list.json') -Metrics @{ app_id = $match.app_id })
}

# ----------------------------------------------------------------------------- E07.07 music через MCP: now_playing / pause / play

Invoke-E2eStep -Id 'E07.07' -Kind AUTO -Title 'music (MCP): now_playing -> pause -> now_playing=paused -> play -> now_playing=playing' `
    -Expected 'pause: status=paused; play (без аргументов): status=playing; при backend=dotyfi/smtc сессия Dotify найдена (health.candidates); backend=keys -> MANUAL (состояние не читается)' -Body {
    if ($SkipMusic) { return (New-StepResult -Status SKIP -Detail '-SkipMusic') }
    if (-not (Test-Path -LiteralPath ([IO.Path]::Combine($root, 'modules', 'music')))) { return (New-StepResult -Status SKIP -Detail 'modules\music нет (ветка music не влита)') }
    $py = Get-E2eModulePython -Module 'music'
    if (-not (Test-Path -LiteralPath $py)) { return (New-StepResult -Status FAIL -Detail ('нет venv music: ' + $py)) }
    if (-not $ctx.NonInteractive -and $script:E2eIsWindows) {
        Write-Host '    Включите трек в Dotify и дайте ему играть (проверка pause/play идёт по реальному плееру).' -ForegroundColor Cyan
        [void](Read-Host '    Enter, когда музыка играет')
    }
    $steps = '[{"op":"call","tool":"health","args":{},"label":"health"},{"op":"call","tool":"now_playing","args":{},"label":"np0","expect_ok_field":false},' +
        '{"op":"call","tool":"play","args":{},"label":"prep","expect_ok_field":false},{"op":"sleep","seconds":1.5},{"op":"call","tool":"now_playing","args":{},"label":"np_start","expect_ok_field":false},' +
        '{"op":"call","tool":"pause","args":{},"label":"pause","expect_ok_field":false},{"op":"sleep","seconds":1.5},{"op":"call","tool":"now_playing","args":{},"label":"np1","expect_ok_field":false},' +
        '{"op":"call","tool":"play","args":{},"label":"play","expect_ok_field":false},{"op":"sleep","seconds":1.5},{"op":"call","tool":"now_playing","args":{},"label":"np2","expect_ok_field":false}]'
    $r = Invoke-E2eMcp -Module 'va_music' -Name 'e0707-music' -ServerPython $py -Cwd ([IO.Path]::Combine($root, 'modules', 'music')) -Env (Get-E07MusicEnv) -Steps $steps -TimeoutSec 120
    $art = @((Get-E2eRelPath $r.OutFile))
    $doc = $r.Doc
    if (-not $doc -or $doc.error) { return (New-StepResult -Status FAIL -Detail ('music не поднялся: ' + $doc.error + ' ' + $r.Run.Stderr) -Artifacts $art) }
    $h = (Find-E07Step $doc 'health').result
    $np0 = (Find-E07Step $doc 'np0').result
    $npS = (Find-E07Step $doc 'np_start').result
    $pa = (Find-E07Step $doc 'pause').result
    $np1 = (Find-E07Step $doc 'np1').result
    $pl = (Find-E07Step $doc 'play').result
    $np2 = (Find-E07Step $doc 'np2').result
    $cands = ''
    if ($h.candidates) { $cands = (@($h.candidates) | ForEach-Object { '{0}:{1}' -f $_.name, $(if ($_.available) { 'ok' } else { 'нет' }) }) -join ',' }
    $head = ('backend={0} (запрошен {1}), кандидаты: {2}; до: {3}; старт: {7}; после pause: {4}; после play: {5}; app={6}' -f $h.backend, $h.requested, $cands, $np0.status, $np1.status, $np2.status, $np2.app, $npS.status)
    if ($np0 -and $np0.supported -eq $false -or ($np0 -and $np0.ok -eq $false -and $np0.error.code -eq 'unavailable')) {
        return (New-StepResult -Status FAIL -Detail ($head + ' | плеер недоступен: ' + $np0.error.message) -Artifacts $art)
    }
    if ($np1.status -eq 'unknown' -or $np2.status -eq 'unknown') {
        return (New-StepResult -Status MANUAL -Detail ($head + ' | backend не отдаёт состояние: на слух - музыка встала на паузу и снова пошла?') -Artifacts $art)
    }
    $errs = New-Object System.Collections.ArrayList
    if ($npS.status -ne 'playing') { [void]$errs.Add('перед pause музыка не играла даже после play (status=' + $npS.status + ') - включите трек и повторите') }
    if ($np1.status -ne 'paused') { [void]$errs.Add('после pause status=' + $np1.status + ' (ожидалось paused)') }
    if ($np2.status -ne 'playing') { [void]$errs.Add('после play status=' + $np2.status + ' (ожидалось playing)') }
    if ($errs.Count -gt 0) { return (New-StepResult -Status FAIL -Detail ($head + ' | ' + ($errs -join '; ')) -Artifacts $art) }
    return (New-StepResult -Status PASS -Detail $head -Artifacts $art)
}

# ----------------------------------------------------------------------------- E07.08 пауза музыки на время ответа

Invoke-E2eStep -Id 'E07.08' -Kind AUTO -Title 'Пауза музыки на время озвучки ответа ассистента (по SMTC PlaybackStatus + лог хоста)' `
    -Expected 'при играющем Dotify: во время озвучки ответа PlaybackStatus playing -> paused, после ответа -> playing; в логе хоста нет "music duck skipped"/"music resume failed"' -Body {
    if ($SkipMusic) { return (New-StepResult -Status SKIP -Detail '-SkipMusic') }
    if (-not $script:E2eIsWindows) { return (New-StepResult -Status SKIP -Detail 'SMTC есть только в Windows') }
    $hp = Start-E07Host
    if (-not $hp) { return (New-StepResult -Status SKIP -Detail ('хост недоступен: ' + $script:E07.HostError)) }
    $defs = @(Get-E07ModuleDefs | Where-Object { $_.name -eq 'music' -and -not $_.notInRegistry })
    if ($defs.Count -eq 0) { return (New-StepResult -Status SKIP -Detail 'music не зарегистрирован в host\modules.json - хост не умеет ставить музыку на паузу (склейка / ветка music)') }
    if ($ctx.NonInteractive) { return (New-StepResult -Status MANUAL -Detail 'нужен диалог с озвучкой при играющем Dotify; нет CLI/триггера - пройдите без -NonInteractive') }
    $py = Get-E2eModulePython -Module 'music'
    $helper = [IO.Path]::Combine($script:E2eKitRoot, 'common', 'smtc_sessions.py')
    $needle = @($DotyfiAppIds -split '[,;\s]+' | Where-Object { $_ })[0]
    if ($script:smtcAppId) { $needle = $script:smtcAppId }
    Write-Host ''
    Write-Host '    1) Включите трек в Dotify (играет).' -ForegroundColor Cyan
    Write-Host '    2) В окне ассистента напишите «что сейчас играет?» - это поднимет модуль music (хост ставит паузу, только если music уже запущен).' -ForegroundColor Cyan
    [void](Read-Host '    Enter после ответа ассистента')
    $mus = @(Wait-E07ModuleProcs -HostPid $hp.Id -Names @('music') -TimeoutSec 30)
    if ($mus.Count -eq 0) {
        return (New-StepResult -Status FAIL -Detail 'процесс music не запущен после запроса о музыке. По коду pipeline пауза ставится только если music уже IsRunning (DuckMusicAsync) - без tool-вызова music.* из Мозгов или autostart пауза не сработает.')
    }
    $logFrom = @(Read-E07HostLog).Count
    $outW = [IO.Path]::Combine($ctx.OutDir, 'e0708-smtc-watch.json')
    $argStr = ConvertTo-E2eArgString -ArgList @($helper, '--watch', [string]$MusicWatchSeconds, '--interval', '0.4', '--app', $needle, '--out', $outW)
    $w = Start-Process -FilePath $py -ArgumentList $argStr -PassThru -WindowStyle Hidden
    [void]$script:E07.Watchers.Add($w)
    Register-E2eCleanup -Name 'smtc-watch' -Action { foreach ($x in $script:E07.Watchers) { if (-not $x.HasExited) { Stop-Process -Id $x.Id -Force -ErrorAction SilentlyContinue } } }
    Write-Host ('    Запись PlaybackStatus {0} c. СЕЙЧАС отправьте в ассистенте запрос с длинным голосовым ответом (например «расскажи подробно про Москву»), музыка должна играть.' -f $MusicWatchSeconds) -ForegroundColor Cyan
    $w.WaitForExit(($MusicWatchSeconds + 30) * 1000) | Out-Null
    $doc = Read-E2eJsonFile -Path $outW
    $lines = @(Get-E07HostLogSince -FromLine $logFrom)
    $art = @((Save-E07Text -Name 'e0708-host-log-excerpt.txt' -Lines $lines), 'e0708-smtc-watch.json')
    if (-not $doc -or -not $doc.supported) { return (New-StepResult -Status FAIL -Detail 'не удалось прочитать SMTC (watch)' -Artifacts $art) }
    $seq = @()
    foreach ($ev in @($doc.timeline)) {
        $st = 'нет сессии'
        if (@($ev.sessions).Count -gt 0) { $st = @($ev.sessions)[0].status }
        $seq += ('{0}@{1}c' -f $st, $ev.t)
    }
    $statuses = @(@($doc.timeline) | ForEach-Object { if (@($_.sessions).Count -gt 0) { @($_.sessions)[0].status } else { 'none' } })
    $pausedAt = -1
    $resumedAfter = $false
    for ($i = 0; $i -lt $statuses.Count; $i++) {
        if ($statuses[$i] -eq 'paused' -and $pausedAt -lt 0 -and $i -gt 0 -and $statuses[0] -eq 'playing') { $pausedAt = $i }
        if ($pausedAt -ge 0 -and $i -gt $pausedAt -and $statuses[$i] -eq 'playing') { $resumedAfter = $true }
    }
    $bad = @($lines | Where-Object { $_ -match 'music duck skipped|music resume failed' })
    $detail = 'PlaybackStatus: ' + ($seq -join ' -> ')
    if ($bad.Count -gt 0) { $detail = $detail + ' | лог: ' + (($bad | Select-Object -First 2 | ForEach-Object { ($_ -replace '^\S+ \S+ ', '') }) -join ' // ') }
    if ($statuses.Count -eq 0 -or $statuses[0] -ne 'playing') { return (New-StepResult -Status FAIL -Detail ($detail + ' | в начале записи музыка не играла - повторите с играющим Dotify') -Artifacts $art) }
    if ($pausedAt -lt 0) { return (New-StepResult -Status FAIL -Detail ($detail + ' | музыка не вставала на паузу во время ответа (был ли озвученный ответ? есть ли music в реестре хоста?)') -Artifacts $art) }
    if (-not $resumedAfter) { return (New-StepResult -Status FAIL -Detail ($detail + ' | после ответа музыка не возобновилась (ResumeMusicAsync)') -Artifacts $art) }
    if ($bad.Count -gt 0) { return (New-StepResult -Status FAIL -Detail $detail -Artifacts $art) }
    return (New-StepResult -Status PASS -Detail $detail -Artifacts $art)
}

# ----------------------------------------------------------------------------- финал

}
finally {
    Invoke-E2eCleanup
}
$exitCode = Save-E2eResult
exit $exitCode
