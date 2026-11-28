# E06: Metro .vba (Ogg Vorbis) → WAV → референсы голоса Артёма для XTTS (VA_VOICE_REF).
# Автор логики: coder (parts\coder\E06-vba\*.py, не менялись). Адаптер под формат набора: tester.
# Игровые файлы: НИКОГДА не в git/набор. Для шага на настоящих файлах путь задаёт MadQura (-MetroVoices или $env:VA_METRO_VOICES).

function Find-PiperModel($Ctx) {
    $dirs = @($Ctx.ModelsDir, (Join-Path $Ctx.ModelsDir 'piper'), (Join-Path $Ctx.DataDir 'models'))
    if ($env:VA_PIPER_MODELS) { $dirs = @($env:VA_PIPER_MODELS) + $dirs }
    foreach ($d in $dirs) {
        if ($d -and (Test-Path -LiteralPath $d)) {
            foreach ($n in @('ru_RU-dmitri-medium.onnx', 'ru_RU-denis-medium.onnx', 'ru_RU-irina-medium.onnx')) {
                $f = Get-ChildItem -LiteralPath $d -Filter $n -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($f) { return $f.FullName }
            }
        }
    }
    return $null
}

function Test-InsideRepo($Ctx, [string]$Path) {
    $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $repo = [System.IO.Path]::GetFullPath($Ctx.RepoRoot).TrimEnd('\', '/')
    return $full.StartsWith($repo + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)
}

@{
  Id = 'E06'
  Title = '.vba → WAV → референсы XTTS (синтетика и ваши настоящие файлы)'
  Author = 'coder'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{
      Id = 'E06-01'; Title = 'Синтетические .vba (Piper → Ogg Vorbis): 4 хороших, длинный, клиппинг, тихий, короткий, битый, не-Ogg'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
      Expected = '10 файлов созданы'
      Action = {
        param($Ctx)
        $py = $Ctx.Python['voice']
        if (-not $py) { return (New-StepResult SKIP 'нет venv voice (нужны piper-tts, numpy, soundfile)') }
        $model = Find-PiperModel $Ctx
        if (-not $model) { return (New-StepResult SKIP 'нет голоса Piper ru_RU-*-medium.onnx (папка моделей; задайте $env:VA_PIPER_MODELS)') }
        $out = Join-Path $Ctx.RunDir 'e06-samples'
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\make_synthetic_vba.py'), '--piper-model', $model, '--out', $out) -TimeoutSec 300 -Name 'e06-make-synthetic'
        if ($r.ExitCode -ne 0) { return (New-StepResult FAIL ('make_synthetic_vba.py exit ' + $r.ExitCode + ': ' + (($r.Stderr -split "`n" | Select-Object -Last 2) -join ' ') + ' см. ' + $r.LogPath)) }
        $n = @(Get-ChildItem -LiteralPath $out -Filter '*.vba').Count
        $Ctx.Shared['E06samples'] = $out
        if ($n -eq 10) { return (New-StepResult PASS ('создано ' + $n + ' синтетических .vba') @{ files = $n }) }
        return (New-StepResult FAIL ('создано ' + $n + ' файлов вместо 10') @{ files = $n })
      }
    },
    @{
      Id = 'E06-02'; Title = 'e06_vba_to_refs.py на синтетике: хорошие берутся, битые/клиппинг/тихие/короткие отбрасываются с понятной причиной'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
      Expected = 'exit 2 (часть файлов битая — так задумано), набор референсов 5 клипов, 6–30 с; 2 ошибки декодера (broken, not_ogg), 3 отброшено по качеству'
      Action = {
        param($Ctx)
        $py = $Ctx.Python['voice']
        $in = $Ctx.Shared['E06samples']
        if (-not $py -or -not $in) { return (New-StepResult SKIP 'нет синтетики из E06-01') }
        $res = Join-Path $Ctx.RunDir 'e06-results'
        $ref = Join-Path $Ctx.RunDir 'e06-voice_ref'
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\e06_vba_to_refs.py'), '--input', $in, '--wav-out', (Join-Path $res 'wav'), '--ref-out', $ref, '--results', $res) -TimeoutSec 300 -Name 'e06-synth-refs'
        $jf = Join-Path $res 'E06-vba.json'
        if (-not (Test-Path -LiteralPath $jf)) { return (New-StepResult FAIL ('нет E06-vba.json, exit ' + $r.ExitCode + ' см. ' + $r.LogPath)) }
        $j = (Get-KitText $jf) | ConvertFrom-Json
        $sum = $j.summary
        $refsCheck = @($j.checks | Where-Object { $_.id -eq 'refs:total' }) | Select-Object -First 1
        $m = @{ exit = $r.ExitCode; pass = $sum.PASS; fail = $sum.FAIL; warn = $sum.WARN }
        $okDecode = @($j.checks | Where-Object { $_.id -like 'decode:*' -and $_.status -eq 'PASS' }).Count
        $badDecode = @($j.checks | Where-Object { $_.id -like 'decode:*' -and $_.status -eq 'FAIL' }).Count
        $dropped = @($j.checks | Where-Object { $_.id -like 'quality:*' }).Count
        $m['decoded'] = $okDecode; $m['decode_errors'] = $badDecode; $m['dropped_quality'] = $dropped
        if ($r.ExitCode -ne 2) { return (New-StepResult FAIL ('exit ' + $r.ExitCode + ' вместо 2 (часть файлов должна быть признана битой)') $m) }
        if (-not $refsCheck -or $refsCheck.status -ne 'PASS') { return (New-StepResult FAIL 'набор референсов не собран' $m) }
        if ($okDecode -ne 8 -or $badDecode -ne 2 -or $dropped -ne 3) { return (New-StepResult FAIL ('декодировано ' + $okDecode + ' (ждали 8), ошибок ' + $badDecode + ' (ждали 2), отброшено по качеству ' + $dropped + ' (ждали 3)') $m) }
        $m['ref_seconds'] = $refsCheck.seconds
        $clips = @(Get-ChildItem -LiteralPath $ref -Filter '*.wav' -ErrorAction SilentlyContinue).Count
        $m['ref_clips'] = $clips
        return (New-StepResult PASS ('референсы: ' + $clips + ' клипов, ' + $refsCheck.seconds + ' с; битые и плохие отсеяны с причиной') $m)
      }
    },
    @{
      Id = 'E06-03'; Title = 'Ваши настоящие .vba (-MetroVoices): декодирование и референсы вне репозитория'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 900
      Expected = 'exit 0 или 2; набор референсов 6–30 с в %LOCALAPPDATA%\VoiceAssistant\voice_ref\artem (вне репо); в отчёт попадают только числа'
      Action = {
        param($Ctx)
        if (-not $Ctx.MetroVoices) { return (New-StepResult SKIP 'путь к вашим .vba не задан: -MetroVoices <папка> (файлы игры остаются у вас)') }
        if (-not (Test-Path -LiteralPath $Ctx.MetroVoices)) { return (New-StepResult FAIL ('папка не найдена: ' + $Ctx.MetroVoices)) }
        $py = $Ctx.Python['voice']
        if (-not $py) { return (New-StepResult SKIP 'нет venv voice') }
        $ref = Join-Path (Join-Path $Ctx.DataDir 'voice_ref') 'artem'
        if (Test-InsideRepo $Ctx $ref) { return (New-StepResult FAIL ('референсы оказались бы внутри репозитория: ' + $ref)) }
        $res = Join-Path $Ctx.DataDir 'e06-results'
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\e06_vba_to_refs.py'), '--input', $Ctx.MetroVoices, '--wav-out', (Join-Path $res 'wav'), '--ref-out', $ref, '--results', $res) -TimeoutSec 900 -Name 'e06-real'
        $jf = Join-Path $res 'E06-vba.json'
        if (-not (Test-Path -LiteralPath $jf)) { return (New-StepResult FAIL ('нет E06-vba.json, exit ' + $r.ExitCode)) }
        $j = (Get-KitText $jf) | ConvertFrom-Json
        $refsCheck = @($j.checks | Where-Object { $_.id -eq 'refs:total' }) | Select-Object -First 1
        $dec = @($j.checks | Where-Object { $_.id -like 'decode:*' })
        $m = @{ exit = $r.ExitCode; files = $dec.Count; decoded = @($dec | Where-Object { $_.status -eq 'PASS' }).Count }
        if ($refsCheck) { $m['ref_seconds'] = $refsCheck.seconds }
        $Ctx.Shared['E06ref'] = $ref
        if ($r.ExitCode -le 2 -and $refsCheck -and $refsCheck.status -eq 'PASS') { return (New-StepResult PASS ('декодировано ' + $m.decoded + ' из ' + $m.files + ', референсы ' + $refsCheck.seconds + ' с → ' + $ref) $m) }
        return (New-StepResult FAIL ('exit ' + $r.ExitCode + ', референсы не собраны; подробности: ' + $res) $m)
      }
    },
    @{
      Id = 'E06-04'; Title = 'Послушайте 1–2 клипа референса: один говорящий, без музыки/эха/выстрелов'
      Type = 'semi'; DryRun = 'skip'
      Expected = 'голос чистый, это Артём'
      Action = {
        param($Ctx)
        $ref = $Ctx.Shared['E06ref']
        if (-not $ref -or -not (Test-Path -LiteralPath $ref)) { return (New-StepResult SKIP 'нет референсов с настоящих файлов (E06-03)') }
        $clips = @(Get-ChildItem -LiteralPath $ref -Filter '*.wav' | Select-Object -First 2)
        foreach ($c in $clips) { Write-Host ('    играет ' + $c.Name) -ForegroundColor DarkCyan; Play-Wav $c.FullName }
        return (Ask-YesNo 'Клипы чистые (один голос Артёма, без музыки/эха/выстрелов)?')
      }
    }
  )
}
