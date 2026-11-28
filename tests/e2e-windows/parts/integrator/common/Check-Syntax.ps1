<#
.SYNOPSIS
  Проверка .ps1 набора: разбор Parser::ParseFile + конструкции, которых нет в Windows PowerShell 5.1.
.DESCRIPTION
  Работает и в pwsh 7 (на Linux, как проверка до передачи), и в самом powershell.exe 5.1 на Windows.
  Что ловит:
   * ошибки разбора (Parser::ParseFile);
   * синтаксис PS 7: ?? ??= ?. ?[] тернарный ?:, цепочки && ||, `e / `u{} в строках;
   * параметры командлетов, которых нет в 5.1: ForEach-Object -Parallel, ConvertFrom-Json -AsHashtable/-Depth,
     ConvertTo-Json -AsArray, Join-Path с >2 позиционными аргументами, Get-Content -AsByteStream, -Encoding utf8BOM/utf8NoBOM,
     Invoke-WebRequest/RestMethod -SkipHttpErrorCheck/-SkipCertificateCheck, Sort-Object -Stable, Test-Json, Start-ThreadJob, Get-Error, Join-String;
   * переменные $IsWindows/$IsLinux/$IsMacOS/$IsCoreCLR/$PSStyle (в 5.1 их нет);
   * члены .NET Core, которых нет в .NET Framework: [Environment]::ProcessId, Path.GetRelativePath, Convert.ToHexString, Math.Clamp,
     ProcessStartInfo.ArgumentList;
   * #requires -Version 6+;
   * не-ASCII символы в файле без UTF-8 BOM (в 5.1 кириллица превратится в мусор).
  Код возврата: 0 - замечаний нет; 1 - есть.
.EXAMPLE
  pwsh -NoProfile -File common/Check-Syntax.ps1 -Path . -Recurse
#>
[CmdletBinding()]
param(
    [string[]]$Path = @('.'),
    [switch]$Recurse
)

$ErrorActionPreference = 'Stop'
$issues = New-Object System.Collections.ArrayList
$filesChecked = 0

function Add-Issue([string]$File, [int]$Line, [string]$Rule, [string]$Text) {
    [void]$issues.Add([pscustomobject]@{ File = $File; Line = $Line; Rule = $Rule; Text = $Text })
}

$badParams = @{
    'foreach-object'      = @('Parallel', 'ThrottleLimit')
    'convertfrom-json'    = @('AsHashtable', 'Depth', 'NoEnumerate')
    'convertto-json'      = @('AsArray', 'EnumsAsStrings')
    'get-content'         = @('AsByteStream')
    'set-content'         = @('AsByteStream')
    'invoke-webrequest'   = @('SkipHttpErrorCheck', 'SkipCertificateCheck', 'SkipHeaderValidation', 'Authentication', 'Resume')
    'invoke-restmethod'   = @('SkipHttpErrorCheck', 'SkipCertificateCheck', 'SkipHeaderValidation', 'Authentication', 'ResponseHeadersVariable')
    'sort-object'         = @('Stable')
    'split-path'          = @('LeafBase', 'Extension')
    'start-process'       = @('Environment')
    'get-date'            = @('AsUTC')
    'select-string'       = @('Raw')
    'remove-item'         = @()
    'join-path'           = @('AdditionalChildPath')
    'new-item'            = @()
}
$badCommands = @('test-json', 'start-threadjob', 'get-error', 'join-string', 'invoke-parallel', 'clean')
$badEncodings = @('utf8bom', 'utf8nobom', 'utf32', 'oem')   # utf8/ascii/unicode/default есть и в 5.1
$badVars = @('iswindows', 'islinux', 'ismacos', 'iscoreclr', 'psstyle', 'pscommandpath_core')
$badStatic = @(
    @{ Type = 'environment'; Member = 'processid' },
    @{ Type = 'path'; Member = 'getrelativepath' },
    @{ Type = 'convert'; Member = 'tohexstring' },
    @{ Type = 'math'; Member = 'clamp' },
    @{ Type = 'runtimeinformation'; Member = 'isosplatform' }
)

$files = New-Object System.Collections.ArrayList
foreach ($p in $Path) {
    $item = Get-Item -LiteralPath $p
    if ($item.PSIsContainer) {
        $gc = @{ LiteralPath = $item.FullName; File = $true }
        if ($Recurse) { $gc['Recurse'] = $true }
        foreach ($f in (Get-ChildItem @gc | Where-Object { $_.Extension -in @('.ps1', '.psm1', '.psd1') })) { [void]$files.Add($f.FullName) }
    }
    else { [void]$files.Add($item.FullName) }
}

foreach ($file in $files) {
    $filesChecked++
    $rel = $file
    $bytes = [IO.File]::ReadAllBytes($file)
    $hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    $nonAscii = $false
    foreach ($b in $bytes) { if ($b -gt 127) { $nonAscii = $true; break } }
    if ($nonAscii -and -not $hasBom) { Add-Issue $rel 1 'no-bom' 'есть не-ASCII символы, но нет UTF-8 BOM: Windows PowerShell 5.1 прочитает файл как ANSI' }

    $tokens = $null
    $errs = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errs)
    foreach ($e in $errs) { Add-Issue $rel $e.Extent.StartLineNumber 'parse-error' $e.Message }
    if (-not $ast) { continue }

    foreach ($t in $tokens) {
        $k = [string]$t.Kind
        if ($k -in @('QuestionQuestion', 'QuestionQuestionEquals', 'QuestionDot', 'QuestionLBracket', 'QuestionMark', 'AndAnd', 'OrOr')) {
            Add-Issue $rel $t.Extent.StartLineNumber 'ps7-syntax' ('токен {0} ({1}) - нет в 5.1' -f $k, $t.Text)
        }
        if ($k -in @('StringExpandable', 'HereStringExpandable')) {
            if ($t.Text -match '`e|`u\{') { Add-Issue $rel $t.Extent.StartLineNumber 'ps7-escape' 'escape `e / `u{} в строке - только PS 6+' }
        }
    }

    $nodes = $ast.FindAll({ param($n) $true }, $true)
    foreach ($n in $nodes) {
        $tn = $n.GetType().Name
        $line = $n.Extent.StartLineNumber
        if ($tn -in @('TernaryExpressionAst', 'PipelineChainAst', 'NullConditionalMemberAccessAst', 'NullConditionalIndexExpressionAst')) {
            Add-Issue $rel $line 'ps7-syntax' ('конструкция {0} - нет в 5.1' -f $tn)
        }
        if ($tn -eq 'VariableExpressionAst') {
            $vn = $n.VariablePath.UserPath.ToLowerInvariant()
            if ($badVars -contains $vn) { Add-Issue $rel $line 'ps7-variable' ('переменная ${0} отсутствует в 5.1 (используйте [Environment]::OSVersion.Platform)' -f $n.VariablePath.UserPath) }
        }
        if ($tn -eq 'CommandAst') {
            $name = $n.GetCommandName()
            if (-not $name) { continue }
            $lname = $name.ToLowerInvariant()
            if ($badCommands -contains $lname) { Add-Issue $rel $line 'ps7-command' ('команда {0} отсутствует в 5.1' -f $name) }
            $positional = 0
            $els = @($n.CommandElements)
            for ($i = 1; $i -lt $els.Count; $i++) {
                $el = $els[$i]
                if ($el.GetType().Name -eq 'CommandParameterAst') {
                    $pn = $el.ParameterName
                    if ($badParams.ContainsKey($lname)) {
                        foreach ($bp in $badParams[$lname]) { if ($pn -eq $bp) { Add-Issue $rel $line 'ps7-parameter' ('{0} -{1} отсутствует в 5.1' -f $name, $pn) } }
                    }
                    if ($pn -eq 'Encoding' -and ($lname -in @('out-file', 'set-content', 'add-content', 'get-content', 'export-csv', 'import-csv', 'tee-object'))) {
                        if ($i + 1 -lt $els.Count -and $els[$i + 1].GetType().Name -eq 'StringConstantExpressionAst') {
                            $ev = $els[$i + 1].Value.ToLowerInvariant()
                            if ($badEncodings -contains $ev) { Add-Issue $rel $line 'ps7-parameter' ('-Encoding {0}: такого значения нет в 5.1' -f $els[$i + 1].Value) }
                        }
                    }
                    if ($el.Argument) { $i += 0 }
                }
                else {
                    $prev = $els[$i - 1]
                    $afterParam = ($prev.GetType().Name -eq 'CommandParameterAst' -and -not $prev.Argument)
                    if (-not $afterParam) { $positional++ }
                }
            }
            if ($lname -eq 'join-path' -and $positional -gt 2) { Add-Issue $rel $line 'ps7-parameter' 'Join-Path с более чем 2 позиционными аргументами (в 5.1 - ошибка); используйте [IO.Path]::Combine' }
        }
        if ($tn -eq 'InvokeMemberExpressionAst' -or $tn -eq 'MemberExpressionAst') {
            $mname = ''
            if ($n.Member -is [System.Management.Automation.Language.StringConstantExpressionAst]) { $mname = $n.Member.Value.ToLowerInvariant() }
            if ($mname -eq 'argumentlist') { Add-Issue $rel $line 'net-core-member' 'ProcessStartInfo.ArgumentList есть только в .NET Core; в 5.1 используйте строку Arguments' }
            if ($n.Static -and $n.Expression -is [System.Management.Automation.Language.TypeExpressionAst]) {
                $tname = $n.Expression.TypeName.Name.ToLowerInvariant()
                $tname = $tname.Split('.')[$tname.Split('.').Count - 1]
                foreach ($bs in $badStatic) {
                    if ($tname -eq $bs.Type -and $mname -eq $bs.Member) { Add-Issue $rel $line 'net-core-member' ('[{0}]::{1} есть только в .NET Core' -f $n.Expression.TypeName.Name, $n.Member.Value) }
                }
            }
        }
    }
    if ($ast.ScriptRequirements -and $ast.ScriptRequirements.RequiredPSVersion -and $ast.ScriptRequirements.RequiredPSVersion.Major -ge 6) {
        Add-Issue $rel 1 'requires' ('#requires -Version {0}' -f $ast.ScriptRequirements.RequiredPSVersion)
    }
}

Write-Host ('PowerShell {0}; проверено файлов: {1}' -f $PSVersionTable.PSVersion, $filesChecked)
if ($issues.Count -eq 0) {
    Write-Host 'Замечаний нет (разбор Parser::ParseFile чистый, конструкций вне 5.1 не найдено).' -ForegroundColor Green
    exit 0
}
$issues | Sort-Object File, Line | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host
Write-Host ('Замечаний: {0}' -f $issues.Count) -ForegroundColor Red
exit 1
