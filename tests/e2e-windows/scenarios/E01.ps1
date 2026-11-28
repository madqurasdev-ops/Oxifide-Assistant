# E01: установка и первый запуск. Автор плана: integrator (parts\integrator\STATUS.md, код E01-install/ был ПУСТ), шаги написаны тестировщиком.
# Установщик: scripts\setup.ps1 (идемпотентный, без -Force ничего не ломает). Один шаг — долгий (скачивание моделей, torch).

function Get-PowerShellExe {
    if (Test-IsWindowsOS) { return 'powershell.exe' }
    $c = Get-Command pwsh -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    return $null
}

function Get-SetupScript($Ctx) { return (Join-KitPath $Ctx.RepoRoot 'scripts\setup.ps1') }

function Get-SetupArgs($Ctx) {
    $setup = Get-SetupScript $Ctx
    $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $setup)
    $txt = Get-KitText $setup
    # XTTS-рантайм нужен E05; параметр есть не во всех версиях скрипта
    if ($txt -match 'WithXttsRuntime') { $a += '-WithXttsRuntime' }
    return $a
}

@{
  Id = 'E01'
  Title = 'Установка (scripts\setup.ps1) и первый запуск хоста'
  Author = 'integrator'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{
      Id = 'E01-01'; Title = 'Предусловия: Python 3.11, .NET SDK 8 (желательно), NVIDIA драйвер ≥ 570 и RTX 5060'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 60
      Expected = 'python 3.11 найден; драйвер ≥ 570; GPU содержит «5060»'
      Action = {
        param($Ctx)
        $info = @()
        $pyOk = $false
        $cands = @()
        if ($Ctx.IsWindows) { $cands += , @('py', @('-3.11', '--version')) }
        $cands += , @('python', @('--version'))
        $cands += , @('python3.11', @('--version'))
        foreach ($c in $cands) {
            $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
            if ($cmd) {
                $r = Invoke-Proc -File $cmd.Source -Args $c[1] -TimeoutSec 20 -Name ('e01-01-' + $c[0])
                $v = (($r.Stdout + $r.Stderr).Trim())
                if ($v -match 'Python 3\.11\.') { $pyOk = $true; $info += $v; break }
            }
        }
        if (-not $pyOk) { $info += 'Python 3.11 не найден (setup.ps1 поставит сам)' }
        $dn = Find-Dotnet
        $dnv = ''
        if ($dn) { $r = Invoke-Proc -File $dn -Args @('--list-sdks') -TimeoutSec 20 -Name 'e01-01-dotnet'; $dnv = (($r.Stdout -split "`r?`n" | Where-Object { $_ -match '^8\.' } | Select-Object -First 1)) }
        if ($dnv) { $info += ('.NET SDK ' + $dnv) } else { $info += '.NET SDK 8 не найден (setup.ps1 поставит сам)' }
        $m = @{ python311 = $pyOk }
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP ('не Windows, GPU не проверяется. ' + ($info -join '; ')) $m) }
        $g = Get-Vram
        if (-not $g) { return (New-StepResult FAIL ('nvidia-smi не найден — драйвер NVIDIA не установлен. ' + ($info -join '; ')) $m) }
        $drv = [double]($g.Driver -replace ',', '.')
        $m['gpu'] = $g.Name; $m['driver'] = $g.Driver; $m['vram_total_mib'] = $g.TotalMiB
        if ($drv -lt 570) { return (New-StepResult FAIL ('драйвер ' + $g.Driver + ' < 570 (Blackwell + CUDA 12.8). ' + $g.Name) $m) }
        if ($g.Name -notmatch '5060') { return (New-StepResult FAIL ('GPU «' + $g.Name + '», ожидалась RTX 5060 Ti') $m) }
        return (New-StepResult PASS ($g.Name + ', драйвер ' + $g.Driver + ', ' + $g.TotalMiB + ' МиБ. ' + ($info -join '; ')) $m)
      }
    },
    @{
      Id = 'E01-02'; Gate = $true; Title = 'Установка: scripts\setup.ps1 (первый/доустанавливающий запуск; DryRun — только `-DryRun` самого скрипта)'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 5400
      Expected = 'exit 0; в конце резюме без ошибок; лог в %LOCALAPPDATA%\VoiceAssistant\logs\setup-*.log'
      Action = {
        param($Ctx)
        $setup = Get-SetupScript $Ctx
        if (-not (Test-Path -LiteralPath $setup)) { return (New-StepResult SKIP 'в этой ветке нет scripts\setup.ps1 (int/installer-windows не влит)') }
        $ps = Get-PowerShellExe
        if (-not $ps) { return (New-StepResult SKIP 'нет PowerShell для запуска setup.ps1') }
        if ($Ctx.Opt.SkipCleanInstall -and -not $Ctx.DryRun) {
            $ok = Get-ModulePython voice
            if ($ok) { return (New-StepResult SKIP '-SkipCleanInstall: установка есть (venv voice найден)') }
            return (New-StepResult FAIL '-SkipCleanInstall, но venv voice не найден: установка не сделана')
        }
        $a = Get-SetupArgs $Ctx
        if ($Ctx.DryRun) { $a += '-DryRun' }
        $r = Invoke-Proc -File $ps -Args $a -TimeoutSec 5400 -Name 'e01-02-setup' -WorkDir $Ctx.RepoRoot
        $Ctx.Shared['E01setupSeconds'] = $r.Seconds
        $tail = (($r.Stdout -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Last 3) -join ' | ')
        $m = @{ seconds = $r.Seconds; exit = $r.ExitCode }
        if ($r.TimedOut) { return (New-StepResult FAIL 'setup.ps1 не уложился в 90 минут' $m) }
        if ($r.ExitCode -ne 0) { return (New-StepResult FAIL ('exit ' + $r.ExitCode + '; последние строки: ' + $tail) $m) }
        return (New-StepResult PASS ('setup.ps1 exit 0 за ' + $r.Seconds + ' с. ' + $tail) $m)
      }
    },
    @{
      Id = 'E01-03'; Title = 'Повторный запуск setup.ps1 (без -Force): идемпотентно, быстро, venv и модели не перекачиваются'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 1800
      Expected = 'exit 0 и заметно быстрее первого запуска (≤ 300 с и не дольше первого)'
      Action = {
        param($Ctx)
        $setup = Get-SetupScript $Ctx
        if (-not (Test-Path -LiteralPath $setup)) { return (New-StepResult SKIP 'нет scripts\setup.ps1') }
        $ps = Get-PowerShellExe
        $before = Get-ModulePython voice
        if (-not $before) { return (New-StepResult BLOCKED 'после E01-02 нет venv voice') }
        $mt = (Get-Item -LiteralPath $before).LastWriteTime
        $r = Invoke-Proc -File $ps -Args (Get-SetupArgs $Ctx) -TimeoutSec 1800 -Name 'e01-03-setup-again' -WorkDir $Ctx.RepoRoot
        $first = $Ctx.Shared['E01setupSeconds']
        $m = @{ seconds = $r.Seconds; first_seconds = $first; exit = $r.ExitCode }
        if ($r.ExitCode -ne 0) { return (New-StepResult FAIL ('повторный запуск: exit ' + $r.ExitCode) $m) }
        $mt2 = (Get-Item -LiteralPath $before).LastWriteTime
        if ($mt2 -ne $mt) { return (New-StepResult FAIL 'venv пересоздан при повторном запуске без -Force (python.exe изменён)' $m) }
        if ($r.Seconds -gt 300) { return (New-StepResult FAIL ('повторный запуск ' + $r.Seconds + ' с > 300: что-то перекачивается/переустанавливается') $m) }
        if ($first -and $r.Seconds -gt $first -and $first -gt 60) { return (New-StepResult FAIL ('повторный запуск (' + $r.Seconds + ' с) не быстрее первого (' + $first + ' с)') $m) }
        return (New-StepResult PASS ('идемпотентно: ' + $r.Seconds + ' с') $m)
      }
    },
    @{
      Id = 'E01-04'; Title = 'PyTorch в venv voice: 2.8.0+cu128, CUDA доступна, RTX 5060 Ti (sm_120), тензор на GPU считается'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 180
      Expected = 'torch 2.8.0+cu128; cuda_available; capability (12, 0); matmul на cuda ok'
      Action = {
        param($Ctx)
        $py = $Ctx.Python['voice']
        if (-not $py) { return (New-StepResult BLOCKED 'нет venv voice') }
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'py\torch_check.py')) -TimeoutSec 180 -Name 'e01-04-torch'
        $o = Get-LastJsonLine $r.Stdout
        if ($null -eq $o) { return (New-StepResult FAIL ('torch_check.py не вернул результат, см. ' + $r.LogPath)) }
        if (-not $o.installed) { return (New-StepResult FAIL $o.error) }
        $m = @{ torch = $o.torch; cuda_build = $o.cuda_build; cuda_available = $o.cuda_available; device = $o.device; capability = ($o.capability -join '.') }
        if (-not $o.ok) { return (New-StepResult FAIL $o.error $m) }
        if (-not $o.cuda_available) { return (New-StepResult FAIL ('torch ' + $o.torch + ': CUDA недоступна (CPU-сборка или драйвер < 570)') $m) }
        if ($o.torch -notmatch '\+cu12[89]|\+cu13') { return (New-StepResult FAIL ('torch ' + $o.torch + ' не cu128+: Blackwell (5060 Ti) не поддержан') $m) }
        if ($o.device -notmatch '5060') { return (New-StepResult FAIL ('устройство «' + $o.device + '», ожидалась 5060') $m) }
        if ($o.capability[0] -ne 12) { return (New-StepResult FAIL ('capability ' + ($o.capability -join '.') + ', ожидалась 12.0') $m) }
        if (-not ([string]$o.torch).StartsWith('2.8.0')) { return (New-StepResult FAIL ('torch ' + $o.torch + ': пин 2.8.0 из docs\TTS.md (coqui-tts без torchcodec) не соблюдён; GPU при этом работает') $m) }
        return (New-StepResult PASS ('torch ' + $o.torch + ', ' + $o.device + ', sm_' + ($o.capability -join '')) $m)
      }
    },
    @{
      Id = 'E01-05'; Gate = $true; Title = 'Иконка трея на месте: host\...\Assets\tray.png (без неё хост падает с FileNotFoundException)'
      Type = 'auto'; DryRun = 'run'
      Expected = 'файл tray.png есть в исходниках хоста'
      Action = {
        param($Ctx)
        $c = @('host\src\VoiceAssistant.Host\Assets\tray.png', 'host\Assets\tray.png', 'host\publish\Assets\tray.png')
        foreach ($x in $c) {
            $p = Join-KitPath $Ctx.RepoRoot $x
            if (Test-Path -LiteralPath $p) { return (New-StepResult PASS ($x + ', ' + (Get-Item -LiteralPath $p).Length + ' байт') @{ path = $x }) }
        }
        return (New-StepResult FAIL ('tray.png не найден: ' + ($c -join ', ')))
      }
    },
    @{
      Id = 'E01-06'; Gate = $true; Title = 'Хост (host\publish\VoiceAssistant.Host.exe) запускается и живёт N секунд; RAM в простое < 200 МиБ'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 180
      Expected = 'процесс жив; WorkingSet < 200 МиБ без модулей (требование спеки; Private — справочно)'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'Windows only') }
        $h = Start-Host
        if (-not $h) { return (New-StepResult FAIL 'нет host\publish\VoiceAssistant.Host.exe (setup.ps1 собирает хост; -SkipHostBuild?)') }
        $n = $Ctx.Opt.HostAliveSeconds
        Start-Sleep -Seconds $n
        if ($h.HasExited) {
            $log = Read-HostLogTailSafe
            return (New-StepResult FAIL ('хост завершился сам (код ' + $h.ExitCode + ') в первые ' + $n + ' с. ' + $log))
        }
        $ram = Measure-ProcessRam -ProcessId $h.Id
        $m = @{ alive_s = $n; ws_mib = $ram.WorkingSetMiB; private_mib = $ram.PrivateMiB }
        if ($ram.WorkingSetMiB -ge 200) { return (New-StepResult FAIL ('WorkingSet ' + $ram.WorkingSetMiB + ' МиБ ≥ 200 (Private ' + $ram.PrivateMiB + ')') $m) }
        return (New-StepResult PASS ('жив ' + $n + ' с, WorkingSet ' + $ram.WorkingSetMiB + ' МиБ (Private ' + $ram.PrivateMiB + ')') $m)
      }
    },
    @{
      Id = 'E01-07'; Title = 'Хост запущен: иконка в трее видна, меню (показать/скрыть, слушать, выход) работает'
      Type = 'manual'; DryRun = 'skip'
      Expected = 'да'
      Action = { param($Ctx) Ask-YesNo 'Иконка Oxifide в трее видна, меню работает?' -Hint 'трей может прятать иконки: стрелка ^ у часов' }
    },
    @{
      Id = 'E01-08'; Title = 'Инсталлятор: Inno Setup собирает installer\oxifide.iss (по флагу -BuildInstaller)'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 900
      Expected = 'ISCC.exe exit 0 и Setup.exe в installer\Output'
      Action = {
        param($Ctx)
        if (-not $Ctx.Opt.BuildInstaller) { return (New-StepResult SKIP 'без -BuildInstaller') }
        $iss = Join-KitPath $Ctx.RepoRoot 'installer\oxifide.iss'
        if (-not (Test-Path -LiteralPath $iss)) { return (New-StepResult SKIP 'нет installer\oxifide.iss') }
        $iscc = $null
        foreach ($d in @(${env:ProgramFiles(x86)}, $env:ProgramFiles, $env:LOCALAPPDATA)) {
            if ($d) { $x = Get-ChildItem -LiteralPath $d -Filter 'ISCC.exe' -Recurse -Depth 3 -ErrorAction SilentlyContinue | Select-Object -First 1; if ($x) { $iscc = $x.FullName; break } }
        }
        if (-not $iscc) { return (New-StepResult FAIL 'ISCC.exe не найден (Inno Setup 6 не установлен)') }
        $r = Invoke-Proc -File $iscc -Args @($iss) -TimeoutSec 900 -Name 'e01-08-iscc' -WorkDir $Ctx.RepoRoot
        if ($r.ExitCode -ne 0) { return (New-StepResult FAIL ('ISCC exit ' + $r.ExitCode)) }
        $exe = Get-ChildItem -LiteralPath (Join-Path $Ctx.RepoRoot 'installer') -Filter '*Setup*.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $exe) { return (New-StepResult FAIL 'ISCC отработал, но Setup.exe не найден') }
        return (New-StepResult PASS ($exe.Name + ', ' + [math]::Round($exe.Length / 1MB, 1) + ' МиБ'))
      }
    }
  )
}
