<#
.SYNOPSIS
  Windows-аналог scripts/test_all.sh: pytest каждого модуля в его venv, проверка MCP-контрактов, dotnet test хоста.
.DESCRIPTION
  Нужны venv с dev-зависимостями: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Dev -SkipModels
  Модули — все modules\*\ с tests\ и .venv. Всегда через <модуль>\.venv\Scripts\python.exe -m pytest (на Linux/macOS — .venv/bin/python).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\test_all.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\test_all.ps1 -Only voice,brain -SkipHost
#>
[CmdletBinding()]
param(
    [string[]]$Only,
    [switch]$SkipContracts,
    [switch]$SkipHost
)

$ErrorActionPreference = 'Stop'
$Only = @($Only | ForEach-Object { $_ -split '[,;\s]+' } | Where-Object { $_ })
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$onWindows = $true
if ($PSVersionTable.PSEdition -eq 'Core') {
    $v = Get-Variable -Name IsWindows -ErrorAction SilentlyContinue
    if ($v) { $onWindows = [bool]$v.Value }
}

function Get-VenvPython([string]$ModulePath) {
    if ($onWindows) { return [IO.Path]::Combine($ModulePath, '.venv', 'Scripts', 'python.exe') }
    return [IO.Path]::Combine($ModulePath, '.venv', 'bin', 'python')
}

function Invoke-Step([string]$Name, [string]$Exe, [string[]]$Arguments, [string]$WorkDir) {
    Write-Host ''
    Write-Host "==> $Name" -ForegroundColor Cyan
    Push-Location -LiteralPath $WorkDir
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host $_.ToString() }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $old; Pop-Location }
    if ($null -eq $code) { $code = 0 }
    $script:results += [pscustomobject]@{ Step = $Name; Status = $(if ($code -eq 0) { 'OK' } else { "FAIL ($code)" }) }
}

$script:results = @()
$firstPython = $null

foreach ($d in (Get-ChildItem -LiteralPath ([IO.Path]::Combine($RepoRoot, 'modules')) -Directory | Sort-Object Name)) {
    if ($Only.Count -gt 0 -and ($Only -notcontains $d.Name)) { continue }
    if (-not (Test-Path -LiteralPath ([IO.Path]::Combine($d.FullName, 'tests')))) { continue }
    $py = Get-VenvPython $d.FullName
    if (-not (Test-Path -LiteralPath $py)) {
        Write-Host "==> pytest modules/$($d.Name): нет venv — запустите scripts\setup.ps1 -Dev" -ForegroundColor Yellow
        $script:results += [pscustomobject]@{ Step = "pytest $($d.Name)"; Status = 'FAIL (нет venv)' }
        continue
    }
    if (-not $firstPython) { $firstPython = $py }
    Invoke-Step "pytest modules/$($d.Name)" $py @('-m', 'pytest', '-q') $d.FullName
}

if (-not $SkipContracts) {
    $check = [IO.Path]::Combine($RepoRoot, 'scripts', 'check_contracts.py')
    if ((Test-Path -LiteralPath $check) -and $firstPython) {
        Invoke-Step 'MCP contract check' $firstPython @($check) $RepoRoot
    }
}

if (-not $SkipHost) {
    $sln = [IO.Path]::Combine($RepoRoot, 'host', 'VoiceAssistant.sln')
    $dotnet = Get-Command dotnet -ErrorAction SilentlyContinue | Select-Object -First 1
    $dotnetPath = if ($dotnet) { $dotnet.Source } elseif ($onWindows) { [IO.Path]::Combine($env:LOCALAPPDATA, 'Microsoft', 'dotnet', 'dotnet.exe') } else { [IO.Path]::Combine($HOME, '.dotnet', 'dotnet') }
    if (Test-Path -LiteralPath $dotnetPath) {
        # SDK 8.0: предпочитаем global.json репозитория (канон), иначе временный pin вне репо.
        $work = $RepoRoot
        if (-not (Test-Path -LiteralPath ([IO.Path]::Combine($RepoRoot, 'global.json')))) {
            $work = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'oxifide-sdk8')
            if (-not (Test-Path -LiteralPath $work)) { [void](New-Item -ItemType Directory -Path $work) }
            [IO.File]::WriteAllText([IO.Path]::Combine($work, 'global.json'),
                '{ "sdk": { "version": "8.0.100", "rollForward": "latestFeature", "allowPrerelease": false } }',
                (New-Object System.Text.UTF8Encoding($false)))
        }
        Invoke-Step 'dotnet test host' $dotnetPath @('test', $sln) $work
    } else {
        Write-Host '==> dotnet test host: .NET SDK 8.0 не найден — запустите scripts\setup.ps1' -ForegroundColor Yellow
        $script:results += [pscustomobject]@{ Step = 'dotnet test host'; Status = 'FAIL (нет dotnet)' }
    }
}

Write-Host ''
Write-Host '==================== Итог ====================' -ForegroundColor White
$failed = $false
foreach ($r in $script:results) {
    $ok = $r.Status -eq 'OK'
    if (-not $ok) { $failed = $true }
    Write-Host ('  {0,-12} {1}' -f $r.Status, $r.Step) -ForegroundColor $(if ($ok) { 'Green' } else { 'Red' })
}
if ($failed) { exit 1 }
exit 0
