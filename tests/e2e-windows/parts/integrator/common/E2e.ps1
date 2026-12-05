<#
  E2e.ps1 - общие функции набора e2e (роль integrator). Подключается dot-source'ом:  . "$PSScriptRoot\..\common\E2e.ps1"
  Windows PowerShell 5.1 (и pwsh 7). Файл UTF-8 с BOM. Без ??, ?., тернарного ?:, &&/||, ForEach-Object -Parallel.
  Контракт результата: ../README.md (статусы PASS/FAIL/SKIP/MANUAL, <OutDir>/<scenario>-result.json).
#>

$script:E2e = $null
$script:E2eIsWindows = ([Environment]::OSVersion.Platform -eq 'Win32NT')
$script:E2eKitRoot = (Resolve-Path ([IO.Path]::Combine($PSScriptRoot, '..'))).Path

# ----------------------------------------------------------------------------- инициализация, лог, JSON

function Initialize-E2e {
    param(
        [Parameter(Mandatory = $true)][string]$Scenario,
        [string]$RepoRoot,
        [string]$OutDir,
        [switch]$NonInteractive,
        [hashtable]$Params
    )
    $root = Find-E2eRepoRoot -Hint $RepoRoot
    if (-not $OutDir) {
        $OutDir = [IO.Path]::Combine($script:E2eKitRoot, 'results', (Get-Date -Format 'yyyyMMdd-HHmmss'))
    }
    $OutDir = [IO.Path]::GetFullPath($OutDir)
    [void](New-Item -ItemType Directory -Force -Path $OutDir)
    $script:E2e = @{
        Scenario       = $Scenario
        RepoRoot       = $root
        OutDir         = $OutDir
        NonInteractive = [bool]$NonInteractive
        StartedAt      = (Get-Date)
        Steps          = (New-Object System.Collections.ArrayList)
        Cleanups       = (New-Object System.Collections.ArrayList)
        LogFile        = [IO.Path]::Combine($OutDir, ($Scenario + '.log'))
        Params         = $Params
        Secrets        = @()
        Env            = @{}
    }
    if ($root) {
        $script:E2e.Env = Read-E2eDotEnv -Path ([IO.Path]::Combine($root, '.env'))
        $script:E2e.Secrets = Get-E2eSecretValues -DotEnv $script:E2e.Env
    }
    Write-E2eLog ('сценарий {0}: RepoRoot={1} OutDir={2} NonInteractive={3} PS={4} {5}' -f $Scenario, $root, $OutDir, [bool]$NonInteractive, $PSVersionTable.PSVersion, [Environment]::OSVersion.VersionString)
    return $script:E2e
}

function Get-E2eState { return $script:E2e }

function Find-E2eRepoRoot {
    param([string]$Hint)
    $cands = New-Object System.Collections.ArrayList
    if ($Hint) { [void]$cands.Add($Hint) }
    if ($env:VA_REPO_ROOT) { [void]$cands.Add($env:VA_REPO_ROOT) }
    [void]$cands.Add((Get-Location).Path)
    [void]$cands.Add($script:E2eKitRoot)
    foreach ($c in $cands) {
        $d = $c
        for ($i = 0; $i -lt 6 -and $d; $i++) {
            if ((Test-Path -LiteralPath ([IO.Path]::Combine($d, 'host', 'modules.json'))) -and (Test-Path -LiteralPath ([IO.Path]::Combine($d, 'modules')))) {
                return (Resolve-Path -LiteralPath $d).Path
            }
            $d = Split-Path -Parent $d
        }
    }
    return $null
}

function Mask-E2eText {
    param([string]$Text)
    if ($null -eq $Text) { return $Text }
    $s = $Text
    if ($script:E2e) {
        foreach ($v in $script:E2e.Secrets) {
            if ($v -and $v.Length -ge 6) { $s = $s.Replace($v, '***') }
        }
    }
    $s = [regex]::Replace($s, '(?i)\b(nvapi-|sk-or-v1-|sk-|AIza|ghp_|xox[bap]-)[A-Za-z0-9_\-]{16,}', '$1***')
    $s = [regex]::Replace($s, '(?im)^(\s*[A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*\s*=\s*)(\S.*)$', '$1***')
    return $s
}

function Write-E2eLog {
    param([string]$Message, [string]$Level = 'INFO')
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss.fff'), $Level, (Mask-E2eText $Message)
    Write-Host $line
    if ($script:E2e) {
        try { [IO.File]::AppendAllText($script:E2e.LogFile, $line + [Environment]::NewLine, (New-Object Text.UTF8Encoding($true))) } catch { Write-Verbose 'лог недоступен' }
    }
}

function Read-E2eDotEnv {
    param([string]$Path)
    $r = @{}
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $r }
    foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $v = $Matches[2]
            if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) { $v = $v.Substring(1, $v.Length - 2) }
            $r[$Matches[1]] = $v
        }
    }
    return $r
}

function Get-E2eSecretValues {
    param([hashtable]$DotEnv)
    $vals = New-Object System.Collections.ArrayList
    foreach ($k in $DotEnv.Keys) {
        if ($k -match '(KEY|TOKEN|SECRET|PASSWORD|PASS)' -and $DotEnv[$k] -and $DotEnv[$k].Length -ge 6) { [void]$vals.Add([string]$DotEnv[$k]) }
    }
    return @($vals)
}

function Get-E2eKeyPresence {
    # в отчёт идёт только «задан/не задан», не значение
    param([string[]]$Names = @('NVIDIA_API_KEY', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY'))
    $r = @{}
    foreach ($n in $Names) {
        $v = [Environment]::GetEnvironmentVariable($n)
        if (-not $v -and $script:E2e) { $v = $script:E2e.Env[$n] }
        $r[$n] = [bool]$v
    }
    return $r
}

# ----------------------------------------------------------------------------- шаги

function New-StepResult {
    param(
        [Parameter(Mandatory = $true)][ValidateSet('PASS', 'FAIL', 'SKIP', 'MANUAL')][string]$Status,
        [string]$Detail = '',
        [string[]]$Artifacts = @(),
        [hashtable]$Metrics
    )
    return @{ Status = $Status; Detail = $Detail; Artifacts = @($Artifacts); Metrics = $Metrics }
}

function Invoke-E2eStep {
    <#
      Выполняет один шаг независимо от остальных: исключение = FAIL, прогон идёт дальше.
      -Body возвращает New-StepResult (последний hashtable со Status в выводе).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][ValidateSet('AUTO', 'MANUAL')][string]$Kind,
        [string]$Expected = '',
        [Parameter(Mandatory = $true)][scriptblock]$Body
    )
    Write-Host ''
    Write-E2eLog ('--- {0} [{1}] {2}' -f $Id, $Kind, $Title)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $res = $null
    try {
        $out = @(& $Body)
        $cand = @($out | Where-Object { $_ -is [hashtable] -and $_.ContainsKey('Status') })
        if ($cand.Count -gt 0) { $res = $cand[$cand.Count - 1] }
        else { $res = New-StepResult -Status FAIL -Detail 'шаг не вернул результат (внутренняя ошибка сценария)' }
    }
    catch {
        $res = New-StepResult -Status FAIL -Detail ('исключение: ' + $_.Exception.Message)
        Write-E2eLog ($_ | Out-String) 'ERROR'
    }
    $sw.Stop()
    $rec = [ordered]@{
        id              = $Id
        title           = $Title
        kind            = $Kind
        status          = $res.Status
        expected        = $Expected
        detail          = (Mask-E2eText ([string]$res.Detail))
        durationSeconds = [math]::Round($sw.Elapsed.TotalSeconds, 1)
        artifacts       = @($res.Artifacts)
        metrics         = $res.Metrics
    }
    [void]$script:E2e.Steps.Add($rec)
    $color = 'Green'
    if ($res.Status -eq 'FAIL') { $color = 'Red' } elseif ($res.Status -eq 'SKIP') { $color = 'DarkGray' } elseif ($res.Status -eq 'MANUAL') { $color = 'Yellow' }
    Write-Host ('[{0}] {1}: {2}' -f $res.Status, $Id, $rec.detail) -ForegroundColor $color
    if ($script:E2e.LogFile) { try { [IO.File]::AppendAllText($script:E2e.LogFile, ('[{0}] {1}: {2}' -f $res.Status, $Id, $rec.detail) + [Environment]::NewLine, (New-Object Text.UTF8Encoding($true))) } catch { Write-Verbose 'лог недоступен' } }
}

function Get-E2eStepStatus {
    param([string]$Id)
    foreach ($s in $script:E2e.Steps) { if ($s.id -eq $Id) { return $s.status } }
    return $null
}

function Test-E2eStepFailed {
    param([string[]]$Id)
    foreach ($i in $Id) { if ((Get-E2eStepStatus $i) -eq 'FAIL') { return $true } }
    return $false
}

function Read-E2eAnswer {
    <# Ручной шаг: y -> PASS, n -> FAIL, s -> SKIP. При -NonInteractive вопроса нет: статус MANUAL, не провал. #>
    param([Parameter(Mandatory = $true)][string]$Question, [string]$Hint = '', [string[]]$Artifacts = @())
    if ($script:E2e.NonInteractive) {
        return (New-StepResult -Status MANUAL -Detail ('ручная проверка (без ответа, -NonInteractive): ' + $Question) -Artifacts $Artifacts)
    }
    if ($Hint) { Write-Host ('    ' + $Hint) -ForegroundColor Cyan }
    $a = ''
    while ($a -notin @('y', 'n', 's')) {
        $a = (Read-Host ('{0} [y=да / n=нет / s=пропустить]' -f $Question)).Trim().ToLowerInvariant()
        if ($a -eq 'д') { $a = 'y' } elseif ($a -eq 'н') { $a = 'n' } elseif ($a -eq 'п') { $a = 's' }
    }
    $note = ''
    if ($a -eq 'n') { $note = (Read-Host 'Что именно не так (одна строка, можно пусто)').Trim() }
    if ($a -eq 'y') { return (New-StepResult -Status PASS -Detail ('подтверждено вручную: ' + $Question) -Artifacts $Artifacts) }
    if ($a -eq 'n') { return (New-StepResult -Status FAIL -Detail ('ручная проверка не пройдена: ' + $Question + ' ' + $note) -Artifacts $Artifacts) }
    return (New-StepResult -Status SKIP -Detail ('пропущено вручную: ' + $Question) -Artifacts $Artifacts)
}

function Save-E2eResult {
    <# Пишет <OutDir>/<scenario>-result.json и маскирует секреты во всех текстовых артефактах. Возвращает код возврата. #>
    $s = $script:E2e
    $failed = @($s.Steps | Where-Object { $_.status -eq 'FAIL' }).Count
    $exit = 0
    if ($failed -gt 0) { $exit = 1 }
    $counts = [ordered]@{ PASS = 0; FAIL = 0; SKIP = 0; MANUAL = 0 }
    foreach ($st in $s.Steps) { $counts[$st.status] = $counts[$st.status] + 1 }
    $doc = [ordered]@{
        scenario      = $s.Scenario
        startedAt     = $s.StartedAt.ToString('yyyy-MM-ddTHH:mm:sszzz')
        finishedAt    = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
        exitCode      = $exit
        summary       = $counts
        environment   = [ordered]@{
            os         = [Environment]::OSVersion.VersionString
            powershell = [string]$PSVersionTable.PSVersion
            machine    = $env:COMPUTERNAME
            repoRoot   = $s.RepoRoot
            nonInteractive = $s.NonInteractive
            apiKeysSet = (Get-E2eKeyPresence)
        }
        parameters    = $s.Params
        steps         = @($s.Steps)
    }
    $json = $doc | ConvertTo-Json -Depth 8
    $path = [IO.Path]::Combine($s.OutDir, ($s.Scenario + '-result.json'))
    [IO.File]::WriteAllText($path, (Mask-E2eText $json), (New-Object Text.UTF8Encoding($false)))
    foreach ($f in (Get-ChildItem -LiteralPath $s.OutDir -Recurse -File -ErrorAction SilentlyContinue)) { if ($f.Length -eq 0 -and $f.Name -match '\.(stdout|stderr)\.txt$') { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue } }
    Protect-E2eArtifacts
    Write-Host ''
    Write-E2eLog ('итог {0}: PASS={1} FAIL={2} SKIP={3} MANUAL={4} -> {5}' -f $s.Scenario, $counts.PASS, $counts.FAIL, $counts.SKIP, $counts.MANUAL, $path)
    return $exit
}

function Protect-E2eArtifacts {
    # Страховка: значения ключей из .env не должны попасть в сдаваемые файлы.
    $s = $script:E2e
    if (-not $s.Secrets -or $s.Secrets.Count -eq 0) { return }
    foreach ($f in (Get-ChildItem -LiteralPath $s.OutDir -Recurse -File -ErrorAction SilentlyContinue)) {
        if ($f.Extension -notin @('.json', '.log', '.txt', '.md')) { continue }
        if ($f.Length -gt 20MB) { continue }
        try {
            $t = [IO.File]::ReadAllText($f.FullName)
            $m = Mask-E2eText $t
            if ($m -ne $t) { [IO.File]::WriteAllText($f.FullName, $m, (New-Object Text.UTF8Encoding($false))) }
        } catch { Write-Verbose ('не удалось замаскировать ' + $f.FullName) }
    }
}

# ----------------------------------------------------------------------------- cleanup

function Register-E2eCleanup {
    param([Parameter(Mandatory = $true)][scriptblock]$Action, [string]$Name = '')
    [void]$script:E2e.Cleanups.Add(@{ Name = $Name; Action = $Action })
}

function Invoke-E2eCleanup {
    $list = @($script:E2e.Cleanups)
    [array]::Reverse($list)
    foreach ($c in $list) {
        try { & $c.Action } catch { Write-E2eLog ('cleanup {0}: {1}' -f $c.Name, $_.Exception.Message) 'WARN' }
    }
    $script:E2e.Cleanups.Clear()
}

# ----------------------------------------------------------------------------- процессы

function ConvertTo-E2eArgString {
    # Windows PowerShell 5.1: у Start-Process / ProcessStartInfo нет ArgumentList-массива, склеиваем и экранируем сами.
    param([string[]]$ArgList)
    $parts = foreach ($a in $ArgList) {
        if ($null -eq $a) { $a = '' }
        if ($a.Length -gt 0 -and $a -notmatch '[\s"]') { $a }
        else { '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' }
    }
    return ($parts -join ' ')
}

function Invoke-E2eProcess {
    <#
      Внешний процесс с таймаутом. stdout/stderr -> файлы в OutDir (с маскированием после), живой хвост в консоль (-Tail).
      Возвращает объект: ExitCode, TimedOut, Seconds, StdoutPath, StderrPath, Stdout, Stderr.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory = $true)][string]$Name,
        [int]$TimeoutSec = 120,
        [string]$WorkDir,
        [hashtable]$Env,
        [switch]$Tail,
        [switch]$OemOutput
    )
    $enc = [Text.Encoding]::UTF8
    $gcEnc = 'UTF8'
    if ($OemOutput) {
        $enc = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
        $gcEnc = 'Oem'
    }
    $so = [IO.Path]::Combine($script:E2e.OutDir, ($Name + '.stdout.txt'))
    $se = [IO.Path]::Combine($script:E2e.OutDir, ($Name + '.stderr.txt'))
    foreach ($p in @($so, $se)) { if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }
    $saved = @{}
    $envAll = @{ PYTHONUTF8 = '1'; PYTHONIOENCODING = 'utf-8' }
    if ($Env) { foreach ($k in $Env.Keys) { $envAll[$k] = $Env[$k] } }
    foreach ($k in $envAll.Keys) {
        $saved[$k] = [Environment]::GetEnvironmentVariable($k)
        [Environment]::SetEnvironmentVariable($k, [string]$envAll[$k])
    }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $timedOut = $false
    $exit = $null
    $startErr = $null
    try {
        $sp = @{ FilePath = $File; PassThru = $true; NoNewWindow = $true; RedirectStandardOutput = $so; RedirectStandardError = $se }
        $argStr = ConvertTo-E2eArgString -ArgList $Arguments
        if ($argStr) { $sp['ArgumentList'] = $argStr }
        if ($WorkDir) { $sp['WorkingDirectory'] = $WorkDir }
        $proc = Start-Process @sp
        $null = $proc.Handle   # кеширует ExitCode в 5.1
        $printed = 0
        while (-not $proc.HasExited) {
            Start-Sleep -Milliseconds 500
            if ($Tail -and (Test-Path -LiteralPath $so)) {
                try {
                    $lines = @(Get-Content -LiteralPath $so -Encoding $gcEnc -ErrorAction Stop)
                    if ($lines.Count -gt $printed) { $lines[$printed..($lines.Count - 1)] | ForEach-Object { Write-Host ('    | ' + (Mask-E2eText $_)) }; $printed = $lines.Count }
                } catch { Write-Verbose 'хвост недоступен' }
            }
            if ($sw.Elapsed.TotalSeconds -ge $TimeoutSec) {
                $timedOut = $true
                Stop-E2eProcessTree -ProcessId $proc.Id
                break
            }
        }
        if (-not $timedOut) { $proc.WaitForExit(); $exit = $proc.ExitCode }
    }
    catch { $startErr = $_.Exception.Message }
    finally {
        foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
    }
    $sw.Stop()
    $stdout = ''
    $stderr = ''
    if (Test-Path -LiteralPath $so) { $stdout = Mask-E2eText ([IO.File]::ReadAllText($so, $enc)) ; [IO.File]::WriteAllText($so, $stdout, (New-Object Text.UTF8Encoding($false))) }
    if (Test-Path -LiteralPath $se) { $stderr = Mask-E2eText ([IO.File]::ReadAllText($se, $enc)) ; [IO.File]::WriteAllText($se, $stderr, (New-Object Text.UTF8Encoding($false))) }
    if ($startErr) { $stderr = $stderr + "`n[start] " + $startErr }
    return [pscustomobject]@{
        ExitCode = $exit; TimedOut = $timedOut; Seconds = [math]::Round($sw.Elapsed.TotalSeconds, 1)
        StdoutPath = $so; StderrPath = $se; Stdout = $stdout; Stderr = $stderr; StartError = $startErr
    }
}

function Get-E2eRelPath {
    param([string]$Path)
    $base = $script:E2e.OutDir.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    if ($Path.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) { return $Path.Substring($base.Length) }
    return $Path
}

function Read-E2eJsonFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $t = [IO.File]::ReadAllText($Path)
    if (-not $t.Trim()) { return $null }
    try { return ($t | ConvertFrom-Json) } catch { return $null }
}

function Get-E2eProcessList {
    <# Все процессы: Pid, ParentPid, Name, CommandLine, WorkingSetMb. Windows: CIM; иначе ps (для проверки на Linux). #>
    $r = New-Object System.Collections.ArrayList
    if ($script:E2eIsWindows) {
        foreach ($p in (Get-CimInstance -ClassName Win32_Process)) {
            [void]$r.Add([pscustomobject]@{ Pid = [int]$p.ProcessId; ParentPid = [int]$p.ParentProcessId; Name = [string]$p.Name; CommandLine = [string]$p.CommandLine; WorkingSetMb = [math]::Round(([double]$p.WorkingSetSize) / 1MB, 1) })
        }
    }
    else {
        $lines = & /bin/ps -eo 'pid=,ppid=,rss=,args=' 2>$null
        foreach ($l in $lines) {
            if ($l -match '^\s*(\d+)\s+(\d+)\s+(\d+)\s+(.*)$') {
                $cmd = $Matches[4]
                [void]$r.Add([pscustomobject]@{ Pid = [int]$Matches[1]; ParentPid = [int]$Matches[2]; Name = ($cmd -split '\s+')[0]; CommandLine = $cmd; WorkingSetMb = [math]::Round(([double]$Matches[3]) / 1024, 1) })
            }
        }
    }
    return @($r)
}

function Get-E2eDescendants {
    param([int]$RootPid, [object[]]$All)
    if (-not $All) { $All = Get-E2eProcessList }
    $result = New-Object System.Collections.ArrayList
    $queue = New-Object System.Collections.Queue
    $queue.Enqueue($RootPid)
    $seen = @{ $RootPid = $true }
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue()
        foreach ($p in $All) {
            if ($p.ParentPid -eq $cur -and -not $seen.ContainsKey($p.Pid)) { $seen[$p.Pid] = $true; [void]$result.Add($p); $queue.Enqueue($p.Pid) }
        }
    }
    return @($result)
}

function Get-E2eModuleProcesses {
    <#
      Процессы Python-модулей (python -m va_<name>[.sub]) среди потомков хоста (или всех процессов, если RootPid не задан).
      Возвращает по одному объекту на процесс: Module, Pid, ParentPid, WorkingSetMb, CommandLine.
      Замечание: venv\Scripts\python.exe на Windows может быть лаунчером с дочерним python.exe - в RAM модуля суммируются оба (+несколько МБ).
    #>
    param([int]$RootPid = 0)
    $all = Get-E2eProcessList
    $scope = $all
    if ($RootPid -gt 0) { $scope = Get-E2eDescendants -RootPid $RootPid -All $all }
    $out = New-Object System.Collections.ArrayList
    foreach ($p in $scope) {
        if ($p.CommandLine -match '(?i)-m\s+va_([a-z0-9]+)') {
            [void]$out.Add([pscustomobject]@{ Module = $Matches[1]; Pid = $p.Pid; ParentPid = $p.ParentPid; WorkingSetMb = $p.WorkingSetMb; CommandLine = $p.CommandLine })
        }
    }
    return @($out)
}

function Get-E2eModuleRam {
    # hashtable имя-модуля -> суммарный WorkingSet, МБ
    param([object[]]$ModuleProcesses)
    $r = @{}
    foreach ($m in $ModuleProcesses) {
        if ($r.ContainsKey($m.Module)) { $r[$m.Module] = [math]::Round($r[$m.Module] + $m.WorkingSetMb, 1) } else { $r[$m.Module] = $m.WorkingSetMb }
    }
    return $r
}

function Get-E2eProcessRamMb {
    param([int]$ProcessId)
    $p = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $p) { return $null }
    return @{ WorkingSetMb = [math]::Round($p.WorkingSet64 / 1MB, 1); PrivateMb = [math]::Round($p.PrivateMemorySize64 / 1MB, 1) }
}

function Stop-E2eProcessTree {
    param([int]$ProcessId)
    if ($script:E2eIsWindows) {
        & taskkill.exe /PID $ProcessId /T /F 2>&1 | Out-Null
    }
    else {
        $kids = Get-E2eDescendants -RootPid $ProcessId
        foreach ($k in $kids) { Stop-Process -Id $k.Pid -Force -ErrorAction SilentlyContinue }
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    }
}

# ----------------------------------------------------------------------------- пути проекта

function Get-E2eDataDir {
    $d = $env:VA_DATA_DIR
    if (-not $d -and $script:E2e) { $d = $script:E2e.Env['VA_DATA_DIR'] }
    if ($d) { return [Environment]::ExpandEnvironmentVariables($d.Trim()) }
    if ($script:E2eIsWindows) {
        $base = $env:LOCALAPPDATA
        if (-not $base) { $base = [Environment]::GetFolderPath('LocalApplicationData') }
        return [IO.Path]::Combine($base, 'VoiceAssistant')
    }
    $xdg = $env:XDG_DATA_HOME
    if (-not $xdg) { $xdg = [IO.Path]::Combine($HOME, '.local', 'share') }
    return [IO.Path]::Combine($xdg, 'voice-assistant')
}

function Get-E2eLogDir { return [IO.Path]::Combine((Get-E2eDataDir), 'logs') }

function Get-E2eModulePython {
    param([string]$Module)
    $root = $script:E2e.RepoRoot
    if ($script:E2eIsWindows) { return [IO.Path]::Combine($root, 'modules', $Module, '.venv', 'Scripts', 'python.exe') }
    return [IO.Path]::Combine($root, 'modules', $Module, '.venv', 'bin', 'python')
}

function Get-E2eModuleEnv {
    <# Окружение для запуска модуля вне хоста: только пути (не секреты) из .env + изолированный VA_DATA_DIR (если -TempData). #>
    param([string]$Module, [switch]$TempData)
    $e = @{}
    foreach ($k in @('VA_MODELS_DIR', 'VA_VOSK_MODEL_DIR', 'VA_XTTS_MODEL_DIR', 'VA_VOICE_REF', 'VA_TTS_ENGINE', 'VA_MUSIC_BACKEND', 'VA_MUSIC_DOTYFI_APP_IDS', 'VA_MUSIC_SMTC_APP', 'VA_MUSIC_TIMEOUT_S')) {
        $v = [Environment]::GetEnvironmentVariable($k)
        if (-not $v) { $v = $script:E2e.Env[$k] }
        if ($v) { $e[$k] = $v }
    }
    if (-not $e.ContainsKey('VA_MODELS_DIR')) { $e['VA_MODELS_DIR'] = [IO.Path]::Combine((Get-E2eDataDir), 'models') }
    if ($TempData) { $e['VA_DATA_DIR'] = [IO.Path]::Combine($script:E2e.OutDir, ('data-' + $Module)) }
    elseif ($env:VA_DATA_DIR) { $e['VA_DATA_DIR'] = $env:VA_DATA_DIR }
    return $e
}

function Get-E2eSystemPython {
    # Python 3.11 для хелперов, которым не нужен venv модуля (stdlib only): py -3.11, затем python / python3.
    $cands = @(@('py', '-3.11'), @('python'), @('python3'))
    foreach ($c in $cands) {
        $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $extra = @()
        if ($c.Count -gt 1) { $extra = @($c[1]) }
        try {
            $v = & $cmd.Source @extra --version 2>&1
            if ("$v" -match 'Python 3\.(\d+)' -and [int]$Matches[1] -ge 8) { return @{ File = $cmd.Source; Prefix = $extra; Version = "$v".Trim() } }
        } catch { Write-Verbose ('python-кандидат не подошёл: ' + $c[0]) }
    }
    return $null
}

function Invoke-E2eMcp {
    <#
      Запускает common/mcp_health.py: один MCP-сеанс с модулем (initialize -> tools/list -> шаги). Возвращает разобранный JSON
      (ok, serverInfo, tools[], steps[]) или $null; -Name задаёт имена файлов артефактов.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Module,
        [Parameter(Mandatory = $true)][string]$Name,
        [string]$ServerPython,
        [string]$Cwd,
        [hashtable]$Env,
        [string]$Steps,
        [int]$TimeoutSec = 180,
        [string]$HelperPython
    )
    if (-not $ServerPython) { $ServerPython = Get-E2eModulePython -Module ($Module -replace '^va_', '') }
    $helper = [IO.Path]::Combine($script:E2eKitRoot, 'common', 'mcp_health.py')
    $outFile = [IO.Path]::Combine($script:E2e.OutDir, ($Name + '.json'))
    $cmdArgs = @($helper, '--python', $ServerPython, '--module', $Module, '--out', $outFile, '--startup-timeout', '120', '--call-timeout', '60')
    if ($Cwd) { $cmdArgs += @('--cwd', $Cwd) }
    if ($Env) { foreach ($k in $Env.Keys) { $cmdArgs += @('--env', ('{0}={1}' -f $k, $Env[$k])) } }
    if ($Steps) {
        $stepsFile = [IO.Path]::Combine($script:E2e.OutDir, ($Name + '.steps.json'))
        [IO.File]::WriteAllText($stepsFile, $Steps, (New-Object Text.UTF8Encoding($false)))
        $cmdArgs += @('--steps', ('@' + $stepsFile))
    }
    $hp = $HelperPython
    $prefix = @()
    if (-not $hp) {
        $sys = Get-E2eSystemPython
        if ($sys) { $hp = $sys.File; $prefix = @($sys.Prefix) } else { $hp = $ServerPython }
    }
    $r = Invoke-E2eProcess -File $hp -Arguments (@($prefix) + $cmdArgs) -Name ($Name + '.helper') -TimeoutSec $TimeoutSec
    $doc = Read-E2eJsonFile -Path $outFile
    return [pscustomobject]@{ Run = $r; Doc = $doc; OutFile = $outFile }
}
