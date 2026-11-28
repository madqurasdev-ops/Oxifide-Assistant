# E08: Brain. Автор: coder (parts\coder\E08-brain\e08_brain.py и hostcheck/, не переписывались).
# Основной прогон — e08_brain.py (навыки без ключей + опциональные ключи). PARTIAL (обязательные PASS, ключи SKIP) = успех, не FAIL.
# Код выхода частей: 1, если есть хотя бы один FAIL; иначе 0 (PASS и/или SKIP). Статусы шагов главные; exit 1 без FAIL-шага — расхождение.
# Дополнительно: HostCheck (реальный AssistantPipeline). Корень репо передаём явно из run_all
# (VA_REPO_ROOT, --repo и -p:RepoRoot): автопоиск от .csproj в ките нашёл бы сам worktree кита (без Skills).

function Invoke-E08Brain($Ctx) {
    if ($Ctx.Shared.ContainsKey('Part_E08brain')) { return $Ctx.Shared['Part_E08brain'] }
    $pySys = $Ctx.Python['system']
    if (-not $pySys) { $pySys = $Ctx.Python['brain'] }
    if (-not $pySys) {
        $o = [pscustomobject]@{ ok = $false; prereq = $true; error = 'нет python, чтобы запустить e08_brain.py' }
        $Ctx.Shared['Part_E08brain'] = $o; return $o
    }
    $script = Join-KitPath $Ctx.KitRoot 'parts\coder\E08-brain\e08_brain.py'
    $out = Join-Path $Ctx.RunDir 'e08-brain'
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    $a = @($script, '--repo', $Ctx.RepoRoot, '--out', $out)
    if ($Ctx.Python['brain']) { $a += @('--python', $Ctx.Python['brain']) }
    $r = Invoke-Proc -File $pySys -Args $a -TimeoutSec 300 -Name 'e08-brain'
    $doc = Read-CoderReport $out 'E08-brain'
    if ($null -eq $doc) {
        $msg = $r.Stdout + ' ' + $r.Stderr
        $prereq = ($r.ExitCode -ne 0 -and ($msg -match 'venv not found'))
        $o = [pscustomobject]@{ ok = $false; prereq = $prereq; exit = $r.ExitCode; error = ('e08_brain.py не дал JSON (exit ' + $r.ExitCode + '): ' + (( $msg -split "`n" | Where-Object { $_ } | Select-Object -Last 2) -join ' ') ) }
        $Ctx.Shared['Part_E08brain'] = $o; return $o
    }
    # Статусы шагов главные. SKIP по ключам — не провал. Exit 1 без FAIL — расхождение (не меняет статус шага).
    $o = [pscustomobject]@{ ok = $true; steps = @($doc.checks); overall = [string]$doc.overall; exit = $r.ExitCode; json = (Join-Path $out 'E08-brain.json') }
    $o | Add-Member -NotePropertyName exitMismatch -NotePropertyValue (Get-E08ExitMismatch -Steps $o.steps -ExitCode $r.ExitCode -Name 'e08_brain.py')
    $Ctx.Shared['Part_E08brain'] = $o
    return $o
}

function Get-E08BrainStep($Ctx, [string]$Id) {
    $null = Invoke-E08Brain $Ctx
    return (Add-E08ExitMismatchNote (Get-CachedPartStep $Ctx 'Part_E08brain' $Id) $Ctx 'Part_E08brain')
}

function Invoke-E08Host($Ctx) {
    if ($Ctx.Shared.ContainsKey('Part_E08host')) { return $Ctx.Shared['Part_E08host'] }
    $dn = Find-Dotnet
    if (-not $dn) {
        $o = [pscustomobject]@{ ok = $false; prereq = $true; error = 'dotnet SDK не найден (нужен .NET 8 SDK)' }
        $Ctx.Shared['Part_E08host'] = $o; return $o
    }
    $proj = Join-KitPath $Ctx.KitRoot 'parts\coder\E08-brain\hostcheck\HostCheck.csproj'
    $art = Join-Path $Ctx.RunDir 'e08-hostcheck'
    # Корень передаём явно: VA_REPO_ROOT + -p:RepoRoot (сборка) и --repo (запуск).
    # Без этого dotnet, запущенный из worktree кита, находит host/modules этого worktree (часто без Skills) и падает с CS0234.
    $envh = @{ VA_REPO_ROOT = $Ctx.RepoRoot; VA_REPO = $Ctx.RepoRoot }
    $b = Invoke-Proc -File $dn -Args @('build', $proj, '-c', 'Release', '--artifacts-path', $art, ('-p:RepoRoot=' + $Ctx.RepoRoot), '-nologo', '-v', 'q') -TimeoutSec 900 -Name 'e08-hostcheck-build' -Env $envh
    if ($b.ExitCode -ne 0) {
        $errs = @($b.Stdout -split "`r?`n" | Where-Object { $_ -match 'error ' } | ForEach-Object { ($_ -replace '^.*?: error ', 'error ' -replace '\s*\[.*$', '') } | Select-Object -Unique -First 3)
        $apiMissing = ($b.Stdout -match 'CS0234|CS0246|CS0103|CS1061')
        $hint = ''
        if ($apiMissing) { $hint = ' — в RepoRoot нет API Skills/LocalTimer (нужна ветка вроде 8139105)' }
        $o = [pscustomobject]@{ ok = $false; prereq = [bool]$apiMissing; error = ('сборка HostCheck не прошла (exit ' + $b.ExitCode + '): ' + ($errs -join ' | ') + $hint + '; см. ' + $b.LogPath) }
        $Ctx.Shared['Part_E08host'] = $o; return $o
    }
    $dll = Get-ChildItem -LiteralPath (Join-Path $art 'bin') -Filter 'HostCheck.dll' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $dll) {
        $o = [pscustomobject]@{ ok = $false; error = 'HostCheck.dll не найден после сборки (искали в artifacts/bin)' }
        $Ctx.Shared['Part_E08host'] = $o; return $o
    }
    # VA_E08_HOSTCHECK_REPO — только для проверки: подменяет --repo при уже собранном HostCheck (сборка всегда из Ctx.RepoRoot).
    $runRepo = $Ctx.RepoRoot
    if ($env:VA_E08_HOSTCHECK_REPO) { $runRepo = $env:VA_E08_HOSTCHECK_REPO }
    $r = Invoke-Proc -File $dn -Args @($dll.FullName, '--repo', $runRepo, '--timer-seconds', '5') -TimeoutSec 240 -Name 'e08-hostcheck-run' -Env $envh
    $ojson = Get-LastJsonLine $r.Stdout
    if ($null -eq $ojson) {
        $o = [pscustomobject]@{ ok = $false; error = ('HostCheck не вернул JSON (exit ' + $r.ExitCode + ', timeout=' + $r.TimedOut + '), см. ' + $r.LogPath) }
        $Ctx.Shared['Part_E08host'] = $o; return $o
    }
    $o = [pscustomobject]@{ ok = $true; steps = @($ojson.checks); exit = $r.ExitCode }
    $o | Add-Member -NotePropertyName exitMismatch -NotePropertyValue (Get-E08ExitMismatch -Steps $o.steps -ExitCode $r.ExitCode -Name 'HostCheck')
    $Ctx.Shared['Part_E08host'] = $o
    return $o
}

function Get-E08HostFields($Res, $Ctx, [string]$Id) {
    if ($null -eq $Res) { return $Res }
    if (-not $Ctx.Shared.ContainsKey('Part_E08host')) { return $Res }
    $o = $Ctx.Shared['Part_E08host']
    if ($o.ok) {
        foreach ($x in @($o.steps)) {
            $xid = [string](Get-PsProp $x 'id')
            if (-not $xid) { $xid = [string](Get-PsProp $x 'Id') }
            if ($xid -ne $Id) { continue }
            $reason = [string](Get-PsProp $x 'reason')
            $err = [string](Get-PsProp $x 'error')
            $bits = @()
            if ($reason) { $bits += ('reason=' + $reason) }
            if ($err) { $bits += ('error=' + $err) }
            if ($bits.Count -gt 0) {
                if ($Res.Metrics) {
                    if ($reason) { $Res.Metrics['reason'] = $reason }
                    if ($err) { $Res.Metrics['error'] = $err }
                }
                if ($Res.Detail -notmatch 'reason=') {
                    $Res.Detail = (($Res.Detail + ' | ' + ($bits -join '; ')).Trim(' ', '|'))
                }
            }
            break
        }
    }
    return (Add-E08ExitMismatchNote $Res $Ctx 'Part_E08host')
}

function Get-E08HostStep($Ctx, [string]$Id) {
    $null = Invoke-E08Host $Ctx
    $h0miss = 'E08-H0 нет в JSON — корень репо разрешён, проверка стартовала без ошибки'
    if ($Id -eq 'E08-H0') {
        return (Get-E08HostFields (Get-CachedPartStep $Ctx 'Part_E08host' 'E08-H0' -IfMissing SKIP -MissingDetail $h0miss) $Ctx $Id)
    }
    $h0 = Get-CachedPartStep $Ctx 'Part_E08host' 'E08-H0' -IfMissing SKIP -MissingDetail $h0miss
    if ($h0.Status -eq 'FAIL') {
        $why = 'не запускались: E08-H0 FAIL'
        if ($h0.Detail) { $why = $why + ' (' + $h0.Detail + ')' }
        return (New-StepResult BLOCKED $why)
    }
    return (Get-E08HostFields (Get-CachedPartStep $Ctx 'Part_E08host' $Id) $Ctx $Id)
}

function Get-E08ExitMismatch {
    param($Steps, [int]$ExitCode, [string]$Name)
    $hasFail = $false
    foreach ($s in @($Steps)) {
        $st = [string](Get-PsProp $s 'status')
        if (-not $st) { $st = [string](Get-PsProp $s 'Status') }
        if ($st.ToUpper() -eq 'FAIL') { $hasFail = $true; break }
    }
    if ($ExitCode -ne 0 -and -not $hasFail) {
        return ('расхождение: ' + $Name + ' exit ' + $ExitCode + ' при отсутствии FAIL-шагов (ожидался 0, если только PASS/SKIP)')
    }
    if ($ExitCode -eq 0 -and $hasFail) {
        return ('расхождение: ' + $Name + ' exit 0 при наличии FAIL-шага (ожидался 1)')
    }
    return $null
}

function Add-E08ExitMismatchNote($Res, $Ctx, [string]$CacheKey) {
    if ($null -eq $Res) { return $Res }
    if (-not $Ctx.Shared.ContainsKey($CacheKey)) { return $Res }
    $o = $Ctx.Shared[$CacheKey]
    $note = $null
    if ($o.PSObject.Properties['exitMismatch']) { $note = $o.exitMismatch }
    if (-not $note) { return $Res }
    if ($Res.Metrics) { $Res.Metrics['exit_mismatch'] = [string]$note }
    if ($Res.Detail -notmatch 'расхождение:') { $Res.Detail = (($Res.Detail + ' | ' + $note).Trim(' ', '|')) }
    return $Res
}

@{
  Id = 'E08'
  Title = 'Brain: навыки без ключей, опциональные живые ключи, хост (время/таймер)'
  Author = 'coder'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{ Id = 'E08-01'; Title = 'tools/list: есть complete и providers.status'; Type = 'auto'; DryRun = 'run'; TimeoutSec = 120
       Expected = 'модуль brain стартует, в списке тулов есть complete и providers.status'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-01' } },
    @{ Id = 'E08-02'; Title = 'Навык «Который час?»: provider=local, время совпадает с ОС (±2 мин)'; Type = 'auto'; DryRun = 'run'
       Expected = 'provider=local, model=skill:time, время в ответе близко к часам ОС'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-02' } },
    @{ Id = 'E08-03'; Title = 'Навык «Какое сегодня число?»: дата совпадает с календарём ОС'; Type = 'auto'; DryRun = 'run'
       Expected = 'provider=local, skill=date, день и год ОС есть в ответе'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-03' } },
    @{ Id = 'E08-04'; Title = 'Навык «Поставь таймер на 5 минут»: action timer.start, 300 с'; Type = 'auto'; DryRun = 'run'
       Expected = 'skill=timer, action timer.start, 300 с (срабатывание проверяет HostCheck)'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-04' } },
    @{ Id = 'E08-05'; Title = 'Навык «Сколько будет 2 плюс 2?»: ответ «четыре» / = 4'; Type = 'auto'; DryRun = 'run'
       Expected = 'skill=calc, в тексте «четыре» или в display «= 4»'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-05' } },
    @{ Id = 'E08-06'; Title = 'Без ключей «Расскажи про себя»: no_provider, фраза в характере, без сырой ошибки'; Type = 'auto'; DryRun = 'run'
       Expected = 'finish_reason=no_provider, skill=brain_not_configured, в тексте «мозги» и «ключ», без утечки секрета'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-06' } },
    @{ Id = 'E08-07'; Title = 'Ключ NVIDIA_API_KEY задан: has_key, complete без утечки секрета'; Type = 'auto'; DryRun = 'run'
       Expected = 'если ключ задан — has_key=true только у nvidia, ответ или честный no_provider; иначе SKIP (не провал)'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-07' } },
    @{ Id = 'E08-08'; Title = 'Ключ GEMINI_API_KEY задан: has_key, complete без утечки секрета'; Type = 'auto'; DryRun = 'run'
       Expected = 'как E08-07 для Gemini; нет ключа — SKIP'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-08' } },
    @{ Id = 'E08-09'; Title = 'Ключ OPENROUTER_API_KEY задан: has_key, complete без утечки секрета'; Type = 'auto'; DryRun = 'run'
       Expected = 'как E08-07 для OpenRouter; нет ключа — SKIP'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-09' } },
    @{ Id = 'E08-10'; Title = 'Ollama (OLLAMA_BASE_URL задан): complete через ollama или честный no_provider'; Type = 'auto'; DryRun = 'run'
       Expected = 'если URL задан — провайдер ollama в статусе и ответ или brain_unavailable; иначе SKIP'
       Action = { param($Ctx) Get-E08BrainStep $Ctx 'E08-10' } },
    @{ Id = 'E08-H0'; Title = 'Хост: корень репо разрешён, проверка стартовала без ошибки'; Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
       Expected = 'шага E08-H0 в JSON нет (старт ок) либо, при неверном --repo/VA_REPO_ROOT, FAIL с reason (repo_not_found|startup_error) и error, exit 1'
       Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H0' } },
    @{ Id = 'E08-H1'; Title = 'Хост (AssistantPipeline): «Который час?» — навык time, время совпадает с ОС'; Type = 'auto'; DryRun = 'run'
       Expected = 'H1 PASS, расхождение с часами ОС ≤ 2 мин'
       Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H1' } },
    @{ Id = 'E08-H2'; Title = 'Хост: таймер срабатывает через TimerFired (дрейф ≤ 1.5 с)'; Type = 'auto'; DryRun = 'run'
       Expected = 'H2 PASS'
       Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H2' } },
    @{ Id = 'E08-H3'; Title = 'Хост: «Отмени таймер» снимает; повторно — «нечего снимать»'; Type = 'auto'; DryRun = 'run'
       Expected = 'H3 PASS'
       Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H3' } },
    @{ Id = 'E08-H4'; Title = 'Хост без ключей: «Расскажи про себя» → «Мозги не настроены», без ошибки'; Type = 'auto'; DryRun = 'run'
       Expected = 'H4 PASS, состояние Idle'
       Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H4' } },
    @{ Id = 'E08-host-live'; Title = 'С хостом и ключами: «Артём, расскажи про себя» — характер Артёма, индикатор загрузки Мозгов'
       Type = 'manual'; DryRun = 'skip'
       Expected = 'ответ по-русски, в образе; при медленном ответе виден индикатор, UI не зависает'
       Action = { param($Ctx) Ask-YesNo 'Ответ в характере Артёма, индикатор ожидания был, интерфейс не зависал?' } }
  )
}
