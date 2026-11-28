# Oxifide-Assistant e2e (Windows): общие функции. Совместимо с Windows PowerShell 5.1 и pwsh 7.
# Файл UTF-8 с BOM. Нельзя: ?? ?. a?b:c && || -Parallel -AsHashtable, Join-Path с 3+ аргументами, $IsWindows.
Set-StrictMode -Off

$script:SecretValues = @()

function Test-IsWindowsOS {
    return ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT)
}

function Join-KitPath([string]$Base, [string]$Rel) {
    # Относительный путь с \ или / -> путь текущей ОС (одинаково работает в Windows PowerShell 5.1 и pwsh на Linux).
    $sep = [string][IO.Path]::DirectorySeparatorChar
    return (Join-Path $Base ($Rel -replace '[\\/]', $sep))
}

function Get-KitText([string]$Path) {
    return [System.IO.File]::ReadAllText($Path, (New-Object System.Text.UTF8Encoding($false)))
}

function Write-Utf8Bom([string]$Path, [string]$Text) {
    $enc = New-Object System.Text.UTF8Encoding($true)
    [System.IO.File]::WriteAllText($Path, $Text, $enc)
}

# ---------------------------------------------------------------- секреты
function Register-Secrets([string[]]$EnvFiles) {
    # Запоминаем значения ключей из env и .env, чтобы вырезать их из логов/отчёта. Сами значения никуда не пишем.
    $vals = New-Object System.Collections.ArrayList
    foreach ($e in (Get-ChildItem Env:)) {
        if ($e.Name -match '(KEY|TOKEN|SECRET|PASSWORD)' -and $e.Value -and $e.Value.Length -ge 8) { [void]$vals.Add($e.Value) }
    }
    foreach ($f in $EnvFiles) {
        if ($f -and (Test-Path -LiteralPath $f)) {
            foreach ($line in (Get-Content -LiteralPath $f -Encoding UTF8)) {
                if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') {
                    $n = $Matches[1]; $v = $Matches[2].Trim().Trim('"').Trim("'")
                    if ($n -match '(KEY|TOKEN|SECRET|PASSWORD)' -and $v.Length -ge 8) { [void]$vals.Add($v) }
                }
            }
        }
    }
    $script:SecretValues = @($vals | Select-Object -Unique)
}

function Hide-Secrets([string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return $Text }
    foreach ($s in $script:SecretValues) { $Text = $Text.Replace($s, '***') }
    $Text = [regex]::Replace($Text, '(?i)\b(nvapi-|AIza|sk-or-v1-|sk-)[A-Za-z0-9_\-]{16,}', '***')
    return $Text
}

function Get-KeyStatus([string]$Name, [string[]]$EnvFiles) {
    # «задан»/«не задан» без значения
    $v = [Environment]::GetEnvironmentVariable($Name)
    if ($v) { return 'задан' }
    foreach ($f in $EnvFiles) {
        if ($f -and (Test-Path -LiteralPath $f)) {
            foreach ($line in (Get-Content -LiteralPath $f -Encoding UTF8)) {
                if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(\S+)')) { return 'задан' }
            }
        }
    }
    return 'не задан'
}

# ---------------------------------------------------------------- результаты шагов
function New-StepResult {
    param([string]$Status, [string]$Detail = '', [hashtable]$Metrics = $null)
    $s = $Status.ToUpper()
    if (@('PASS', 'FAIL', 'SKIP', 'BLOCKED', 'MANUAL') -notcontains $s) { $s = 'FAIL'; $Detail = "неизвестный статус '$Status'. $Detail" }
    $m = $Metrics
    if ($null -eq $m) { $m = @{} }
    return [pscustomobject]@{ Status = $s; Detail = $Detail; Metrics = $m }
}

function Ask-YesNo {
    param([string]$Question, [string]$Hint = '')
    # Возвращает StepResult: y -> PASS, n -> FAIL, s -> SKIP, без человека (-NonInteractive) -> MANUAL.
    $ctx = $script:KitCtx
    if ($ctx -and ($ctx.NonInteractive -or $ctx.DryRun)) {
        return (New-StepResult MANUAL ("нужен человек: " + $Question))
    }
    $refDir = Join-Path $ctx.Fixtures 'ui-refs'
    $Hint = $Hint.Replace('/workspace/wt/core-host-ui-v3-shots/', ($refDir + [IO.Path]::DirectorySeparatorChar))
    $Hint = $Hint.Replace('refs/error-', ($refDir + [IO.Path]::DirectorySeparatorChar + 'error-'))
    if ($Hint -match '\.png' -and $Hint -notmatch [regex]::Escape($refDir)) { $Hint = $Hint + '  [эталоны: ' + $refDir + ']' }
    if ($Hint) { Write-Host ("    Что сделать: " + $Hint) -ForegroundColor DarkCyan }
    while ($true) {
        $a = Read-Host ("    " + $Question + " [y=да / n=нет / s=пропустить]")
        $t = ''
        if ($a) { $t = $a.Trim().ToLower() }
        if ($t -eq 'y' -or $t -eq 'д' -or $t -eq 'да') { return (New-StepResult PASS 'MadQura: да') }
        if ($t -eq 'n' -or $t -eq 'н' -or $t -eq 'нет') {
            $why = Read-Host '    Что именно не так (одной строкой, Enter — пропустить)'
            $d = 'MadQura: нет'
            if ($why) { $d = $d + '. ' + (Hide-Secrets $why) }
            return (New-StepResult FAIL $d)
        }
        if ($t -eq 's' -or $t -eq 'ы' -or $t -eq '') { return (New-StepResult SKIP 'MadQura: пропустил') }
    }
}

# ---------------------------------------------------------------- процессы
function ConvertTo-ArgString([string[]]$ArgList) {
    $parts = foreach ($a in $ArgList) {
        if ($null -eq $a) { '""'; continue }
        if ($a -eq '') { '""'; continue }
        if ($a -notmatch '[\s"]') { $a; continue }
        $q = $a -replace '(\\*)"', '$1$1\"'
        $q = $q -replace '(\\+)$', '$1$1'
        '"' + $q + '"'
    }
    return ($parts -join ' ')
}

function Stop-ProcessTree([System.Diagnostics.Process]$P) {
    try {
        if (Test-IsWindowsOS) { & taskkill.exe /F /T /PID $P.Id 2>&1 | Out-Null }
        else { $P.Kill() }
    } catch { }
}

function Invoke-Proc {
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [Alias('Args')][string[]]$ArgList = @(),
        [int]$TimeoutSec = 120,
        [string]$Name = 'proc',
        [hashtable]$Env = @{},
        [string]$WorkDir = ''
    )
    $ctx = $script:KitCtx
    $logDir = '.'
    if ($ctx) { $logDir = $ctx.LogDir }
    $safeName = ($Name -replace '[^A-Za-z0-9_.\-]', '_')
    $logPath = Join-Path $logDir ($safeName + '.log')
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $File
    $psi.Arguments = (ConvertTo-ArgString $ArgList)
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    if ($WorkDir) { $psi.WorkingDirectory = $WorkDir }
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $psi.EnvironmentVariables['PYTHONUTF8'] = '1'
    $psi.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
    foreach ($k in $Env.Keys) { $psi.EnvironmentVariables[[string]$k] = [string]$Env[$k] }
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $res = [pscustomobject]@{ ExitCode = -1; Seconds = 0.0; Stdout = ''; Stderr = ''; LogPath = $logPath; TimedOut = $false; Started = $false }
    $p = New-Object System.Diagnostics.Process
    $p.StartInfo = $psi
    try {
        [void]$p.Start()
        $res.Started = $true
    } catch {
        $res.Stderr = 'не удалось запустить: ' + $_.Exception.Message
        Write-Utf8Bom $logPath (Hide-Secrets ("CMD: $File " + $psi.Arguments + "`r`n" + $res.Stderr))
        return $res
    }
    $tOut = $p.StandardOutput.ReadToEndAsync()
    $tErr = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit($TimeoutSec * 1000)) {
        $res.TimedOut = $true
        Stop-ProcessTree $p
        [void]$p.WaitForExit(5000)
    } else {
        $p.WaitForExit()
    }
    try { $res.Stdout = $tOut.Result } catch { $res.Stdout = '' }
    try { $res.Stderr = $tErr.Result } catch { $res.Stderr = '' }
    $sw.Stop()
    $res.Seconds = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    if ($res.TimedOut) { $res.ExitCode = -1 } else { $res.ExitCode = $p.ExitCode }
    $hdr = "CMD: $File " + $psi.Arguments + "`r`nEXIT: " + $res.ExitCode + "  TIMEOUT: " + $res.TimedOut + "  SECONDS: " + $res.Seconds
    Write-Utf8Bom $logPath (Hide-Secrets ($hdr + "`r`n--- stdout ---`r`n" + $res.Stdout + "`r`n--- stderr ---`r`n" + $res.Stderr))
    $res.Stdout = Hide-Secrets $res.Stdout
    $res.Stderr = Hide-Secrets $res.Stderr
    return $res
}

function Get-LastJsonLine([string]$Text) {
    # Последняя строка stdout, которая разбирается как JSON-объект.
    if (-not $Text) { return $null }
    $lines = $Text -split "`r?`n"
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        $l = $lines[$i].Trim()
        if ($l.StartsWith('{') -and $l.EndsWith('}')) {
            try { return ($l | ConvertFrom-Json) } catch { }
        }
    }
    return $null
}

# ---------------------------------------------------------------- Python / модули
function Get-ModulePython([string]$Module, [string]$RepoRoot = '') {
    # venv модуля (modules\<m>\.venv), иначе python 3.11 из PATH. Возвращает полный путь или $null.
    if (-not $RepoRoot) { $RepoRoot = $script:KitCtx.RepoRoot }
    $cands = @(
        (Join-Path (Join-Path (Join-Path $RepoRoot 'modules') $Module) '.venv\Scripts\python.exe'),
        (Join-Path (Join-Path (Join-Path $RepoRoot 'modules') $Module) '.venv/bin/python')
    )
    foreach ($c in $cands) { if (Test-Path -LiteralPath $c) { return $c } }
    return $null
}

function Find-SystemPython {
    foreach ($n in @('python', 'python3')) {
        $c = Get-Command $n -ErrorAction SilentlyContinue
        if ($c) { return $c.Source }
    }
    return $null
}

function Get-ModuleName([string]$Module) {
    $map = @{ 'voice' = 'va_voice'; 'voice-wake' = 'va_voice.wake_server'; 'personality' = 'va_personality'; 'brain' = 'va_brain'; 'memory' = 'va_memory'; 'music' = 'va_music' }
    if ($map.ContainsKey($Module)) { return $map[$Module] }
    return ('va_' + $Module)
}

function Invoke-Mcp {
    param(
        [Parameter(Mandatory = $true)][string]$Module,
        [string]$Tool = '',
        [hashtable]$Arguments = @{},
        [int]$TimeoutSec = 120,
        [hashtable]$Env = @{},
        [switch]$ListTools,
        [string]$Name = ''
    )
    # Вызов MCP-тула модуля по stdio через py/mcp_call.py. Возвращает объект: ok, result|error, tools.
    $ctx = $script:KitCtx
    $moduleDir = $Module
    if ($Module -eq 'voice-wake') { $moduleDir = 'voice' }
    $py = Get-ModulePython $moduleDir
    if (-not $py) { return [pscustomobject]@{ ok = $false; error = "нет venv модуля '$moduleDir' (modules\$moduleDir\.venv): запустите scripts\setup.ps1"; missing_venv = $true } }
    $helper = Join-KitPath $ctx.KitRoot 'py\mcp_call.py'
    $workDir = Join-Path (Join-Path $ctx.RepoRoot 'modules') $moduleDir
    $argFile = Join-Path $ctx.LogDir ('mcp-args-' + [guid]::NewGuid().ToString('N') + '.json')
    $json = '{}'
    if ($Arguments.Count -gt 0) { $json = ($Arguments | ConvertTo-Json -Depth 8 -Compress) }
    [System.IO.File]::WriteAllText($argFile, $json, (New-Object System.Text.UTF8Encoding($false)))
    if (-not $Env.ContainsKey('VA_MODELS_DIR') -and $ctx.ModelsDir) { $Env['VA_MODELS_DIR'] = $ctx.ModelsDir }
    $nm = $Name
    if (-not $nm) { $nm = 'mcp-' + $Module + '-' + $Tool }
    $a = @($helper, '--module', (Get-ModuleName $Module), '--cwd', $workDir, '--timeout', [string]$TimeoutSec, '--log', (Join-Path $ctx.LogDir ($nm + '.server.log')))
    if ($ListTools) { $a += '--list-tools' } else { $a += @('--tool', $Tool, '--args-file', $argFile) }
    $r = Invoke-Proc -File $py -Args $a -TimeoutSec ($TimeoutSec + 30) -Name $nm -Env $Env -WorkDir $workDir
    Remove-Item -LiteralPath $argFile -ErrorAction SilentlyContinue
    $o = Get-LastJsonLine $r.Stdout
    if ($null -eq $o) { return [pscustomobject]@{ ok = $false; error = ("MCP-помощник не вернул JSON (exit " + $r.ExitCode + "), см. " + $r.LogPath); timed_out = $r.TimedOut } }
    return $o
}

function Invoke-McpSeq {
    param(
        [Parameter(Mandatory = $true)][string]$Module,
        [Parameter(Mandatory = $true)][object[]]$Calls,   # @( @{ tool='models.preload'; args=@{}; timeout=300 }, ... )
        [int]$TimeoutSec = 600,
        [hashtable]$Env = @{},
        [switch]$SampleVram,
        [string]$Name = ''
    )
    # Несколько вызовов подряд в одном процессе модуля (состояние между вызовами сохраняется). Возвращает {ok, calls[]}.
    $ctx = $script:KitCtx
    $py = Get-ModulePython $Module
    if (-not $py) { return [pscustomobject]@{ ok = $false; error = "нет venv модуля '$Module'"; missing_venv = $true } }
    $helper = Join-KitPath $ctx.KitRoot 'py\mcp_call.py'
    $workDir = Join-Path (Join-Path $ctx.RepoRoot 'modules') $Module
    $sf = Join-Path $ctx.LogDir ('mcp-script-' + [guid]::NewGuid().ToString('N') + '.json')
    $items = @()
    foreach ($c in $Calls) {
        $a = @{}
        if ($c.ContainsKey('args')) { $a = $c['args'] }
        $it = @{ tool = $c['tool']; args = $a }
        if ($c.ContainsKey('timeout')) { $it['timeout'] = $c['timeout'] }
        $items += , $it
    }
    [System.IO.File]::WriteAllText($sf, (ConvertTo-Json -InputObject $items -Depth 8 -Compress), (New-Object System.Text.UTF8Encoding($false)))
    if (-not $Env.ContainsKey('VA_MODELS_DIR') -and $ctx.ModelsDir) { $Env['VA_MODELS_DIR'] = $ctx.ModelsDir }
    $nm = $Name; if (-not $nm) { $nm = 'mcpseq-' + $Module }
    $a = @($helper, '--module', (Get-ModuleName $Module), '--cwd', $workDir, '--timeout', [string]$TimeoutSec, '--log', (Join-Path $ctx.LogDir ($nm + '.server.log')), '--script', $sf)
    if ($SampleVram) { $a += '--sample-vram' }
    $r = Invoke-Proc -File $py -Args $a -TimeoutSec ($TimeoutSec + 60) -Name $nm -Env $Env -WorkDir $workDir
    Remove-Item -LiteralPath $sf -ErrorAction SilentlyContinue
    $o = Get-LastJsonLine $r.Stdout
    if ($null -eq $o) { return [pscustomobject]@{ ok = $false; error = ('MCP-помощник не вернул JSON (exit ' + $r.ExitCode + '), см. ' + $r.LogPath) } }
    return $o
}

# ---------------------------------------------------------------- система
function Measure-ProcessRam {
    param([string]$Name = 'VoiceAssistant.Host', [int]$ProcessId = 0)
    $procs = @()
    if ($ProcessId -gt 0) { $procs = @(Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) }
    else { $procs = @(Get-Process -Name $Name -ErrorAction SilentlyContinue) }
    if ($procs.Count -eq 0) { return $null }
    $ws = 0.0; $pm = 0.0
    foreach ($p in $procs) { $ws += $p.WorkingSet64; $pm += $p.PrivateMemorySize64 }
    return [pscustomobject]@{ WorkingSetMiB = [math]::Round($ws / 1MB, 1); PrivateMiB = [math]::Round($pm / 1MB, 1); Count = $procs.Count }
}

function Get-Vram {
    $c = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if (-not $c) { return $null }
    try {
        $out = & $c.Source '--query-gpu=memory.used,memory.total,name,driver_version' '--format=csv,noheader,nounits' 2>$null
        $line = ($out | Select-Object -First 1)
        if (-not $line) { return $null }
        $f = $line -split '\s*,\s*'
        return [pscustomobject]@{ UsedMiB = [int]$f[0]; TotalMiB = [int]$f[1]; Name = $f[2]; Driver = $f[3] }
    } catch { return $null }
}

function Play-Wav([string]$Path) {
    $ctx = $script:KitCtx
    if ($ctx -and $ctx.DryRun) { return }
    if (-not (Test-IsWindowsOS)) { return }
    $sp = New-Object System.Media.SoundPlayer $Path
    try { $sp.Load(); $sp.PlaySync() } finally { $sp.Dispose() }
}

function Get-Fixture([string]$Rel) {
    $ctx = $script:KitCtx
    $p = Join-Path $ctx.Fixtures ($Rel -replace '/', [IO.Path]::DirectorySeparatorChar)
    return $p
}

function Get-HostExe {
    $ctx = $script:KitCtx
    $c = @(
        (Join-Path $ctx.RepoRoot 'host\publish\VoiceAssistant.Host.exe'),
        (Join-Path $ctx.RepoRoot 'host/publish/VoiceAssistant.Host')
    )
    foreach ($x in $c) { if (Test-Path -LiteralPath $x) { return $x } }
    return $null
}

function Start-Host {
    param([hashtable]$Env = @{})
    $ctx = $script:KitCtx
    $exe = Get-HostExe
    if (-not $exe) { return $null }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.UseShellExecute = $false
    $psi.WorkingDirectory = (Split-Path -Parent $exe)
    foreach ($k in $Env.Keys) { $psi.EnvironmentVariables[[string]$k] = [string]$Env[$k] }
    $p = [System.Diagnostics.Process]::Start($psi)
    $ctx.HostProcess = $p
    return $p
}

function Stop-Host {
    $ctx = $script:KitCtx
    $p = $ctx.HostProcess
    if ($p) {
        try {
            if (-not $p.HasExited) {
                [void]$p.CloseMainWindow()
                if (-not $p.WaitForExit(5000)) { Stop-ProcessTree $p }
            }
        } catch { }
        $ctx.HostProcess = $null
    }
}

function Get-DataDir {
    $v = [Environment]::GetEnvironmentVariable('VA_DATA_DIR')
    if ($v) { return $v }
    $la = [Environment]::GetEnvironmentVariable('LOCALAPPDATA')
    if ($la) { return (Join-Path $la 'VoiceAssistant') }
    return (Join-Path ([Environment]::GetFolderPath('UserProfile')) '.local/share/VoiceAssistant')
}

function Get-HostLogPath {
    return (Join-Path (Join-Path (Get-DataDir) 'logs') ('host-' + (Get-Date -Format 'yyyyMMdd') + '.log'))
}

function Find-Dotnet {
    $c = Get-Command dotnet -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $h = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.dotnet/dotnet'
    if (Test-Path -LiteralPath $h) { return $h }
    return $null
}

function Read-HostLogTailSafe {
    $p = Get-HostLogPath
    if (-not (Test-Path -LiteralPath $p)) { return ('host-лог не найден: ' + $p) }
    $t = @(Get-Content -LiteralPath $p -Tail 5 -Encoding UTF8) -join ' | '
    return ('host-лог: ' + (Hide-Secrets $t))
}
