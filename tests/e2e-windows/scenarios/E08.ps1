# E08: Brain (NVIDIA/Gemini/OpenRouter) и хост без ключей. Автор логики: coder (parts\coder\E08-brain\hostcheck — C#, не менялся).
# Адаптер под формат набора: tester. Ключи Brain только из окружения/.env; в отчёт пишется «задан/не задан».

function Invoke-E08Host {
    param($Ctx)
    if ($Ctx.Shared.ContainsKey('E08host')) { return $Ctx.Shared['E08host'] }
    $dn = Find-Dotnet
    if (-not $dn) { $Ctx.Shared['E08host'] = [pscustomobject]@{ ok = $false; prereq = $true; error = 'dotnet SDK не найден (нужен .NET 8 SDK; scripts\setup.ps1 его ставит)' }; return $Ctx.Shared['E08host'] }
    $proj = Join-KitPath $Ctx.KitRoot 'parts\coder\E08-brain\hostcheck\HostCheck.csproj'
    $art = Join-Path $Ctx.RunDir 'e08-artifacts'
    # --artifacts-path: obj/bin всех проектов уходят в папку прогона, репозиторий не засоряется
    $b = Invoke-Proc -File $dn -Args @('build', $proj, '-c', 'Release', '--artifacts-path', $art, ('-p:RepoRoot=' + $Ctx.RepoRoot), '-nologo', '-v', 'q') -TimeoutSec 900 -Name 'e08-hostcheck-build'
    if ($b.ExitCode -ne 0) {
        $errs = @($b.Stdout -split "`r?`n" | Where-Object { $_ -match 'error ' } | ForEach-Object { ($_ -replace '^.*?: error ', 'error ' -replace '\s*\[.*$', '') } | Select-Object -Unique -First 3)
        $apiMissing = ($b.Stdout -match "CS0234|CS0246|CS0103|CS1061")
        $Ctx.Shared['E08host'] = [pscustomobject]@{ ok = $false; prereq = ($Ctx.DryRun -and $apiMissing); error = ('сборка HostCheck не прошла (exit ' + $b.ExitCode + '): ' + ($errs -join ' | ') + ' — вероятно, в RepoRoot нет API (Skills/LocalTimer) из ветки core/brain-local-skills; см. ' + $b.LogPath) }
        return $Ctx.Shared['E08host']
    }
    $dll = Get-ChildItem -LiteralPath (Join-Path $art 'bin') -Filter 'HostCheck.dll' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $dll) { $Ctx.Shared['E08host'] = [pscustomobject]@{ ok = $false; error = 'HostCheck.dll не найден после сборки' }; return $Ctx.Shared['E08host'] }
    $r = Invoke-Proc -File $dn -Args @($dll.FullName, '--repo', $Ctx.RepoRoot, '--timer-seconds', '10') -TimeoutSec 240 -Name 'e08-hostcheck-run'
    $o = Get-LastJsonLine $r.Stdout
    if ($null -eq $o) { $Ctx.Shared['E08host'] = [pscustomobject]@{ ok = $false; error = ('HostCheck не вернул JSON (exit ' + $r.ExitCode + ', timeout=' + $r.TimedOut + '), см. ' + $r.LogPath) }; return $Ctx.Shared['E08host'] }
    $o | Add-Member -NotePropertyName ok -NotePropertyValue $true -Force
    $Ctx.Shared['E08host'] = $o
    return $o
}

function Get-E08HostStep($Ctx, [string]$CheckId) {
    $o = Invoke-E08Host $Ctx
    if (-not $o.ok) {
        if ($o.PSObject.Properties['prereq'] -and $o.prereq) { return (New-StepResult SKIP $o.error) }
        return (New-StepResult FAIL $o.error)
    }
    $c = @($o.checks | Where-Object { $_.id -eq $CheckId }) | Select-Object -First 1
    if (-not $c) { return (New-StepResult FAIL ('в выводе HostCheck нет проверки ' + $CheckId)) }
    $m = @{}
    foreach ($p in $c.PSObject.Properties) { if ($p.Name -notin @('id', 'status', 'title')) { $m[$p.Name] = [string]$p.Value } }
    if ($c.status -eq 'PASS') { return (New-StepResult PASS ([string]$c.title) $m) }
    return (New-StepResult FAIL ([string]$c.title + ' — получено: ' + (($m.GetEnumerator() | ForEach-Object { $_.Key + '=' + $_.Value }) -join '; ')) $m)
}

@{
  Id = 'E08'
  Title = 'Brain: модуль без ключей, навыки хоста (время/таймер), живые ключи'
  Author = 'coder'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{
      Id = 'E08-01'; Title = 'Модуль brain: health и providers.status без ключей (процесс стартует, провайдеры без ключа)'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 120
      Expected = 'health ok; providers.status отдаёт порядок и has_key=false у всех при пустом окружении'
      Action = {
        param($Ctx)
        $empty = @{ NVIDIA_API_KEY = ''; GEMINI_API_KEY = ''; OPENROUTER_API_KEY = ''; OLLAMA_API_KEY = ''; BRAIN_CONFIG = ''; BRAIN_PROVIDER_ORDER = ''; BRAIN_OLLAMA = ''; BRAIN_LOCAL_SKILLS = '' }
        $h = Invoke-Mcp -Module brain -Tool health -Env $empty -TimeoutSec 90 -Name 'e08-01-health'
        if (-not $h.ok) { if ($h.PSObject.Properties['missing_venv']) { return (New-StepResult SKIP $h.error) }; return (New-StepResult FAIL ('health: ' + $h.error)) }
        $p = Invoke-Mcp -Module brain -Tool providers.status -Env $empty -TimeoutSec 90 -Name 'e08-01-providers'
        if (-not $p.ok) { return (New-StepResult FAIL ('providers.status: ' + $p.error)) }
        $names = @($p.result.providers | ForEach-Object { $_.name })
        $withKey = @($p.result.providers | Where-Object { $_.has_key })
        $m = @{ providers = ($names -join ','); order = (@($p.result.order) -join ','); start_s = $h.start_s }
        if ($withKey.Count -gt 0) { return (New-StepResult FAIL ('has_key=true при пустом окружении у: ' + (($withKey | ForEach-Object { $_.name }) -join ',') + ' (ключ взялся из конфига/.env модуля?)') $m) }
        return (New-StepResult PASS ('brain жив, провайдеры: ' + ($names -join ', ') + ', без ключей') $m)
      }
    },
    @{
      Id = 'E08-02'; Title = 'Хост (реальный AssistantPipeline) без ключей: «Который час?» → навык time, время совпадает с ОС'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
      Expected = 'H1: ответ навыка, расхождение с часами ОС ≤ 2 мин'
      Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H1' }
    },
    @{
      Id = 'E08-03'; Title = 'Хост: «Поставь таймер на 10 секунд» срабатывает через хост (дрейф ≤ 1.5 с)'
      Type = 'auto'; DryRun = 'run'
      Expected = 'H2: TimerFired + реплика «таймер»'
      Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H2' }
    },
    @{
      Id = 'E08-04'; Title = 'Хост: «Отмени таймер» снимает таймер; повторно — «нечего снимать»'
      Type = 'auto'; DryRun = 'run'
      Expected = 'H3: active 1 → 0, ответы различаются'
      Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H3' }
    },
    @{
      Id = 'E08-05'; Title = 'Хост без ключей: «Расскажи про себя» → честное «Мозги не настроены», без ошибки и без зависания'
      Type = 'auto'; DryRun = 'run'
      Expected = 'H4: Meta «Мозги не настроены», состояние Idle, pipeline не сообщил об ошибке'
      Action = { param($Ctx) Get-E08HostStep $Ctx 'E08-H4' }
    },
    @{
      Id = 'E08-06'; Title = 'Живые ключи: brain.complete отвечает хотя бы одним провайдером (ключи берутся из вашего .env, значения не пишутся)'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 120
      Expected = 'непустой ответ ≤ 15 с (экран загрузки ~5 с / таймаут 15 с по плану A09)'
      Action = {
        param($Ctx)
        $names = @('NVIDIA_API_KEY', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY')
        $set = @($names | Where-Object { (Get-KeyStatus $_ $Ctx.EnvFiles) -eq 'задан' })
        if ($set.Count -eq 0) { return (New-StepResult SKIP 'ни один ключ Brain не задан (NVIDIA/Gemini/OpenRouter в .env или окружении)') }
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $callArgs = @{ messages = @(@{ role = 'user'; content = 'Ответь одним словом: привет' }); max_tokens = 32 }
        $c = Invoke-Mcp -Module brain -Tool complete -Arguments $callArgs -TimeoutSec 60 -Name 'e08-06-complete'
        $sw.Stop()
        $m = @{ keys_set = ($set -join ','); seconds = [math]::Round($sw.Elapsed.TotalSeconds, 1) }
        if (-not $c.ok) { return (New-StepResult FAIL ('complete: ' + (Hide-Secrets ([string]$c.error))) $m) }
        $txt = [string]$c.result.text
        if (-not $txt -and $c.result.PSObject.Properties['content']) { $txt = [string]$c.result.content }
        $prov = [string]$c.result.provider
        $m['provider'] = $prov
        if (-not $txt.Trim()) { return (New-StepResult FAIL ('ответ пуст, провайдер ' + $prov) $m) }
        if ($sw.Elapsed.TotalSeconds -gt 15) { return (New-StepResult FAIL ('ответ получен, но за ' + $m.seconds + ' с (> 15)') $m) }
        return (New-StepResult PASS ('провайдер ' + $prov + ', ' + $m.seconds + ' с, ответ ' + $txt.Trim().Length + ' симв.') $m)
      }
    },
    @{
      Id = 'E08-07'; Title = 'С хостом и ключами: «Артём, расскажи про себя» → ответ в характере Артёма из Metro; индикатор загрузки Мозгов ~5 с'
      Type = 'manual'; DryRun = 'skip'
      Expected = 'ответ по-русски, в образе, без «я языковая модель»; при медленном ответе виден индикатор, а не зависание'
      Action = { param($Ctx) Ask-YesNo 'Ответ в характере Артёма, индикатор ожидания был, интерфейс не зависал?' }
    }
  )
}
