# E05: XTTS GPU checks. Windows PowerShell 5.1.
param(
    [string]$Python = "",
    [string]$VoiceRef = "",
    [string]$ModelsDir = "",
    [string]$Repo = "",
    [switch]$DryRun,
    [switch]$Play,
    [switch]$SkipWhisper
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
if ([string]::IsNullOrWhiteSpace($VoiceRef)) { $VoiceRef = $env:VA_VOICE_REF }
if ([string]::IsNullOrWhiteSpace($ModelsDir)) { $ModelsDir = $env:VA_MODELS_DIR }

$script = Join-Path $here "e05_xtts_gpu.py"
$argList = @()
if ($Python -eq "py") { $argList += "-3.11" }
$argList += $script
if ($Python -ne "py") { $argList += @("--python", $Python) }
if (-not [string]::IsNullOrWhiteSpace($VoiceRef)) { $argList += @("--voice-ref", $VoiceRef) }
if (-not [string]::IsNullOrWhiteSpace($ModelsDir)) { $argList += @("--models-dir", $ModelsDir) }
if (-not [string]::IsNullOrWhiteSpace($Repo)) { $argList += @("--repo", $Repo) }
if ($DryRun) { $argList += "--dry-run" }
if ($Play) { $argList += @("--audio-backend", "sounddevice") }
if ($SkipWhisper) { $argList += "--skip-whisper" }

Write-Host "E05: $Python $($argList -join ' ')"
if ($Python -eq "py") {
    & py $argList
} else {
    & $Python $argList
}
exit $LASTEXITCODE
