# E01: установка и первый запуск. Автор: integrator (parts\integrator\E01-install, скрипт не переписывался).
# Обёртка: запускает E01-install.ps1 и мапит шаги JSON 1:1 (E01.01 → E01-01).
# -CleanInstall и setup.ps1 -Force по умолчанию ВЫКЛЮЧЕНЫ. -AgreeCpml передаётся только если его явно дали run_all.

function Get-E01Flags($Ctx) {
    $a = @()
    if ($Ctx.Opt['SkipCleanInstall'] -or $Ctx.DryRun) { $a += '-SkipCleanInstall' }
    # разрушительно: только явный флаг run_all -CleanInstall (и никогда в DryRun)
    if ($Ctx.Opt['CleanInstall'] -and -not $Ctx.DryRun) { $a += '-CleanInstall' }
    if ($Ctx.Opt['AgreeCpml']) { $a += '-AgreeCpml' }
    if ($Ctx.Opt['SkipXtts']) { $a += '-SkipXtts' }
    if ($Ctx.Opt['BuildInstaller']) { $a += '-BuildInstaller' }
    if ($Ctx.Opt['HostAliveSeconds']) { $a += @('-HostAliveSeconds', [string]$Ctx.Opt['HostAliveSeconds']) }
    return $a
}

function Invoke-E01($Ctx) {
    return (Invoke-IntegratorScript -Ctx $Ctx -Name 'E01-install' -RelPs1 'parts\integrator\E01-install\E01-install.ps1' -ExtraArgs (Get-E01Flags $Ctx) -TimeoutSec 5400)
}

function Get-E01Step($Ctx, [string]$Id) {
    $null = Invoke-E01 $Ctx
    return (Get-CachedPartStep $Ctx 'Part_E01-install' $Id)
}

@{
  Id = 'E01'
  Title = 'Установка (scripts\setup.ps1) и первый запуск хоста'
  Author = 'integrator'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{ Id = 'E01-01'; Title = 'Предусловия: Windows, драйвер NVIDIA >= 570, GPU 5060, место на диске, сеть, Python 3.11/.NET 8 (инфо)'
       Type = 'auto'; DryRun = 'run'
       Expected = 'драйвер >= 570 и в имени GPU есть «5060»; свободно >= 20 ГБ; Python 3.11 и .NET 8 могут отсутствовать (поставит setup.ps1)'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-01' } },
    @{ Id = 'E01-02'; Gate = $true; Title = 'Первый setup.ps1 (venv, torch cu128, модели, .env, хост)'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 5400
       Expected = 'rc=0; в итоговой таблице нет FAIL; venv всех модулей. -Force только при явном -CleanInstall'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-02' } },
    @{ Id = 'E01-03'; Title = 'Повторный setup.ps1 без -Force: идемпотентность'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 1800
       Expected = 'rc=0; быстрее первого; venv/модели/хост/.env не пересоздаются'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-03' } },
    @{ Id = 'E01-04'; Title = 'voice venv: torch 2.8.0+cu128, CUDA, RTX 5060 (sm_120), тензор на GPU'
       Type = 'auto'; DryRun = 'run'
       Expected = 'torch 2.8.0+cu128; cuda_available; capability 12.0; имя содержит 5060'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-04' } },
    @{ Id = 'E01-05'; Gate = $true; Title = 'Ассет трея tray.png на месте и вшит в сборку хоста'
       Type = 'auto'; DryRun = 'run'
       Expected = 'есть tray.png в исходниках хоста (иначе FileNotFoundException)'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-05' } },
    @{ Id = 'E01-06'; Gate = $true; Title = 'Запуск хоста: жив N секунд, RAM в простое < 200 МБ, лог хоста пишется'
       Type = 'auto'; DryRun = 'run'
       Expected = 'процесс жив; WorkingSet < 200 МБ без модулей'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-06' } },
    @{ Id = 'E01-07'; Title = 'Иконка в трее видна'
       Type = 'manual'; DryRun = 'skip'
       Expected = 'иконка в трее, подсказка, клик открывает окно'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-07' } },
    @{ Id = 'E01-08'; Title = 'Сборка Setup.exe (Inno Setup, по флагу -BuildInstaller)'
       Type = 'auto'; DryRun = 'run'
       Expected = 'ISCC.exe exit 0 и Setup.exe в выходе инсталлятора'
       Action = { param($Ctx) Get-E01Step $Ctx 'E01-08' } }
  )
}
