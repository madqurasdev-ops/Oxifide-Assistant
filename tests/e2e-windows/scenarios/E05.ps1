# E05: XTTS-v2 на GPU. Автор логики: coder (parts\coder\E05-xtts-gpu\e05_xtts_gpu.py, не переписывался).
# Обёртка мапит проверки JSON 1:1. Дополнительно: прослушивание WAV и ручной шаг с хостом.
# В DryRun скрипт кодера запускается с --dry-run (CUDA/GPU шаги SKIP); фолбэк Piper гоняем отдельно, он не требует GPU.

function Get-E05Ref($Ctx) {
    if ($env:VA_VOICE_REF) { return $env:VA_VOICE_REF }
    if ($Ctx.Shared.ContainsKey('E06ref') -and $Ctx.Shared['E06ref']) { return $Ctx.Shared['E06ref'] }
    foreach ($rel in @(@('voices', 'artem'), @('voice_ref', 'artem'))) {
        $d = $Ctx.DataDir
        foreach ($p in $rel) { $d = Join-Path $d $p }
        if (Test-Path -LiteralPath $d) { return $d }
    }
    return $null
}

function Test-E05Branch($Ctx) {
    $f = Join-Path (Join-Path (Join-Path (Join-Path (Join-Path $Ctx.RepoRoot 'modules') 'voice') 'src') 'va_voice') 'tts_worker.py'
    return (Test-Path -LiteralPath $f)
}

function Invoke-E05Coder($Ctx) {
    if ($Ctx.Shared.ContainsKey('Part_E05')) { return $Ctx.Shared['Part_E05'] }
    $py = $Ctx.Python['voice']
    if (-not $py) {
        $o = [pscustomobject]@{ ok = $false; prereq = $true; error = 'нет venv voice (modules\voice\.venv): запустите scripts\setup.ps1' }
        $Ctx.Shared['Part_E05'] = $o; return $o
    }
    $script = Join-KitPath $Ctx.KitRoot 'parts\coder\E05-xtts-gpu\e05_xtts_gpu.py'
    $resDir = Join-Path $Ctx.RunDir 'e05-results'
    New-Item -ItemType Directory -Force -Path $resDir | Out-Null
    $a = @($script, '--python', $py, '--repo', $Ctx.RepoRoot, '--results', $resDir)
    if ($Ctx.ModelsDir) { $a += @('--models-dir', $Ctx.ModelsDir) }
    $ref = Get-E05Ref $Ctx
    if ($ref) { $a += @('--voice-ref', $ref) }
    if ($Ctx.DryRun -or -not $ref) { $a += '--dry-run' }
    $envx = @{ PYTHONDONTWRITEBYTECODE = '1' }
    if ($env:COQUI_TOS_AGREED) { $envx['COQUI_TOS_AGREED'] = $env:COQUI_TOS_AGREED }
    $r = Invoke-Proc -File $py -Args $a -TimeoutSec 1800 -Name 'e05-coder' -Env $envx
    $doc = Read-CoderReport $resDir 'E05-xtts-gpu'
    if ($null -eq $doc) {
        $o = [pscustomobject]@{ ok = $false; error = ('e05_xtts_gpu.py не дал JSON (exit ' + $r.ExitCode + '), см. ' + $r.LogPath) }
        $Ctx.Shared['Part_E05'] = $o; return $o
    }
    $o = [pscustomobject]@{ ok = $true; steps = @($doc.checks); overall = [string]$doc.overall; json = (Join-Path $resDir 'E05-xtts-gpu.json'); wav = (Join-Path $resDir 'work\xtts.wav') }
    $Ctx.Shared['Part_E05'] = $o
    $Ctx.Shared['E05wav'] = $o.wav
    return $o
}

function Get-E05CoderStep {
    param($Ctx, [string]$Id, [string]$IfMissing = 'FAIL')
    $null = Invoke-E05Coder $Ctx
    $miss = ''
    if ($IfMissing -eq 'SKIP') {
        $miss = 'в результате части нет шага ' + $Id + ' (кодер не добавляет эту проверку, если CUDA недоступна — на CPU/DryRun это ожидаемо)'
    }
    return (Get-CachedPartStep $Ctx 'Part_E05' $Id -IfMissing $IfMissing -MissingDetail $miss)
}

@{
  Id = 'E05'
  Title = 'XTTS-v2 на GPU: клон голоса, задержка до звука, VRAM с Whisper, Piper, фолбэк, путь с кириллицей'
  Author = 'coder'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{ Id = 'E05-cuda-torch'; Title = 'PyTorch 2.8.0+cu128'; Type = 'auto'; DryRun = 'run'
       Expected = 'версия начинается с 2.8.0 и содержит cu128'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'cuda:torch' } },
    @{ Id = 'E05-cuda-available'; Title = 'torch.cuda.is_available()'; Type = 'auto'; DryRun = 'run'
       Expected = 'True (иначе XTTS уйдёт в Piper)'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'cuda:available' } },
    @{ Id = 'E05-cuda-sm120'; Title = 'Compute capability sm_120 (Blackwell)'; Type = 'auto'; DryRun = 'run'
       Expected = '(12, 0) / sm_120'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'cuda:sm_120' -IfMissing SKIP } },
    @{ Id = 'E05-cuda-device'; Title = 'Имя GPU содержит 5060'; Type = 'auto'; DryRun = 'run'
       Expected = 'RTX 5060 Ti (несовпадение имени — предупреждение, если sm_120 уже PASS)'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'cuda:device' -IfMissing SKIP } },
    @{ Id = 'E05-cuda-smi'; Title = 'nvidia-smi: имя, драйвер, VRAM'; Type = 'auto'; DryRun = 'run'
       Expected = 'есть вывод; нет smi — предупреждение, не провал'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'cuda:smi' } },
    @{ Id = 'E05-xtts-preload'; Title = 'models.preload [tts]: engine_active=xtts, device=cuda, ≤ 90 с'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
       Expected = 'engine=xtts, backend.device=cuda, без фолбэка, ≤ 90 с'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'xtts:preload' } },
    @{ Id = 'E05-xtts-speak'; Title = 'speak той же фразой'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 600
       Expected = 'status=done, есть utterance_id'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'xtts:speak' } },
    @{ Id = 'E05-xtts-first-audio'; Title = 'Время до события voice/tts_audio_start (после preload)'
       Type = 'auto'; DryRun = 'run'
       Expected = '≤ 10 с (PASS); 10–20 с — предупреждение; > 20 с или нет события — FAIL'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'xtts:first_audio' } },
    @{ Id = 'E05-vram-whisper'; Title = 'VRAM при загруженных XTTS + Whisper (models.preload [stt])'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 600
       Expected = 'used VRAM < 7000 МиБ на карте 8 ГБ; 7000–7800 — предупреждение; ≥ 7800 — FAIL'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'vram:whisper' } },
    @{ Id = 'E05-piper-run'; Title = 'Тот же текст через Piper (VA_TTS_ENGINE=piper, speak.to_file)'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
       Expected = 'файл есть, duration > 0; время рядом с XTTS в отчёте'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'piper:run' } },
    @{ Id = 'E05-fallback-forced'; Title = 'Фолбэк: VA_TTS_ENGINE=auto без VA_VOICE_REF → Piper с причиной'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
       Expected = 'engine_active=piper, есть fallback.code (обычно no_reference), speak.to_file успешен'
       Action = {
         param($Ctx)
         # В DryRun скрипт кодера пропускает этот шаг (--dry-run). Гоняем его отдельно: GPU и референсы не нужны.
         if ($Ctx.DryRun -and (Test-E05Branch $Ctx) -and $Ctx.Python['voice']) {
             $bad = Join-Path $Ctx.RunDir 'no-such-reference-dir'
             $out = Join-Path $Ctx.RunDir 'e05-fallback.wav'
             $calls = @(
               @{ tool = 'speak.to_file'; args = @{ text = 'Проверка запасного голоса.'; path = $out }; timeout = 280 },
               @{ tool = 'models.status'; args = @{} }
             )
             $s = Invoke-McpSeq -Module voice -Calls $calls -Env @{ VA_TTS_ENGINE = 'xtts'; VA_VOICE_REF = $bad; VOICE_AUDIO_BACKEND = 'null' } -TimeoutSec 280 -Name 'e05-fallback-kit'
             if (-not $s.ok) { if ($s.PSObject.Properties['missing_venv']) { return (New-StepResult SKIP $s.error) }; return (New-StepResult FAIL ([string]$s.error)) }
             $c = @($s.calls)
             if (-not $c[0].ok) {
                 if ($c[0].error -match '(?i)model|onnx|piper|не найден|not found') { return (New-StepResult SKIP ('нет голоса Piper denis: ' + (Hide-Secrets ([string]$c[0].error)))) }
                 return (New-StepResult FAIL ('speak.to_file упал вместо фолбэка: ' + (Hide-Secrets ([string]$c[0].error))))
             }
             $st = $c[1].result.tts
             $code = ''; if ($st.fallback) { $code = [string]$st.fallback.code }
             $m = @{ engine_active = [string]$st.engine_active; fallback = $code }
             if ($st.engine_active -eq 'piper' -and $code -and (Test-Path -LiteralPath $out)) { return (New-StepResult PASS ('фолбэк на Piper, причина ' + $code) $m) }
             return (New-StepResult FAIL ('engine_active=' + $st.engine_active + ', fallback=' + $code) $m)
         }
         return (Get-E05CoderStep $Ctx 'fallback:forced')
       } },
    @{ Id = 'E05-cyrillic-path'; Title = 'Референсы в каталоге с кириллицей («голоса Артёма») и файл проверка.wav'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
       Expected = 'engine=xtts, speak.to_file успешен'
       Action = { param($Ctx) Get-E05CoderStep $Ctx 'cyrillic:path' } },
    @{ Id = 'E05-listen'; Title = 'Послушайте результат XTTS: голос похож на Артёма, без хрипов и обрывов'
       Type = 'semi'; DryRun = 'skip'
       Expected = 'да'
       Action = {
         param($Ctx)
         $w = $Ctx.Shared['E05wav']
         if (-not $w -or -not (Test-Path -LiteralPath $w)) { return (New-StepResult SKIP 'нет WAV из прогона кодера (E05-xtts-speak)') }
         Write-Host '    играет результат XTTS...' -ForegroundColor DarkCyan
         Play-Wav $w
         return (Ask-YesNo 'Голос похож на Артёма, без хрипов/зацикливаний/обрывов?')
       } },
    @{ Id = 'E05-host'; Title = 'С хостом: «Артём, расскажи о себе» — голос XTTS, первая фраза быстро и плавно'
       Type = 'manual'; DryRun = 'skip'
       Expected = 'голос Артёма, речь началась быстро, «стоп» её обрывает'
       Action = { param($Ctx) Ask-YesNo 'Голос Артёма (XTTS), речь началась быстро и идёт плавно; «стоп» ее обрывает?' } }
  )
}
