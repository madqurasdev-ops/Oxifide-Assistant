# E05: голос Артёма — XTTS-v2 на GPU (RTX 5060 Ti, CUDA 12.8) + запасной Piper.
# Автор: coder (папка coder\E05-xtts-gpu на момент сборки была ПУСТА — сценарий написан тестировщиком по docs\TTS.md и контракту voice.json).
# Референсы голоса (VA_VOICE_REF) — ваши, вне репозитория: из E06-03 или $env:VA_VOICE_REF.

$script:E05Phrase = 'Здравствуй, путник. Я Артём. Сейчас десять часов тридцать минут, и в туннелях пока тихо.'

function Get-E05Ref($Ctx) {
    if ($env:VA_VOICE_REF) { return $env:VA_VOICE_REF }
    if ($Ctx.Shared.ContainsKey('E06ref')) { return $Ctx.Shared['E06ref'] }
    $d = Join-Path (Join-Path $Ctx.DataDir 'voice_ref') 'artem'
    if (Test-Path -LiteralPath $d) { return $d }
    return $null
}

function Test-E05Branch($Ctx) {
    $f = Join-Path (Join-Path (Join-Path (Join-Path (Join-Path $Ctx.RepoRoot 'modules') 'voice') 'src') 'va_voice') 'tts_worker.py'
    return (Test-Path -LiteralPath $f)
}

@{
  Id = 'E05'
  Title = 'XTTS-v2 на GPU: клон голоса, скорость, VRAM, выгрузка, запасной Piper'
  Author = 'coder'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{
      Id = 'E05-01'; Title = 'Предпосылки: coqui-tts в venv voice, модель xtts_v2, референсы 6–30 с вне репозитория'
      Type = 'auto'; DryRun = 'skip'; Critical = $true; TimeoutSec = 120
      Expected = 'coqui-tts импортируется; <models>\xtts_v2 существует; референсов 6–30 с'
      Action = {
        param($Ctx)
        if (-not (Test-E05Branch $Ctx)) { return (New-StepResult SKIP 'в этой ветке нет tts_worker.py (core/voice-tts-xtts не влит)') }
        $py = $Ctx.Python['voice']
        if (-not $py) { return (New-StepResult FAIL 'нет venv voice') }
        $imp = Invoke-Proc -File $py -Args @('-c', 'import TTS, torch; print(TTS.__version__ if hasattr(TTS, "__version__") else "ok")') -TimeoutSec 120 -Name 'e05-01-import'
        if ($imp.ExitCode -ne 0) { return (New-StepResult FAIL ('coqui-tts/torch не импортируются в venv voice: ' + (($imp.Stderr -split "`n" | Where-Object { $_ } | Select-Object -Last 1)) + ' (setup.ps1 -WithXttsRuntime)')) }
        $md = Join-Path $Ctx.ModelsDir 'xtts_v2'
        if (-not (Test-Path -LiteralPath $md)) { return (New-StepResult FAIL ('нет модели XTTS: ' + $md + ' (modules\voice\scripts\fetch_voice_models.py --xtts, COQUI_TOS_AGREED=1)')) }
        $ref = Get-E05Ref $Ctx
        if (-not $ref) { return (New-StepResult FAIL 'нет референсов голоса: задайте $env:VA_VOICE_REF или прогоните E06-03 с -MetroVoices') }
        $ri = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'py\refs_info.py'), $ref) -TimeoutSec 60 -Name 'e05-01-refs'
        $o = Get-LastJsonLine $ri.Stdout
        if ($null -eq $o) { return (New-StepResult FAIL 'refs_info.py не вернул результат') }
        $m = @{ ref_files = $o.files; ref_seconds = $o.seconds }
        if ($o.seconds -lt 6 -or $o.seconds -gt 30) { return (New-StepResult FAIL ('референсов ' + $o.seconds + ' с (нужно 6–30)') $m) }
        $Ctx.Shared['E05ref'] = $ref
        return (New-StepResult PASS ('coqui-tts ok, модель на месте, референсов ' + $o.files + ' файл(ов), ' + $o.seconds + ' с') $m)
      }
    },
    @{
      Id = 'E05-02'; Title = 'XTTS: холодная загрузка и синтез фразы (4 предложения) → WAV; engine_active=xtts, device=cuda'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 900
      Expected = 'engine_active=xtts, backend.device=cuda, fallback=null; WAV ≥ 4 с; повторный синтез: RTF ≤ 1.0 (сек синтеза / сек звука); VRAM ≤ 6500 МиБ'
      Action = {
        param($Ctx)
        $ref = $Ctx.Shared['E05ref']
        if (-not $ref) { return (New-StepResult BLOCKED 'нет референсов (E05-01)') }
        $out1 = Join-Path $Ctx.RunDir 'e05-xtts-1.wav'
        $out2 = Join-Path $Ctx.RunDir 'e05-xtts-2.wav'
        $calls = @(
          @{ tool = 'models.preload'; args = @{ components = @('tts') }; timeout = 600 },
          @{ tool = 'speak.to_file'; args = @{ text = $script:E05Phrase; path = $out1 }; timeout = 600 },
          @{ tool = 'speak.to_file'; args = @{ text = $script:E05Phrase; path = $out2 }; timeout = 600 },
          @{ tool = 'models.status'; args = @{} }
        )
        $envx = @{ VA_TTS_ENGINE = 'xtts'; VA_VOICE_REF = $ref; COQUI_TOS_AGREED = '1' }
        $s = Invoke-McpSeq -Module voice -Calls $calls -Env $envx -TimeoutSec 900 -SampleVram -Name 'e05-02-xtts'
        if (-not $s.ok) { return (New-StepResult FAIL ([string]$s.error)) }
        $c = @($s.calls)
        foreach ($x in $c) { if (-not $x.ok) { return (New-StepResult FAIL ($x.tool + ': ' + (Hide-Secrets ([string]$x.error)))) } }
        $st = $c[3].result.tts
        $dur2 = [double]$c[2].result.duration_s
        $rtf = 99.0; if ($dur2 -gt 0) { $rtf = [math]::Round($c[2].seconds / $dur2, 2) }
        $vram = ($c | ForEach-Object { $_.vram_used_mib } | Where-Object { $_ } | Measure-Object -Maximum).Maximum
        $m = @{ engine_active = [string]$st.engine_active; device = [string]$st.backend.device; load_s = [string]$st.backend.load_s; cold_preload_s = $c[0].seconds
                synth1_s = $c[1].seconds; synth2_s = $c[2].seconds; audio_s = $dur2; rtf_warm = $rtf; vram_peak_mib = $vram }
        $Ctx.Shared['E05wav'] = $out2
        $fb = ''; if ($st.fallback) { $fb = ($st.fallback | ConvertTo-Json -Compress) }
        if ($st.engine_active -ne 'xtts') { return (New-StepResult FAIL ('активен ' + $st.engine_active + ' вместо xtts; fallback: ' + $fb) $m) }
        if ($st.backend.device -ne 'cuda') { return (New-StepResult FAIL ('XTTS на устройстве ' + $st.backend.device + ', нужно cuda (torch cu128 / драйвер ≥ 570?)') $m) }
        if ($dur2 -lt 4) { return (New-StepResult FAIL ('WAV всего ' + $dur2 + ' с — фраза обрезана?') $m) }
        if ($rtf -gt 1.0) { return (New-StepResult FAIL ('RTF ' + $rtf + ' > 1.0: синтез медленнее реального времени') $m) }
        if ($vram -and $vram -gt 6500) { return (New-StepResult FAIL ('VRAM ' + $vram + ' МиБ > 6500') $m) }
        return (New-StepResult PASS ('xtts/cuda, холодный старт ' + $c[0].seconds + ' с, RTF ' + $rtf + ', VRAM пик ' + $vram + ' МиБ') $m)
      }
    },
    @{
      Id = 'E05-03'; Title = 'Послушайте результат: голос похож на Артёма, нет хрипов, зацикливаний и обрывов'
      Type = 'semi'; DryRun = 'skip'
      Expected = 'да'
      Action = {
        param($Ctx)
        $w = $Ctx.Shared['E05wav']
        if (-not $w -or -not (Test-Path -LiteralPath $w)) { return (New-StepResult SKIP 'нет WAV из E05-02') }
        Write-Host '    играет результат XTTS...' -ForegroundColor DarkCyan
        Play-Wav $w
        return (Ask-YesNo 'Голос похож на Артёма, без хрипов/зацикливаний/обрывов? (файл: логи прогона, e05-xtts-2.wav)')
      }
    },
    @{
      Id = 'E05-04'; Title = 'Выгрузка: models.unload tts возвращает VRAM (воркер убит)'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 900
      Expected = 'после unload memory.used падает минимум на 80 % прироста от загрузки XTTS'
      Action = {
        param($Ctx)
        $ref = $Ctx.Shared['E05ref']
        if (-not $ref) { return (New-StepResult BLOCKED 'нет референсов (E05-01)') }
        if (-not (Get-Vram)) { return (New-StepResult SKIP 'nvidia-smi недоступен') }
        $calls = @(
          @{ tool = 'models.status'; args = @{} },
          @{ tool = 'models.preload'; args = @{ components = @('tts') }; timeout = 600 },
          @{ tool = 'models.unload'; args = @{ components = @('tts') } }
        )
        $s = Invoke-McpSeq -Module voice -Calls $calls -Env @{ VA_TTS_ENGINE = 'xtts'; VA_VOICE_REF = $ref; COQUI_TOS_AGREED = '1' } -TimeoutSec 900 -SampleVram -Name 'e05-04-unload'
        if (-not $s.ok) { return (New-StepResult FAIL ([string]$s.error)) }
        $c = @($s.calls)
        $before = $c[0].vram_used_mib; $loaded = $c[1].vram_used_mib; $after = $c[2].vram_used_mib
        $m = @{ vram_before = $before; vram_loaded = $loaded; vram_after_unload = $after }
        if (-not $before -or -not $loaded -or -not $after) { return (New-StepResult FAIL 'не удалось снять VRAM' $m) }
        $grow = $loaded - $before
        if ($grow -lt 500) { return (New-StepResult FAIL ('после загрузки VRAM почти не вырос (' + $grow + ' МиБ): XTTS не на GPU?') $m) }
        $freed = $loaded - $after
        if ($freed -ge (0.8 * $grow)) { return (New-StepResult PASS ('VRAM: ' + $before + ' → ' + $loaded + ' → ' + $after + ' МиБ') $m) }
        return (New-StepResult FAIL ('после unload освобождено ' + $freed + ' из ' + $grow + ' МиБ: ' + $before + ' → ' + $loaded + ' → ' + $after) $m)
      }
    },
    @{
      Id = 'E05-05'; Title = 'Фолбэк: нет/битый референс → говорит Piper (denis), без падения; причина видна в models.status'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
      Expected = 'engine_active=piper, fallback.code=no_reference (или xtts_*), WAV создан'
      Action = {
        param($Ctx)
        if (-not (Test-E05Branch $Ctx)) { return (New-StepResult SKIP 'в этой ветке нет tts_worker.py (core/voice-tts-xtts не влит)') }
        $bad = Join-Path $Ctx.RunDir 'no-such-reference-dir'
        $out = Join-Path $Ctx.RunDir 'e05-fallback.wav'
        $calls = @(
          @{ tool = 'speak.to_file'; args = @{ text = 'Проверка запасного голоса.'; path = $out }; timeout = 280 },
          @{ tool = 'models.status'; args = @{} }
        )
        $s = Invoke-McpSeq -Module voice -Calls $calls -Env @{ VA_TTS_ENGINE = 'xtts'; VA_VOICE_REF = $bad; VOICE_AUDIO_BACKEND = 'null' } -TimeoutSec 280 -Name 'e05-05-fallback'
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
        return (New-StepResult FAIL ('engine_active=' + $st.engine_active + ', fallback=' + $code + ' (ждали piper + причину)') $m)
      }
    },
    @{
      Id = 'E05-06'; Title = 'С хостом: «Артём, расскажи о себе» — голос XTTS, первая фраза звучит ≤ 3 с после ответа, без щелчков на стыках предложений'
      Type = 'manual'; DryRun = 'skip'
      Expected = 'да (стриминг по предложениям, speak.stop обрывает речь по кнопке/команде)'
      Action = { param($Ctx) Ask-YesNo 'Голос Артёма (XTTS), речь началась быстро и идёт плавно; «стоп» ее обрывает?' }
    }
  )
}
