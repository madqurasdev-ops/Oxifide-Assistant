<#
.SYNOPSIS
  Oxifide-Assistant: e2e-набор для одного прогона на Windows-ПК (Windows PowerShell 5.1 и pwsh 7).

.DESCRIPTION
  Запускает сценарии E01..E08 (scenarios\E0X.ps1), пишет отчёт report.md + results.json + logs\ в папку прогона.
  Статусы шага: PASS / FAIL / SKIP / BLOCKED / MANUAL (MANUAL = нужен человек, ответа не было).
  Код возврата: 1, если есть хоть один FAIL; иначе 0.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tests\e2e-windows\run_all.ps1
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tests\e2e-windows\run_all.ps1 -DryRun -NonInteractive
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tests\e2e-windows\run_all.ps1 -Only E04,E08 -SkipCleanInstall
#>
[CmdletBinding()]
param(
    # Только то, что безопасно без железа/Windows; остальное SKIP. Ничего не ставит и не запускает хост.
    [switch]$DryRun,
    # Сценарии или шаги: E04,E08 или E04-02. Через запятую.
    [string[]]$Only,
    # Исключить сценарии или шаги.
    [string[]]$Skip,
    # Не задавать вопросов: ручные шаги получают MANUAL.
    [switch]$NonInteractive,
    # Корень репозитория (по умолчанию: два уровня выше этой папки).
    [string]$RepoRoot,
    # Папка прогона (по умолчанию <набор>\runs\run-ГГГГММДД-ЧЧММСС).
    [string]$OutDir,
    # Папка моделей (VA_MODELS_DIR). По умолчанию %LOCALAPPDATA%\VoiceAssistant\models.
    [string]$ModelsDir,
    # Модель wake (папка Vosk). По умолчанию <ModelsDir>\vosk-model-small-ru-0.22.
    [string]$WakeModel,
    # Папка с НАСТОЯЩИМИ .vba для E06 (игровые файлы остаются у вас, в отчёт и git не попадают). Или $env:VA_METRO_VOICES.
    [string]$MetroVoices,
    # E01: не гонять scripts\setup.ps1, использовать уже поставленное.
    [switch]$SkipCleanInstall,
    # E01: чистая установка — передать setup.ps1 -Force (пересоздаёт venv и пересобирает хост). По умолчанию ВЫКЛЮЧЕНО, разрушительно, только явно.
    [switch]$CleanInstall,
    # E01: передать setup.ps1 -AgreeCpml (согласие с лицензией Coqui CPML, некоммерческое использование XTTS-v2). По умолчанию ВЫКЛЮЧЕНО, только явно. Без флага и без COQUI_TOS_AGREED=1 установщик XTTS не качает.
    [switch]$AgreeCpml,
    # E01: передать setup.ps1 -SkipXtts (не качать XTTS-v2, ~1.9 ГБ). XTTS проверяет сценарий E05.
    [switch]$SkipXtts,
    # E01: собрать инсталлятор (нужен Inno Setup ISCC.exe).
    [switch]$BuildInstaller,
    # E07: не ждать выгрузки модулей по простою (idleTimeoutSeconds до 5 минут).
    [switch]$SkipIdleWait,
    # E07: пропустить музыку (SMTC/Dotify).
    [switch]$SkipMusic,
    # E01: сколько секунд хост должен прожить до замера RAM.
    [int]$HostAliveSeconds = 30,
    # E04: сколько минут слушать «ложные срабатывания» на фоне речи/ТВ/музыки.
    [int]$FalseWakeMinutes = 5,
    # Показать список сценариев и выйти.
    [switch]$List
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$script:KitRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path (Join-Path $script:KitRoot 'lib') 'Common.ps1')

function Split-ListArg([string[]]$Value) {
    # powershell -File передаёт "a,b" одной строкой
    return @($Value | ForEach-Object { $_ -split '[,;\s]+' } | Where-Object { $_ })
}
$Only = Split-ListArg $Only
$Skip = Split-ListArg $Skip

# ------------------------------------------------------------------ контекст
if (-not $RepoRoot) { $RepoRoot = (Resolve-Path (Join-Path (Join-Path $script:KitRoot '..') '..')).Path }
else { $RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
if (-not $OutDir) { $OutDir = Join-Path (Join-Path $script:KitRoot 'runs') ('run-' + $stamp) }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path
$logDir = Join-Path $OutDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$dataDir = Get-DataDir
if (-not $ModelsDir) {
    if ($env:VA_MODELS_DIR) { $ModelsDir = $env:VA_MODELS_DIR } else { $ModelsDir = Join-Path $dataDir 'models' }
}
if (-not $WakeModel) { $WakeModel = Join-Path $ModelsDir 'vosk-model-small-ru-0.22' }
if (-not $MetroVoices -and $env:VA_METRO_VOICES) { $MetroVoices = $env:VA_METRO_VOICES }
$envFiles = @((Join-Path $RepoRoot '.env'), (Join-Path $dataDir '.env'))
Register-Secrets $envFiles

$isWin = Test-IsWindowsOS
$ctx = [pscustomobject]@{
    KitRoot = $script:KitRoot; RepoRoot = $RepoRoot; RunDir = $OutDir; LogDir = $logDir
    Fixtures = (Join-Path $script:KitRoot 'fixtures'); DryRun = [bool]$DryRun; NonInteractive = [bool]$NonInteractive
    IsWindows = $isWin; ModelsDir = $ModelsDir; WakeModel = $WakeModel; MetroVoices = $MetroVoices; DataDir = $dataDir
    EnvFiles = $envFiles
    Opt = @{ SkipCleanInstall = [bool]$SkipCleanInstall; CleanInstall = [bool]$CleanInstall; AgreeCpml = [bool]$AgreeCpml
             SkipXtts = [bool]$SkipXtts; BuildInstaller = [bool]$BuildInstaller; SkipIdleWait = [bool]$SkipIdleWait
             SkipMusic = [bool]$SkipMusic; HostAliveSeconds = $HostAliveSeconds; FalseWakeMinutes = $FalseWakeMinutes }
    Shared = @{}          # данные между шагами и сценариями (например, результат E04-01 нужен E04-02)
    HostProcess = $null
    Python = @{}
}
$ctx | Add-Member -MemberType ScriptMethod -Name Log -Value { param([string]$Msg) Add-Content -LiteralPath (Join-Path $this.LogDir 'runner.log') -Value ((Get-Date -Format 'HH:mm:ss') + ' ' + (Hide-Secrets $Msg)) -Encoding UTF8 }
foreach ($m in @('voice', 'personality', 'brain', 'memory')) { $ctx.Python[$m] = Get-ModulePython $m $RepoRoot }
$ctx.Python['system'] = Find-SystemPython
$script:KitCtx = $ctx

# ------------------------------------------------------------------ сценарии
$scenarioDir = Join-Path $script:KitRoot 'scenarios'
$scenarios = @()
foreach ($f in (Get-ChildItem -LiteralPath $scenarioDir -Filter 'E*.ps1' | Sort-Object Name)) {
    try {
        $def = . $f.FullName
        if ($def -isnot [hashtable]) { throw "файл не вернул hashtable" }
        $def['File'] = $f.Name
        $scenarios += $def
    } catch {
        $scenarios += @{ Id = $f.BaseName; Title = '(не загрузился)'; Author = '?'; Fill = 'broken'; DependsOn = @(); File = $f.Name
                         LoadError = $_.Exception.Message; Steps = @() }
    }
}

function Test-Selected([string]$Id, [string[]]$List) {
    foreach ($x in $List) {
        if ($Id -eq $x -or $Id.StartsWith($x + '-')) { return $true }
    }
    return $false
}

if ($List) {
    foreach ($s in $scenarios) { Write-Host ($s.Id + '  [' + $s.Fill + ', ' + $s.Author + ']  ' + $s.Title + '  (' + $s.Steps.Count + ' шагов)') }
    exit 0
}

# ------------------------------------------------------------------ прогон
$gitSha = ''
$git = Get-Command git -ErrorAction SilentlyContinue
if ($git) { try { $gitSha = (& $git.Source -C $RepoRoot rev-parse --short HEAD 2>$null) } catch { } }
$psVer = $PSVersionTable.PSVersion.ToString()
$started = Get-Date
Write-Host ''
Write-Host ('Oxifide e2e  |  ' + $started.ToString('yyyy-MM-dd HH:mm:ss') + '  |  PowerShell ' + $psVer + '  |  репо ' + $RepoRoot + ' @ ' + $gitSha) -ForegroundColor Cyan
if ($DryRun) { Write-Host 'РЕЖИМ DryRun: выполняются только шаги, безопасные без железа; остальное SKIP.' -ForegroundColor Yellow }
Write-Host ('Папка прогона: ' + $OutDir)
$ctx.Log("start dry=$DryRun nonint=$NonInteractive repo=$RepoRoot sha=$gitSha ps=$psVer win=$isWin")

$rows = New-Object System.Collections.ArrayList
$scnStatus = @{}
$gateFail = @{}   # сценарий -> упал шаг с Gate = $true (блокирует зависимые сценарии)
$scnOrder = New-Object System.Collections.ArrayList

foreach ($s in $scenarios) {
    $sid = $s.Id
    if ($Only.Count -gt 0 -and -not (Test-Selected $sid $Only) -and -not ($Only | Where-Object { $_.StartsWith($sid + '-') })) { continue }
    if ($Skip.Count -gt 0 -and (Test-Selected $sid $Skip)) { continue }
    [void]$scnOrder.Add($sid)
    Write-Host ''
    Write-Host ("=== " + $sid + ' ' + $s.Title + '  [' + $s.Fill + ']') -ForegroundColor White
    $blockedBy = ''
    foreach ($d in $s.DependsOn) {
        # Отступление от CONTRIBUTING: блокирует не любой FAIL зависимости, а FAIL шага с Gate = $true (установка/старт хоста)
        # или BLOCKED самой зависимости. Иначе, например, пин torch в E01-04 блокировал бы проверки интерфейса E02/E03.
        if ($gateFail.ContainsKey($d) -and $gateFail[$d]) { $blockedBy = $d }
        elseif ($scnStatus.ContainsKey($d) -and $scnStatus[$d] -eq 'BLOCKED') { $blockedBy = $d }
    }
    $critFailed = ''
    $stepStatuses = @()
    if ($s.ContainsKey('LoadError')) {
        $r = New-StepResult FAIL ('сценарий не загрузился: ' + $s.LoadError)
        [void]$rows.Add([pscustomobject]@{ Scn = $sid; Step = $sid + '-00'; Title = 'загрузка сценария'; Type = 'auto'; Expected = ''; Status = $r.Status; Detail = $r.Detail; Metrics = @{}; Seconds = 0 })
        $scnStatus[$sid] = 'FAIL'
        continue
    }
    foreach ($st in $s.Steps) {
        $stepId = $st.Id
        if ($Only.Count -gt 0) {
            $stepSelected = (Test-Selected $stepId $Only) -or (Test-Selected $sid $Only)
            if (-not $stepSelected) { continue }
        }
        if ($Skip.Count -gt 0 -and (Test-Selected $stepId $Skip)) { continue }
        $type = 'auto'; if ($st.ContainsKey('Type')) { $type = $st.Type }
        $exp = ''; if ($st.ContainsKey('Expected')) { $exp = $st.Expected }
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $res = $null
        if ($blockedBy) {
            $res = New-StepResult BLOCKED ('зависит от ' + $blockedBy + ' (FAIL/BLOCKED)')
        } elseif ($critFailed) {
            $res = New-StepResult BLOCKED ('критический шаг ' + $critFailed + ' упал')
        } elseif ($s.Fill -eq 'draft' -and -not $st.ContainsKey('Action')) {
            $res = New-StepResult SKIP 'заглушка: часть ещё не вставлена'
        } elseif ($DryRun -and $type -eq 'manual') {
            $res = New-StepResult MANUAL ('нужен человек: ' + $st.Title)
        } elseif ($DryRun -and (-not $st.ContainsKey('DryRun') -or $st.DryRun -ne 'run')) {
            $res = New-StepResult SKIP 'DryRun: шаг только для Windows/железа/долгий'
        } elseif ($NonInteractive -and $type -eq 'manual') {
            $res = New-StepResult MANUAL ('нужен человек: ' + $st.Title)
        } else {
            Write-Host ('  ' + $stepId + ' ' + $st.Title) -ForegroundColor Gray
            try {
                $out = & $st.Action $ctx
                # шаг мог напечатать лишнее в pipeline: берём последний объект со Status
                $res = $null
                foreach ($o in @($out)) { if ($o -and $o.PSObject.Properties['Status'] -and $o.PSObject.Properties['Detail']) { $res = $o } }
                if (-not $res) { $res = New-StepResult FAIL 'шаг не вернул результат (ожидался New-StepResult)' }
            } catch {
                $res = New-StepResult FAIL ('исключение: ' + (Hide-Secrets $_.Exception.Message))
                $ctx.Log("EXC $stepId : " + $_.ToString())
            }
        }
        $sw.Stop()
        $detail = Hide-Secrets ([string]$res.Detail)
        [void]$rows.Add([pscustomobject]@{ Scn = $sid; Step = $stepId; Title = $st.Title; Type = $type; Expected = $exp
                                           Status = $res.Status; Detail = $detail; Metrics = $res.Metrics; Seconds = [math]::Round($sw.Elapsed.TotalSeconds, 1) })
        $stepStatuses += $res.Status
        $color = 'Gray'
        if ($res.Status -eq 'PASS') { $color = 'Green' } elseif ($res.Status -eq 'FAIL') { $color = 'Red' } elseif ($res.Status -eq 'MANUAL') { $color = 'Yellow' } elseif ($res.Status -eq 'BLOCKED') { $color = 'Magenta' }
        Write-Host ('    ' + $res.Status + '  ' + $detail) -ForegroundColor $color
        $ctx.Log("$stepId $($res.Status) $detail")
        if ($res.Status -eq 'FAIL' -and $st.ContainsKey('Critical') -and $st.Critical) { $critFailed = $stepId }
        if ($res.Status -eq 'FAIL' -and $st.ContainsKey('Gate') -and $st.Gate) { $gateFail[$sid] = $true }
    }
    Stop-Host
    $agg = 'SKIP'
    if ($stepStatuses -contains 'FAIL') { $agg = 'FAIL' }
    elseif ($stepStatuses -contains 'BLOCKED' -and -not ($stepStatuses -contains 'PASS')) { $agg = 'BLOCKED' }
    elseif ($stepStatuses -contains 'BLOCKED') { $agg = 'FAIL' }
    elseif ($stepStatuses -contains 'MANUAL') { $agg = 'MANUAL' }
    elseif ($stepStatuses -contains 'PASS') { $agg = 'PASS' }
    $scnStatus[$sid] = $agg
}
Stop-Host
$finished = Get-Date

# ------------------------------------------------------------------ отчёт
function Format-Cell([string]$t) {
    if (-not $t) { return '' }
    $x = $t -replace "`r?`n", ' ' -replace '\|', '\|'
    if ($x.Length -gt 600) { $x = $x.Substring(0, 600) + '…' }
    return $x
}
function Format-Metrics($m) {
    if ($null -eq $m -or $m.Count -eq 0) { return '' }
    $parts = foreach ($k in ($m.Keys | Sort-Object)) { [string]$k + '=' + [string]$m[$k] }
    return ($parts -join '; ')
}

$counts = @{ PASS = 0; FAIL = 0; SKIP = 0; BLOCKED = 0; MANUAL = 0 }
foreach ($r in $rows) { $counts[$r.Status] = $counts[$r.Status] + 1 }
$md = New-Object System.Text.StringBuilder
[void]$md.AppendLine('# Отчёт e2e Oxifide-Assistant (Windows)')
[void]$md.AppendLine('')
[void]$md.AppendLine('- Начало: ' + $started.ToString('yyyy-MM-dd HH:mm:ss') + ', длительность: ' + [math]::Round(($finished - $started).TotalMinutes, 1) + ' мин')
[void]$md.AppendLine('- Режим: ' + $(if ($DryRun) { 'DryRun' } else { 'полный' }) + $(if ($NonInteractive) { ', без вопросов (-NonInteractive)' } else { ', интерактивный' }))
[void]$md.AppendLine('- Машина: ' + [Environment]::MachineName + ', ОС: ' + [Environment]::OSVersion.VersionString + ', PowerShell ' + $psVer)
[void]$md.AppendLine('- Репозиторий: `' + $RepoRoot + '` @ `' + $gitSha + '`')
$vr = Get-Vram
if ($vr) { [void]$md.AppendLine('- GPU: ' + $vr.Name + ', драйвер ' + $vr.Driver + ', VRAM ' + $vr.UsedMiB + '/' + $vr.TotalMiB + ' МиБ (на момент отчёта)') } else { [void]$md.AppendLine('- GPU: nvidia-smi не найден') }
$kb = @()
foreach ($k in @('NVIDIA_API_KEY', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY')) { $kb += ($k + ': ' + (Get-KeyStatus $k $envFiles)) }
[void]$md.AppendLine('- Ключи Brain (значения не пишутся): ' + ($kb -join ', '))
[void]$md.AppendLine('')
[void]$md.AppendLine('**Итого шагов:** PASS ' + $counts.PASS + ', FAIL ' + $counts.FAIL + ', MANUAL ' + $counts.MANUAL + ', BLOCKED ' + $counts.BLOCKED + ', SKIP ' + $counts.SKIP)
[void]$md.AppendLine('')
[void]$md.AppendLine('## Сценарии')
[void]$md.AppendLine('')
[void]$md.AppendLine('| Сценарий | Название | Статус | PASS | FAIL | MANUAL | BLOCKED | SKIP |')
[void]$md.AppendLine('|---|---|---|---|---|---|---|---|')
foreach ($sid in $scnOrder) {
    $sd = $scenarios | Where-Object { $_.Id -eq $sid } | Select-Object -First 1
    $mine = @($rows | Where-Object { $_.Scn -eq $sid })
    $c = @{ PASS = 0; FAIL = 0; SKIP = 0; BLOCKED = 0; MANUAL = 0 }
    foreach ($r in $mine) { $c[$r.Status] = $c[$r.Status] + 1 }
    [void]$md.AppendLine('| ' + $sid + ' | ' + (Format-Cell $sd.Title) + ' | **' + $scnStatus[$sid] + '** | ' + $c.PASS + ' | ' + $c.FAIL + ' | ' + $c.MANUAL + ' | ' + $c.BLOCKED + ' | ' + $c.SKIP + ' |')
}
foreach ($sid in $scnOrder) {
    $sd = $scenarios | Where-Object { $_.Id -eq $sid } | Select-Object -First 1
    [void]$md.AppendLine('')
    [void]$md.AppendLine('## ' + $sid + ' ' + $sd.Title + ' — ' + $scnStatus[$sid])
    [void]$md.AppendLine('')
    [void]$md.AppendLine('Автор части: ' + $sd.Author + ', заполнение: ' + $sd.Fill)
    [void]$md.AppendLine('')
    [void]$md.AppendLine('| Шаг | Что | Тип | Ожидалось | Статус | Что получено | Метрики | с |')
    [void]$md.AppendLine('|---|---|---|---|---|---|---|---|')
    foreach ($r in @($rows | Where-Object { $_.Scn -eq $sid })) {
        [void]$md.AppendLine('| ' + $r.Step + ' | ' + (Format-Cell $r.Title) + ' | ' + $r.Type + ' | ' + (Format-Cell $r.Expected) + ' | **' + $r.Status + '** | ' + (Format-Cell $r.Detail) + ' | ' + (Format-Cell (Format-Metrics $r.Metrics)) + ' | ' + $r.Seconds + ' |')
    }
}
[void]$md.AppendLine('')
$fails = @($rows | Where-Object { $_.Status -eq 'FAIL' })
if ($fails.Count -gt 0) {
    [void]$md.AppendLine('## Что упало (для Оркестратора: что сделал → что ожидал → что получил)')
    [void]$md.AppendLine('')
    foreach ($r in $fails) {
        [void]$md.AppendLine('- **' + $r.Step + '** ' + $r.Title + ' — ожидалось: ' + (Format-Cell $r.Expected) + '; получено: ' + (Format-Cell $r.Detail))
    }
    [void]$md.AppendLine('')
}
$manual = @($rows | Where-Object { $_.Status -eq 'MANUAL' })
if ($manual.Count -gt 0) {
    [void]$md.AppendLine('## Ждёт человека (MadQura)')
    [void]$md.AppendLine('')
    foreach ($r in $manual) { [void]$md.AppendLine('- ' + $r.Step + ': ' + (Format-Cell $r.Title) + ' — ожидается: ' + (Format-Cell $r.Expected)) }
    [void]$md.AppendLine('')
}
[void]$md.AppendLine('Логи шагов: `' + $logDir + '`. Ключи Brain в логи и отчёт не попадают (значения маскируются). Игровых файлов Metro в отчёте нет.')
$reportPath = Join-Path $OutDir 'report.md'
Write-Utf8Bom $reportPath $md.ToString()
$json = [pscustomobject]@{ started = $started.ToString('s'); finished = $finished.ToString('s'); dryRun = [bool]$DryRun; nonInteractive = [bool]$NonInteractive
                           repo = $RepoRoot; sha = $gitSha; powershell = $psVer; counts = $counts; scenarios = $scnStatus; steps = $rows }
Write-Utf8Bom (Join-Path $OutDir 'results.json') ($json | ConvertTo-Json -Depth 8)

Write-Host ''
Write-Host ('ИТОГО: PASS ' + $counts.PASS + '  FAIL ' + $counts.FAIL + '  MANUAL ' + $counts.MANUAL + '  BLOCKED ' + $counts.BLOCKED + '  SKIP ' + $counts.SKIP) -ForegroundColor Cyan
Write-Host ('Отчёт: ' + $reportPath) -ForegroundColor Cyan
if ($counts.FAIL -gt 0) { exit 1 }
exit 0
