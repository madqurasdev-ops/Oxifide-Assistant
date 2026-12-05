# E08-brain.ps1 — обёртка PowerShell 5.1 / pwsh 7 вокруг e08_brain.py
# UTF-8 с BOM обязателен для кириллицы в Windows PowerShell 5.1.
param(
    [string]$RepoRoot = "",
    [string]$Python = "",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here "e08_brain.py"
if (-not (Test-Path $script)) { throw "Не найден $script" }

function Find-Python311 {
    if ($script:Python -and (Test-Path $script:Python)) { return $script:Python }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $exe = & $pyLauncher.Source -3.11 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe) { return $exe.Trim() }
    }
    foreach ($name in @("python3.11", "python311", "python3", "python")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    throw "Не найден Python 3.11. Укажите -Python или поставьте Python 3.11 (py -3.11)."
}

$py = Find-Python311
$argList = @($script)
if ($RepoRoot -ne "") { $argList += @("--repo", $RepoRoot) }
if ($OutDir -ne "") { $argList += @("--out", $OutDir) }

# Скрипт сам возьмёт интерпретатор из modules/brain/.venv, если -Python не задан как путь к venv.
# Здесь $py — только чтобы запустить e08_brain.py (стандартная библиотека).
Write-Host "E08-brain: $py $script"
& $py @argList
exit $LASTEXITCODE
