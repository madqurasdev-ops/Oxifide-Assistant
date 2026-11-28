# E07: взаимодействие модулей: health всех MCP-серверов, ленивый старт/выгрузка по простою, падение модуля, музыка (SMTC/Dotify).
# Автор плана: integrator (parts\integrator\STATUS.md; кода от Стыковщика на момент сборки не было — шаги написаны тестировщиком по его плану).

function Get-HostChildPython([int]$HostPid) {
    # Python-процессы модулей — потомки хоста. Windows: Win32_Process. Возвращает объекты {Pid, Cmd}.
    $out = @()
    if (-not (Test-IsWindowsOS)) { return $out }
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $queue = New-Object System.Collections.ArrayList
    [void]$queue.Add($HostPid)
    $seen = @{}
    while ($queue.Count -gt 0) {
        $cur = $queue[0]; $queue.RemoveAt(0)
        foreach ($p in $all) {
            if ($p.ParentProcessId -eq $cur -and -not $seen.ContainsKey([int]$p.ProcessId)) {
                $seen[[int]$p.ProcessId] = $true
                [void]$queue.Add([int]$p.ProcessId)
                if ($p.Name -match '^python') { $out += [pscustomobject]@{ Pid = [int]$p.ProcessId; Cmd = [string]$p.CommandLine } }
            }
        }
    }
    return $out
}

function Get-ModuleOfCmd([string]$Cmd) {
    if ($Cmd -match 'va_(voice|personality|brain|memory|music)') { return $Matches[1] }
    return 'python'
}

function Read-HostLogTail([int]$Lines = 200) {
    $p = Get-HostLogPath
    if (-not (Test-Path -LiteralPath $p)) { return @() }
    return @(Get-Content -LiteralPath $p -Tail $Lines -Encoding UTF8)
}

@{
  Id = 'E07'
  Title = 'Модули: health, ленивый старт и выгрузка по простою, падение модуля, музыка'
  Author = 'integrator'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{
      Id = 'E07-01'; Title = 'Health каждого модуля из host\modules.json (initialize → tools/list → health)'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 600
      Expected = 'voice, personality, brain, memory: health ok, RSS пустого процесса разумный (< 150 МиБ каждый)'
      Action = {
        param($Ctx)
        $py = $Ctx.Python['voice']; if (-not $py) { $py = $Ctx.Python['system'] }
        if (-not $py) { return (New-StepResult SKIP 'нет python для запуска помощника') }
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'py\mcp_health.py'), '--repo', $Ctx.RepoRoot, '--timeout', '90', '--log-dir', $Ctx.LogDir) -TimeoutSec 600 -Name 'e07-01-health'
        $o = Get-LastJsonLine $r.Stdout
        if ($null -eq $o -or -not $o.ok) { return (New-StepResult FAIL ('mcp_health.py не вернул результат, exit ' + $r.ExitCode + ' см. ' + $r.LogPath)) }
        $rows = @($o.modules)
        $bad = @($rows | Where-Object { $_.status -eq 'fail' })
        $missing = @($rows | Where-Object { $_.status -eq 'missing' })
        $text = ($rows | ForEach-Object { $_.module + '=' + $_.status + $(if ($_.rss_mib) { '(' + $_.rss_mib + ' МиБ)' } else { '' }) }) -join ', '
        $m = @{ modules = $rows.Count; fail = $bad.Count; missing = $missing.Count }
        if ($missing.Count -eq $rows.Count) { return (New-StepResult SKIP ('нет venv ни у одного модуля: ' + $text) $m) }
        if ($bad.Count -gt 0) { return (New-StepResult FAIL ($text + '. Ошибки: ' + (($bad | ForEach-Object { $_.module + ': ' + $_.detail }) -join ' | ')) $m) }
        if ($missing.Count -gt 0 -and $Ctx.DryRun) { return (New-StepResult SKIP ($text + '. Нет venv: ' + (($missing | ForEach-Object { $_.module }) -join ', ') + ' — проверены только поставленные')  $m) }
        if ($missing.Count -gt 0) { return (New-StepResult FAIL ($text + '. Нет venv: ' + (($missing | ForEach-Object { $_.module }) -join ', '))  $m) }
        $heavy = @($rows | Where-Object { $_.rss_mib -and $_.rss_mib -gt 150 })
        if ($heavy.Count -gt 0) { return (New-StepResult FAIL ($text + '. Тяжелее 150 МиБ в простое: ' + (($heavy | ForEach-Object { $_.module }) -join ', ')) $m) }
        return (New-StepResult PASS $text $m)
      }
    },
    @{
      Id = 'E07-02'; Title = 'Контракты: scripts\check_contracts.py (модули ↔ shared\contracts)'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
      Expected = 'exit 0'
      Action = {
        param($Ctx)
        $py = $Ctx.Python['voice']; if (-not $py) { $py = $Ctx.Python['system'] }
        $script = Join-KitPath $Ctx.RepoRoot 'scripts\check_contracts.py'
        if (-not $py -or -not (Test-Path -LiteralPath $script)) { return (New-StepResult SKIP 'нет python или scripts\check_contracts.py') }
        $r = Invoke-Proc -File $py -Args @($script) -TimeoutSec 300 -Name 'e07-02-contracts' -WorkDir $Ctx.RepoRoot
        if ($r.ExitCode -ne 0 -and (($r.Stdout + $r.Stderr) -match 'venv|setup_dev')) { return (New-StepResult SKIP ('нет venv у модулей (check_contracts запускает их): ' + ((($r.Stdout + $r.Stderr) -split "`r?`n" | Where-Object { $_ } | Select-Object -Last 1)))) }
        if ($r.ExitCode -eq 0) { return (New-StepResult PASS ((($r.Stdout -split "`r?`n" | Where-Object { $_ } | Select-Object -Last 1))) @{ seconds = $r.Seconds }) }
        return (New-StepResult FAIL ('exit ' + $r.ExitCode + ': ' + (($r.Stdout + $r.Stderr) -split "`r?`n" | Where-Object { $_ } | Select-Object -Last 3) -join ' | ') @{ seconds = $r.Seconds })
      }
    },
    @{
      Id = 'E07-03'; Title = 'Хост стартует БЕЗ модулей (ленивый запуск): ни одного python-потомка сразу после старта'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 120
      Expected = '0 python-процессов модулей у хоста в простое; WorkingSet хоста < 200 МиБ'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'Windows only') }
        $h = Start-Host
        if (-not $h) { return (New-StepResult SKIP 'нет host\publish\VoiceAssistant.Host.exe (scripts\setup.ps1 собирает хост)') }
        Start-Sleep -Seconds 15
        if ($h.HasExited) { return (New-StepResult FAIL ('хост завершился сам, код ' + $h.ExitCode + '; см. ' + (Get-HostLogPath))) }
        $kids = @(Get-HostChildPython $h.Id)
        $ram = Measure-ProcessRam -ProcessId $h.Id
        $Ctx.Shared['E07hostPid'] = $h.Id
        $m = @{ python_children = $kids.Count; host_ws_mib = $ram.WorkingSetMiB; host_private_mib = $ram.PrivateMiB }
        if ($kids.Count -gt 0) { return (New-StepResult FAIL ('в простое уже запущены модули: ' + (($kids | ForEach-Object { Get-ModuleOfCmd $_.Cmd }) -join ', ')) $m) }
        if ($ram.WorkingSetMiB -ge 200) { return (New-StepResult FAIL ('хост ' + $ram.WorkingSetMiB + ' МиБ ≥ 200') $m) }
        return (New-StepResult PASS ('модулей нет, хост ' + $ram.WorkingSetMiB + ' МиБ') $m)
      }
    },
    @{
      Id = 'E07-04'; Title = 'Запуск по требованию: задайте в окне хоста вопрос текстом («Который час?») — модули поднимаются'
      Type = 'semi'; DryRun = 'skip'; TimeoutSec = 300
      Expected = 'после запроса появляются python-процессы brain/personality (и memory); ответ в ленте'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'Windows only') }
        $hp = $Ctx.Shared['E07hostPid']
        if (-not $hp) { return (New-StepResult SKIP 'хост не запущен (E07-03)') }
        $a = Ask-YesNo 'В окне хоста введите «Который час?» и отправьте. Ответ появился в ленте?' -Hint 'если окна нет — трей → «Показать»'
        if ($a.Status -ne 'PASS') { return $a }
        $kids = @(Get-HostChildPython $hp)
        $mods = @($kids | ForEach-Object { Get-ModuleOfCmd $_.Cmd } | Select-Object -Unique)
        $ram = Measure-ProcessRam -ProcessId $hp
        $Ctx.Shared['E07loaded'] = $mods
        $m = @{ modules = ($mods -join ','); host_ws_mib = $ram.WorkingSetMiB }
        if ($mods.Count -eq 0) { return (New-StepResult FAIL 'ответ был, но ни одного модуля-потомка не видно (модули не как дочерние процессы?)' $m) }
        return (New-StepResult PASS ('подняты: ' + ($mods -join ', ')) $m)
      }
    },
    @{
      Id = 'E07-05'; Title = 'Выгрузка по простою: модули исчезают сами (voice 120 с, personality/brain 300 с, memory 315 с по modules.json)'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 900
      Expected = 'через idleTimeout + запас все python-потомки хоста исчезли, RAM хоста не растёт (-SkipIdleWait пропускает)'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'Windows only') }
        if ($Ctx.Opt.SkipIdleWait) { return (New-StepResult SKIP '-SkipIdleWait') }
        $hp = $Ctx.Shared['E07hostPid']
        if (-not $hp -or -not (Get-Process -Id $hp -ErrorAction SilentlyContinue)) { return (New-StepResult SKIP 'хост не запущен') }
        $loaded = $Ctx.Shared['E07loaded']
        if (-not $loaded -or @($loaded).Count -eq 0) { return (New-StepResult SKIP 'модули не поднимались (E07-04)') }
        $reg = Get-KitText (Join-Path (Join-Path $Ctx.RepoRoot 'host') 'modules.json')
        $reg = (($reg -split "`r?`n" | Where-Object { $_.TrimStart() -notlike '//*' }) -join "`n")
        $max = 0
        foreach ($mm in ((ConvertFrom-Json $reg).modules)) { if ($mm.idleTimeoutSeconds -gt $max) { $max = [int]$mm.idleTimeoutSeconds } }
        $deadline = (Get-Date).AddSeconds($max + 90)
        Write-Host ('    ждём выгрузки модулей до ' + $deadline.ToString('HH:mm:ss') + ' (не трогайте ассистента)...') -ForegroundColor DarkCyan
        $kids = @(Get-HostChildPython $hp)
        while ($kids.Count -gt 0 -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 10; $kids = @(Get-HostChildPython $hp) }
        $ram = Measure-ProcessRam -ProcessId $hp
        $m = @{ waited_max_s = ($max + 90); left = $kids.Count; host_ws_mib = $ram.WorkingSetMiB }
        if ($kids.Count -eq 0) { return (New-StepResult PASS ('все модули выгружены, хост ' + $ram.WorkingSetMiB + ' МиБ') $m) }
        return (New-StepResult FAIL ('после ' + ($max + 90) + ' с остались: ' + (($kids | ForEach-Object { Get-ModuleOfCmd $_.Cmd }) -join ', ')) $m)
      }
    },
    @{
      Id = 'E07-06'; Title = 'Падение модуля: убить python brain/personality (Stop-Process) и снова спросить — хост восстанавливается'
      Type = 'semi'; DryRun = 'skip'; TimeoutSec = 300
      Expected = 'в host-*.log запись о падении/перезапуске; следующий запрос получает ответ; интерфейс не завис'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'Windows only') }
        $hp = $Ctx.Shared['E07hostPid']
        if (-not $hp -or -not (Get-Process -Id $hp -ErrorAction SilentlyContinue)) { return (New-StepResult SKIP 'хост не запущен') }
        $a = Ask-YesNo 'Сейчас задайте любой вопрос текстом, чтобы модули поднялись. Отправили и дождались ответа?'
        if ($a.Status -ne 'PASS') { return $a }
        $kids = @(Get-HostChildPython $hp | Where-Object { (Get-ModuleOfCmd $_.Cmd) -in @('brain', 'personality') })
        if ($kids.Count -eq 0) { return (New-StepResult FAIL 'после вопроса нет python-процессов brain/personality') }
        $victim = $kids | Select-Object -First 1
        $mod = Get-ModuleOfCmd $victim.Cmd
        Stop-Process -Id $victim.Pid -Force
        Write-Host ('    убит модуль ' + $mod + ' (pid ' + $victim.Pid + ')') -ForegroundColor DarkCyan
        Start-Sleep -Seconds 3
        $b = Ask-YesNo 'Теперь задайте ещё один вопрос. Ассистент ответил (пусть с задержкой), окно не зависло?'
        $log = Read-HostLogTail 300
        $hits = @($log | Where-Object { $_ -match '(?i)crash|restart|упал|перезапу|exited|died' })
        $m = @{ killed = $mod; log_hits = $hits.Count }
        if ($b.Status -ne 'PASS') { return (New-StepResult $b.Status ('после убийства ' + $mod + ': ' + $b.Detail) $m) }
        if ($hits.Count -eq 0) { return (New-StepResult FAIL ('ответ был, но в host-лог не попало записи о падении/перезапуске модуля (' + (Get-HostLogPath) + ')') $m) }
        return (New-StepResult PASS ('модуль ' + $mod + ' убит, хост восстановился; в логе: ' + $hits[0]) $m)
      }
    },
    @{
      Id = 'E07-07'; Title = 'Музыка: health модуля music и поиск сессии Dotify в SMTC (app id)'
      Type = 'semi'; DryRun = 'run'; TimeoutSec = 180
      Expected = 'health ok; в candidates виден backend (dotyfi/smtc/keys); при запущенном Dotify — dotyfi available и его app id'
      Action = {
        param($Ctx)
        if ($Ctx.Opt.SkipMusic) { return (New-StepResult SKIP '-SkipMusic') }
        $envm = @{}
        if (-not $Ctx.IsWindows) { $envm['VA_MUSIC_BACKEND'] = 'stub' }
        if ($Ctx.IsWindows -and -not $Ctx.NonInteractive -and -not $Ctx.DryRun) {
            $null = Ask-YesNo 'Запустите Dotify и включите любой трек. Включили (s — музыку не проверять)?' -Hint 'Dotify = DotyFi, dotify.fun'
        }
        $h = Invoke-Mcp -Module music -Tool health -Env $envm -TimeoutSec 90 -Name 'e07-07-music-health'
        if (-not $h.ok) { if ($h.PSObject.Properties['missing_venv']) { return (New-StepResult SKIP $h.error) }; return (New-StepResult FAIL ('music health: ' + $h.error)) }
        $cand = @($h.result.candidates | ForEach-Object { $_.name + '=' + $(if ($_.available) { 'есть' } else { 'нет' }) + ' (' + $_.detail + ')' })
        $m = @{ backend = [string]$h.result.backend; requested = [string]$h.result.requested }
        if (-not $h.result.ok) { return (New-StepResult FAIL ('health.ok=false: ' + [string]$h.result.detail) $m) }
        if ($Ctx.IsWindows) {
            $np = Invoke-Mcp -Module music -Tool now_playing -Env $envm -TimeoutSec 60 -Name 'e07-07-now-playing'
            if ($np.ok -and $np.result.app) { $m['app_id'] = [string]$np.result.app; $m['status'] = [string]$np.result.status }
        }
        return (New-StepResult PASS ('backend ' + $h.result.backend + '; ' + ($cand -join '; ')) $m)
      }
    },
    @{
      Id = 'E07-08'; Title = 'Музыка через MCP (одна сессия): play → pause → now_playing=paused → play → playing'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 180
      Expected = 'статусы меняются paused → playing (на Linux/DryRun — stub-backend; на Windows — Dotify из E07-07)'
      Action = {
        param($Ctx)
        if ($Ctx.Opt.SkipMusic) { return (New-StepResult SKIP '-SkipMusic') }
        $envm = @{}
        if (-not $Ctx.IsWindows) { $envm['VA_MUSIC_BACKEND'] = 'stub' }
        $startArgs = @{}
        if (-not $Ctx.IsWindows) { $startArgs = @{ query = 'кино' } }   # у stub нет «текущего» трека; у dotyfi/smtc поиск не поддержан
        $calls = @(
          @{ tool = 'play'; args = $startArgs },
          @{ tool = 'now_playing' },
          @{ tool = 'pause' },
          @{ tool = 'now_playing' },
          @{ tool = 'play' },
          @{ tool = 'now_playing' }
        )
        $s = Invoke-McpSeq -Module music -Calls $calls -Env $envm -TimeoutSec 90 -Name 'e07-08-music'
        if (-not $s.ok) { if ($s.PSObject.Properties['missing_venv']) { return (New-StepResult SKIP $s.error) }; return (New-StepResult FAIL ([string]$s.error)) }
        $c = @($s.calls)
        $first = $c[0].result
        if ($first.ok -eq $false) {
            $msg = ''; if ($first.error) { $msg = [string]$first.error.code + ': ' + [string]$first.error.message }
            if ($msg -like 'unavailable*') { return (New-StepResult SKIP ('плеер не запущен: ' + $msg)) }
            return (New-StepResult FAIL ('play отказал: ' + $msg))
        }
        $s1 = [string]$c[3].result.status; $s2 = [string]$c[5].result.status
        $m = @{ after_pause = $s1; after_play = $s2; backend = [string]$c[3].result.backend }
        if ($s1 -eq 'paused' -and $s2 -eq 'playing') { return (New-StepResult PASS ('paused → playing, backend ' + $m.backend) $m) }
        if ($s1 -eq 'unknown' -or $s2 -eq 'unknown') { return (New-StepResult FAIL ('backend ' + $m.backend + ' не отдаёт состояние (unknown): pause ' + $s1 + ', play ' + $s2) $m) }
        return (New-StepResult FAIL ('после pause: ' + $s1 + ', после play: ' + $s2 + ' (ожидалось paused → playing)') $m)
      }
    },
    @{
      Id = 'E07-09'; Title = 'Пауза музыки на время ответа ассистента: включите трек, скажите «Артём, сколько времени?»'
      Type = 'manual'; DryRun = 'skip'
      Expected = 'музыка встаёт на паузу на время ответа и продолжается после (если склейка это реализовала; иначе n и пометка)'
      Action = { param($Ctx) Ask-YesNo 'Музыка встала на паузу на время ответа и затем продолжилась?' -Hint 'Dotify играет трек; скажите «Артём, сколько времени?»' }
    }
  )
}
