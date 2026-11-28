# E06: Metro .vba → референсы XTTS. Автор логики: coder (parts\coder\E06-vba, скрипты не переписывались).
# Обновление: битые/не-Ogg файлы пишутся как WARN, не FAIL; exit 2 + набор 6–30 с = частичный успех (PASS набора).
# Игровые файлы: путь -MetroVoices / $env:VA_METRO_VOICES. Референсы: %LOCALAPPDATA%\VoiceAssistant\voices\artem (вне репо).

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
      Expected = '10 файлов созданы (или использованы готовые samples части кодера)'
      Action = {
        param($Ctx)
        $out = Join-Path $Ctx.RunDir 'e06-samples'
        $py = $Ctx.Python['voice']
        $model = Find-PiperModel $Ctx
        if ($py -and $model) {
            $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\make_synthetic_vba.py'), '--piper-model', $model, '--out', $out) -TimeoutSec 300 -Name 'e06-make-synthetic'
            if ($r.ExitCode -ne 0) { return (New-StepResult FAIL ('make_synthetic_vba.py exit ' + $r.ExitCode + ', см. ' + $r.LogPath)) }
        } else {
            $bundled = Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\samples'
            if (-not (Test-Path -LiteralPath $bundled)) { return (New-StepResult SKIP 'нет venv voice/Piper и нет samples в части кодера') }
            New-Item -ItemType Directory -Force -Path $out | Out-Null
            Copy-Item -Path (Join-Path $bundled '*.vba') -Destination $out -Force
        }
        $n = @(Get-ChildItem -LiteralPath $out -Filter '*.vba').Count
        $Ctx.Shared['E06samples'] = $out
        if ($n -eq 10) { return (New-StepResult PASS ('готово ' + $n + ' синтетических .vba') @{ files = $n }) }
        return (New-StepResult FAIL ('файлов ' + $n + ' вместо 10') @{ files = $n })
      }
    },
    @{
      Id = 'E06-02'; Title = 'e06_vba_to_refs.py на синтетике: хорошие берутся, битые/брак — WARN, набор 6–30 с'
      Type = 'auto'; DryRun = 'run'; TimeoutSec = 300
      Expected = 'exit 0 или 2 (частичный успех); refs:total = PASS; битые файлы — WARN, не FAIL; 5 клипов, 6–30 с'
      Action = {
        param($Ctx)
        $py = $Ctx.Python['voice']
        $in = $Ctx.Shared['E06samples']
        if (-not $py -or -not $in) { return (New-StepResult SKIP 'нет синтетики из E06-01 или venv voice') }
        $res = Join-Path $Ctx.RunDir 'e06-results'
        $ref = Join-Path $Ctx.RunDir 'e06-voice_ref'
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\e06_vba_to_refs.py'), '--input', $in, '--wav-out', (Join-Path $res 'wav'), '--ref-out', $ref, '--results', $res, '--allow-in-repo') -TimeoutSec 300 -Name 'e06-synth-refs'
        $doc = Read-CoderReport $res 'E06-vba'
        if ($null -eq $doc) { return (New-StepResult FAIL ('нет E06-vba.json, exit ' + $r.ExitCode + ' см. ' + $r.LogPath)) }
        $refsCheck = @($doc.checks | Where-Object { $_.id -eq 'refs:total' }) | Select-Object -First 1
        $okDecode = @($doc.checks | Where-Object { $_.id -like 'decode:*' -and $_.status -eq 'PASS' }).Count
        $warnDecode = @($doc.checks | Where-Object { $_.id -like 'decode:*' -and $_.status -eq 'WARN' }).Count
        $failDecode = @($doc.checks | Where-Object { $_.id -like 'decode:*' -and $_.status -eq 'FAIL' }).Count
        $dropped = @($doc.checks | Where-Object { $_.id -like 'quality:*' }).Count
        $m = @{ exit = $r.ExitCode; overall = [string]$doc.overall; decoded = $okDecode; decode_warn = $warnDecode; decode_fail = $failDecode; dropped_quality = $dropped }
        if ($refsCheck) { $m['ref_seconds'] = $refsCheck.seconds }
        # PARTIAL/PASS + exit 0/2 и годный набор = успех (больше не валим из-за намеренно битых файлов)
        $overall = [string]$doc.overall
        $okOverall = ($overall -in @('PASS', 'PARTIAL')) -or ($r.ExitCode -le 2 -and $refsCheck -and $refsCheck.status -eq 'PASS')
        if ($failDecode -gt 0) { return (New-StepResult FAIL ('декодирование всё ещё дало FAIL (ждали WARN): ' + $failDecode + ' файлов; overall=' + $overall) $m) }
        if (-not $okOverall) { return (New-StepResult FAIL ('overall=' + $overall + ', exit ' + $r.ExitCode + ', референсы не собраны') $m) }
        if ($r.ExitCode -gt 2) { return (New-StepResult FAIL ('exit ' + $r.ExitCode + ' (3 = плохие аргументы)') $m) }
        $clips = @(Get-ChildItem -LiteralPath $ref -Filter '*.wav' -ErrorAction SilentlyContinue).Count
        $m['ref_clips'] = $clips
        $verdict = 'частичный успех (exit 2, битые как WARN)'
        if ($r.ExitCode -eq 0) { $verdict = 'полный успех (exit 0)' }
        return (New-StepResult PASS ($verdict + ': ' + $clips + ' клипов, ' + $refsCheck.seconds + ' с; декодировано ' + $okDecode + ', предупреждений декодера ' + $warnDecode + ', отброшено по качеству ' + $dropped) $m)
      }
    },
    @{
      Id = 'E06-03'; Title = 'Ваши настоящие .vba (-MetroVoices): декодирование и референсы вне репозитория'
      Type = 'auto'; DryRun = 'skip'; TimeoutSec = 900
      Expected = 'exit 0 или 2; набор 6–30 с в %LOCALAPPDATA%\VoiceAssistant\voices\artem; в отчёт — только числа'
      Action = {
        param($Ctx)
        if (-not $Ctx.MetroVoices) { return (New-StepResult SKIP 'путь к вашим .vba не задан: -MetroVoices <папка> (файлы игры остаются у вас)') }
        if (-not (Test-Path -LiteralPath $Ctx.MetroVoices)) { return (New-StepResult FAIL ('папка не найдена: ' + $Ctx.MetroVoices)) }
        $py = $Ctx.Python['voice']
        if (-not $py) { return (New-StepResult SKIP 'нет venv voice') }
        $ref = Join-Path (Join-Path $Ctx.DataDir 'voices') 'artem'
        if (Test-InsideRepo $Ctx $ref) { return (New-StepResult FAIL ('референсы оказались бы внутри репозитория: ' + $ref)) }
        $res = Join-Path $Ctx.DataDir 'e06-results'
        $r = Invoke-Proc -File $py -Args @((Join-KitPath $Ctx.KitRoot 'parts\coder\E06-vba\e06_vba_to_refs.py'), '--input', $Ctx.MetroVoices, '--wav-out', (Join-Path $res 'wav'), '--ref-out', $ref, '--results', $res) -TimeoutSec 900 -Name 'e06-real'
        $doc = Read-CoderReport $res 'E06-vba'
        if ($null -eq $doc) { return (New-StepResult FAIL ('нет E06-vba.json, exit ' + $r.ExitCode)) }
        $refsCheck = @($doc.checks | Where-Object { $_.id -eq 'refs:total' }) | Select-Object -First 1
        $decOk = @($doc.checks | Where-Object { $_.id -like 'decode:*' -and $_.status -eq 'PASS' }).Count
        $decAll = @($doc.checks | Where-Object { $_.id -like 'decode:*' }).Count
        $m = @{ exit = $r.ExitCode; overall = [string]$doc.overall; files = $decAll; decoded = $decOk }
        if ($refsCheck) { $m['ref_seconds'] = $refsCheck.seconds }
        $Ctx.Shared['E06ref'] = $ref
        if ($r.ExitCode -le 2 -and $refsCheck -and $refsCheck.status -eq 'PASS') { return (New-StepResult PASS ('декодировано ' + $decOk + ' из ' + $decAll + ', референсы ' + $refsCheck.seconds + ' с → ' + $ref + ' (overall ' + $doc.overall + ')') $m) }
        return (New-StepResult FAIL ('exit ' + $r.ExitCode + ', overall=' + $doc.overall + ', референсы не собраны; подробности: ' + $res) $m)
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
