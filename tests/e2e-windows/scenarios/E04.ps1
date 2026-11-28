# E04: wake-word «Артём» + ложные срабатывания. Автор: тестировщик (полностью). Формат: см. /workspace/e2e-kit/CONTRIBUTING.md
# Нужен voice-wake из ветки core/voice-wake-artem (python -m va_voice.wake_server) и модель Vosk small-ru.
# Корпус: fixtures\wav (30 файлов 16 кГц, синтез Piper: ru irina/dmitri/ruslan; ни одного игрового файла).

function Invoke-E04Files {
    param($Ctx)
    # Один раз на прогон: гоним весь корпус через wake_server, результат кладём в $Ctx.Shared.E04
    if ($Ctx.Shared.ContainsKey('E04')) { return $Ctx.Shared['E04'] }
    $py = $Ctx.Python['voice']
    if (-not $py) { $Ctx.Shared['E04'] = [pscustomobject]@{ ok = $false; error = 'нет venv модуля voice (modules\voice\.venv): запустите scripts\setup.ps1'; prereq = $true }; return $Ctx.Shared['E04'] }
    $wakeSrv = Join-Path (Join-Path (Join-Path (Join-Path (Join-Path $Ctx.RepoRoot 'modules') 'voice') 'src') 'va_voice') 'wake_server.py'
    if (-not (Test-Path -LiteralPath $wakeSrv)) { $Ctx.Shared['E04'] = [pscustomobject]@{ ok = $false; error = 'в этой ветке нет va_voice\wake_server.py (voice-wake «Артём» не влит)'; prereq = $true }; return $Ctx.Shared['E04'] }
    if (-not (Test-Path -LiteralPath $Ctx.WakeModel)) { $Ctx.Shared['E04'] = [pscustomobject]@{ ok = $false; error = ('нет модели wake: ' + $Ctx.WakeModel + ' (modules\voice\tools\download_wake_model.py vosk)'); prereq = $true }; return $Ctx.Shared['E04'] }
    $keep = Join-Path $Ctx.RunDir 'e04-followup'
    $a = @((Join-Path (Join-Path $Ctx.KitRoot 'py') 'e04_wake.py'), 'files', '--repo', $Ctx.RepoRoot, '--wav-dir', (Join-Path $Ctx.Fixtures 'wav'),
           '--model', $Ctx.WakeModel, '--log-dir', $Ctx.LogDir, '--workers', '3', '--keep-utterances', $keep)
    $r = Invoke-Proc -File $py -Args $a -TimeoutSec 900 -Name 'e04-files' -Env @{ PYTHONDONTWRITEBYTECODE = '1' }
    $o = Get-LastJsonLine $r.Stdout
    if ($null -eq $o) { $o = [pscustomobject]@{ ok = $false; error = ('нет JSON от e04_wake.py (exit ' + $r.ExitCode + '), см. ' + $r.LogPath) } }
    $o | Add-Member -NotePropertyName keep_dir -NotePropertyValue $keep -Force
    $Ctx.Shared['E04'] = $o
    return $o
}

function Get-E04Fail($o) {
    if ($o.PSObject.Properties['prereq'] -and $o.prereq) { return (New-StepResult SKIP ('нет предпосылки: ' + $o.error)) }
    return (New-StepResult FAIL ([string]$o.error))
}

@{
  Id = 'E04'
  Title = 'Wake «Артём»: срабатывание, ложные слова, запись фразы после wake, STT, живой микрофон'
  Author = 'tester'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{
      Id = 'E04-01'; Title = 'Файлы «Артём…» (11 шт., 3 голоса, медленно, с вопросом) → wake срабатывает'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
      Expected = '11/11 файлов дают voice/wake (план приёмки A14: 100 % группы «должен»)'
      Action = {
        param($Ctx)
        $o = Invoke-E04Files $Ctx
        if (-not $o.ok) { return (Get-E04Fail $o) }
        $m = @{ hits = $o.hits; of = $o.must; engine = $o.rows[0].engine }
        if ($o.errors.Count -gt 0) { return (New-StepResult FAIL ('ошибки wake_server на файлах: ' + (($o.errors | ForEach-Object { $_.file + ': ' + $_.detail }) -join '; ')) $m) }
        if ($o.hits -eq $o.must) { return (New-StepResult PASS ('сработал на всех ' + $o.must) $m) }
        return (New-StepResult FAIL ('сработал на ' + $o.hits + ' из ' + $o.must + '; пропущены: ' + ($o.missed_files -join ', ')) $m)
      }
    },
    @{
      Id = 'E04-02'; Title = 'Ложные слова и шум (артист, артемида, атом, Артур, отём, артель, погода, чайник, тишина, белый шум, «сколько времени» без имени)'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
      Expected = '0 из 19 файлов дают voice/wake (план приёмки A14)'
      Action = {
        param($Ctx)
        $o = Invoke-E04Files $Ctx
        if (-not $o.ok) { return (Get-E04Fail $o) }
        $m = @{ false_wakes = $o.false_wakes; of = $o.negatives }
        if ($o.errors.Count -gt 0) { return (New-StepResult FAIL ('ошибки wake_server: ' + (($o.errors | ForEach-Object { $_.file + ': ' + $_.detail }) -join '; ')) $m) }
        if ($o.false_wakes -eq 0) { return (New-StepResult PASS ('ложных срабатываний нет на ' + $o.negatives + ' файлах') $m) }
        return (New-StepResult FAIL ('ложных срабатываний ' + $o.false_wakes + ' из ' + $o.negatives + ': ' + ($o.false_files -join ', ')) $m)
      }
    },
    @{
      Id = 'E04-03'; Title = 'Задержка wake (от старта прослушивания до события voice/wake по файлу)'
      Type = 'auto'; DryRun = 'run'
      Expected = 'медиана ≤ 3.0 с, максимум ≤ 4.0 с (слово ~0.7 с + финализация движка)'
      Action = {
        param($Ctx)
        $o = Invoke-E04Files $Ctx
        if (-not $o.ok) { return (Get-E04Fail $o) }
        if ($null -eq $o.latency_median_s) { return (New-StepResult FAIL 'нет ни одного срабатывания — задержку не измерить') }
        $m = @{ median_s = $o.latency_median_s; max_s = $o.latency_max_s }
        if ($o.latency_median_s -le 3.0 -and $o.latency_max_s -le 4.0) { return (New-StepResult PASS ('медиана ' + $o.latency_median_s + ' с, максимум ' + $o.latency_max_s + ' с') $m) }
        return (New-StepResult FAIL ('медиана ' + $o.latency_median_s + ' с, максимум ' + $o.latency_max_s + ' с (порог 3.0 / 4.0)') $m)
      }
    },
    @{
      Id = 'E04-04'; Title = 'После wake записана фраза: voice/vad с длительностью > 0.3 с и WAV в папке hand-off'
      Type = 'auto'; DryRun = 'run'
      Expected = 'для всех файлов «Артём, <вопрос>» (wake_artem_time_*, persona_*: 7 шт.) фраза записана'
      Action = {
        param($Ctx)
        $o = Invoke-E04Files $Ctx
        if (-not $o.ok) { return (Get-E04Fail $o) }
        $m = @{ ok = $o.followup_ok; of = $o.followup_total }
        if ($o.followup_total -gt 0 -and $o.followup_ok -eq $o.followup_total) { return (New-StepResult PASS ('записано ' + $o.followup_ok + ' из ' + $o.followup_total) $m) }
        return (New-StepResult FAIL ('записано ' + $o.followup_ok + ' из ' + $o.followup_total) $m)
      }
    },
    @{
      Id = 'E04-05'; Title = 'STT хвоста «…сколько времени?» (voice.transcribe по записанной фразе), Whisper по умолчанию'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 600
      Expected = 'в тексте всех 3 файлов wake_artem_time_* есть «времен»'
      Action = {
        param($Ctx)
        $o = Invoke-E04Files $Ctx
        if (-not $o.ok) { return (Get-E04Fail $o) }
        $files = @(Get-ChildItem -LiteralPath $o.keep_dir -Filter 'wake_artem_time_*.followup.wav' -ErrorAction SilentlyContinue)
        if ($files.Count -eq 0) { return (New-StepResult FAIL 'нет записанных хвостов (E04-04 не дал файлов)') }
        $good = 0; $texts = @(); $errs = @()
        foreach ($f in $files) {
            $t = Invoke-Mcp -Module voice -Tool transcribe -Arguments @{ path = $f.FullName; language = 'ru' } -TimeoutSec 400 -Name ('e04-stt-' + $f.BaseName)
            if (-not $t.ok) { $errs += ($f.Name + ': ' + $t.error); continue }
            $txt = [string]$t.result.text
            $texts += ($f.BaseName.Substring(0, 20) + ' → «' + $txt.Trim() + '»')
            if ($txt.ToLower().Contains('времен')) { $good++ }
        }
        $m = @{ good = $good; of = $files.Count }
        if ($errs.Count -gt 0 -and $good -eq 0 -and $Ctx.DryRun -and (($errs -join ' ') -match 'MissingDependency|not installed')) { return (New-StepResult SKIP ('в этом venv нет faster-whisper (extra [stt]); на Windows после setup.ps1 он должен быть: ' + $errs[0])) }
        if ($errs.Count -gt 0 -and $good -eq 0) { return (New-StepResult FAIL ('transcribe не отработал: ' + ($errs -join '; ')) $m) }
        if ($good -eq $files.Count) { return (New-StepResult PASS ($texts -join ' | ') $m) }
        return (New-StepResult FAIL ('«времен» в ' + $good + ' из ' + $files.Count + ': ' + ($texts -join ' | ') + ' ' + ($errs -join '; ')) $m)
      }
    },
    @{
      Id = 'E04-06'; Title = 'Динамики → живой микрофон: проиграть «Артём» и ложные слова (до 8 файлов), wake слышит'
      Type = 'semi'; DryRun = 'skip'; TimeoutSec = 300
      Expected = 'все «Артём» — срабатывание, все ложные — тишина (громкость ~50 %, микрофон ПК по умолчанию)'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'только Windows (winsound)') }
        $py = $Ctx.Python['voice']
        if (-not $py) { return (New-StepResult SKIP 'нет venv voice') }
        if (-not (Test-Path -LiteralPath $Ctx.WakeModel)) { return (New-StepResult SKIP ('нет модели wake: ' + $Ctx.WakeModel)) }
        $a = @((Join-Path (Join-Path $Ctx.KitRoot 'py') 'e04_wake.py'), 'speaker', '--repo', $Ctx.RepoRoot, '--wav-dir', (Join-Path $Ctx.Fixtures 'wav'), '--model', $Ctx.WakeModel, '--log-dir', $Ctx.LogDir, '--max-files', '8')
        Write-Host '    Сейчас из динамиков прозвучат слова. Тишина в комнате, микрофон направлен к колонкам.' -ForegroundColor DarkCyan
        $r = Invoke-Proc -File $py -Args $a -TimeoutSec 300 -Name 'e04-speaker'
        $o = Get-LastJsonLine $r.Stdout
        if ($null -eq $o -or -not $o.ok) { $e = 'нет результата'; if ($o) { $e = $o.error }; return (New-StepResult FAIL ('speaker-режим не отработал: ' + $e + ', см. ' + $r.LogPath)) }
        $m = @{ hits = $o.hits; of = $o.must; false_wakes = $o.false_wakes; of_neg = $o.negatives }
        if ($o.hits -eq $o.must -and $o.false_wakes -eq 0) { return (New-StepResult PASS ('через динамики: ' + $o.hits + '/' + $o.must + ', ложных 0') $m) }
        return (New-StepResult FAIL ('через динамики: ' + $o.hits + '/' + $o.must + ' пропущено: ' + ($o.missed_files -join ', ') + '; ложные: ' + ($o.false_files -join ', ')) $m)
      }
    },
    @{
      Id = 'E04-07'; Title = 'Живой голос: скажите «Артём» 10 раз за 60 с (пауза 3–5 с, разная интонация и расстояние 0.5–2 м)'
      Type = 'semi'; DryRun = 'skip'; TimeoutSec = 200
      Expected = '≥ 9 из 10 срабатываний за 60 с'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'нужен живой микрофон Windows') }
        $py = $Ctx.Python['voice']
        if (-not $py -or -not (Test-Path -LiteralPath $Ctx.WakeModel)) { return (New-StepResult SKIP 'нет venv voice или модели wake') }
        $ok = Ask-YesNo 'Готовы? После «y» 60 секунд счёт идёт: говорите «Артём» с паузами. Начать?' -Hint 'сядьте как обычно за ПК; в консоли будет «wake #N» на каждое срабатывание'
        if ($ok.Status -ne 'PASS') { return $ok }
        $a = @((Join-Path (Join-Path $Ctx.KitRoot 'py') 'e04_wake.py'), 'live', '--repo', $Ctx.RepoRoot, '--model', $Ctx.WakeModel, '--log-dir', $Ctx.LogDir, '--seconds', '60')
        $r = Invoke-Proc -File $py -Args $a -TimeoutSec 180 -Name 'e04-live10'
        $o = Get-LastJsonLine $r.Stdout
        if ($null -eq $o -or -not $o.ok) { return (New-StepResult FAIL ('не отработал: ' + $r.LogPath)) }
        $m = @{ wakes = $o.wakes; seconds = 60 }
        if ($o.wakes -ge 9) { return (New-StepResult PASS ('срабатываний ' + $o.wakes) $m) }
        return (New-StepResult FAIL ('срабатываний ' + $o.wakes + ' из 10 ожидаемых') $m)
      }
    },
    @{
      Id = 'E04-08'; Title = 'Ложные срабатывания на живой речи: N минут (по умолчанию 5) разговор/ТВ/музыка БЕЗ слова «Артём»'
      Type = 'semi'; DryRun = 'skip'; TimeoutSec = 3700
      Expected = '0 срабатываний за 5 минут (норма плана: ≤ 1 за 30 минут в тихой комнате; для ТВ/разговора — информативно)'
      Action = {
        param($Ctx)
        if (-not $Ctx.IsWindows) { return (New-StepResult SKIP 'нужен живой микрофон Windows') }
        $py = $Ctx.Python['voice']
        if (-not $py -or -not (Test-Path -LiteralPath $Ctx.WakeModel)) { return (New-StepResult SKIP 'нет venv voice или модели wake') }
        $min = $Ctx.Opt.FalseWakeMinutes
        $ok = Ask-YesNo ('Готовы? ' + $min + ' мин слушаем: говорите/включите ТВ или подкаст, но НЕ называйте Артёма (и его имя в роликах тоже). Начать?')
        if ($ok.Status -ne 'PASS') { return $ok }
        $a = @((Join-Path (Join-Path $Ctx.KitRoot 'py') 'e04_wake.py'), 'live', '--repo', $Ctx.RepoRoot, '--model', $Ctx.WakeModel, '--log-dir', $Ctx.LogDir, '--seconds', [string]($min * 60))
        $r = Invoke-Proc -File $py -Args $a -TimeoutSec ($min * 60 + 120) -Name 'e04-livefalse'
        $o = Get-LastJsonLine $r.Stdout
        if ($null -eq $o -or -not $o.ok) { return (New-StepResult FAIL ('не отработал: ' + $r.LogPath)) }
        $m = @{ false_wakes = $o.wakes; minutes = $min }
        if ($o.wakes -eq 0) { return (New-StepResult PASS ('ложных срабатываний нет за ' + $min + ' мин') $m) }
        return (New-StepResult FAIL ('ложных срабатываний: ' + $o.wakes + ' за ' + $min + ' мин') $m)
      }
    },
    @{
      Id = 'E04-09'; Title = 'С хостом: скажите «Артём, сколько времени?» 5 раз — ответ голосом'
      Type = 'manual'; DryRun = 'skip'
      Expected = '≥ 4 из 5 ответов голосом с верным временем; озвучка не обрывается, задержка ощутимо < 8 с'
      Action = { param($Ctx) Ask-YesNo 'Запустите хост (ярлык) и скажите «Артём, сколько времени?» 5 раз. Ответил голосом верно минимум 4 раза из 5?' -Hint 'если хост не стартует — отметьте n и приложите host-*.log из %LOCALAPPDATA%\VoiceAssistant\logs' }
    },
    @{
      Id = 'E04-10'; Title = 'С хостом: ответ ассистента не будит его самого (one-shot wake) и музыка/ТВ не вызывают лишних ответов'
      Type = 'manual'; DryRun = 'skip'
      Expected = 'после ответа ассистент молчит, пока вы снова не скажете «Артём» (3 раунда подряд без самозапуска)'
      Action = { param($Ctx) Ask-YesNo 'Ассистент 3 раза подряд ответил и затем замолчал (сам себя не запускал)?' }
    }
  )
}
