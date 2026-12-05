# Windows wrapper: .\fetch_voice_models.ps1 -Xtts -AgreeCpml   (Piper ru_RU-denis is always fetched)
param([switch]$Xtts, [switch]$AgreeCpml, [string]$Voice = "denis", [string]$ModelsDir = "", [string]$Python = "py -3.11")
$args2 = @("--piper", "--voice", $Voice)
if ($Xtts) { $args2 += "--xtts" }
if ($AgreeCpml) { $args2 += "--agree-cpml" }
if ($ModelsDir) { $args2 += @("--models-dir", $ModelsDir) }
$script = Join-Path $PSScriptRoot "fetch_voice_models.py"
$exe, $rest = $Python -split " ", 2
& $exe @($rest -split " " | Where-Object { $_ }) $script @args2
exit $LASTEXITCODE
