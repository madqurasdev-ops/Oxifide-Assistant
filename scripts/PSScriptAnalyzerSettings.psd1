@{
    # Used for scripts/setup.ps1 and scripts/test_all.ps1:
    #   Invoke-ScriptAnalyzer -Path scripts/setup.ps1 -Settings scripts/PSScriptAnalyzerSettings.psd1
    Severity     = @('Error', 'Warning')
    ExcludeRules = @(
        'PSAvoidUsingWriteHost',                       # console installer: colored progress output is the point
        'PSUseShouldProcessForStateChangingFunctions'  # dry-run is handled by the script-level -DryRun/-WhatIf switch
    )
    Rules        = @{
        # The user runs it with the built-in Windows PowerShell 5.1.
        PSUseCompatibleSyntax   = @{ Enable = $true; TargetVersions = @('5.1', '7.4') }
        PSUseCompatibleCommands = @{ Enable = $true; TargetProfiles = @('win-48_x64_10.0.17763.0_5.1.17763.316_x64_4.0.30319.42000_framework') }
        PSUseCompatibleTypes    = @{ Enable = $true; TargetProfiles = @('win-48_x64_10.0.17763.0_5.1.17763.316_x64_4.0.30319.42000_framework') }
    }
}
