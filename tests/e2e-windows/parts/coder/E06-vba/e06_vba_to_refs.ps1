# E06: .vba -> XTTS references. Windows PowerShell 5.1.
param(
    [string]$InputDir = "",
    [string]$RefOut = "",
    [string]$WavOut = "",
    [string]$Python = "",
    [string]$Ffmpeg = "auto",
    [switch]$AcceptTruncated,
    [switch]$AllowInRepo
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if ([string]::IsNullOrWhiteSpace($Python)) {
    if (-not [string]::IsNullOrWhiteSpace($env:VA_VOICE_PYTHON)) {
        $Python = $env:VA_VOICE_PYTHON
    } else {
        $Python = "py"
    }
}

$script = Join-Path $here "e06_vba_to_refs.py"
$argList = @()
if ($Python -eq "py") { $argList += "-3.11" }
$argList += $script

if ([string]::IsNullOrWhiteSpace($InputDir)) { $InputDir = Join-Path $here "samples" }
$argList += @("--input", $InputDir)
if (-not [string]::IsNullOrWhiteSpace($RefOut)) { $argList += @("--ref-out", $RefOut) }
if (-not [string]::IsNullOrWhiteSpace($WavOut)) { $argList += @("--wav-out", $WavOut) }
if (-not [string]::IsNullOrWhiteSpace($Ffmpeg)) { $argList += @("--ffmpeg", $Ffmpeg) }
if ($AcceptTruncated) { $argList += "--accept-truncated" }
if ($AllowInRepo) { $argList += "--allow-in-repo" }

Write-Host "E06: $Python $($argList -join ' ')"
if ($Python -eq "py") {
    & py $argList
} else {
    & $Python $argList
}
exit $LASTEXITCODE
