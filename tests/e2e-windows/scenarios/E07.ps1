# E07: взаимодействие модулей. Автор: integrator (parts\integrator\E07-modules, скрипт не переписывался).
# Обёртка мапит JSON 1:1 (E07.01 → E07-01). E07.08 у Стыковщика уже просит ввести в окне хоста «что сейчас играет?»
# (пауза музыки работает, только если модуль music уже запущен) — не переписывали.

function Get-E07Flags($Ctx) {
    $a = @()
    if ($Ctx.Opt['SkipMusic']) { $a += '-SkipMusic' }
    if ($Ctx.Opt['SkipIdleWait']) { $a += '-SkipIdleWait' }
    return $a
}

function Invoke-E07($Ctx) {
    return (Invoke-IntegratorScript -Ctx $Ctx -Name 'E07-modules' -RelPs1 'parts\integrator\E07-modules\E07-modules.ps1' -ExtraArgs (Get-E07Flags $Ctx) -TimeoutSec 2400)
}

function Get-E07Step($Ctx, [string]$Id) {
    $null = Invoke-E07 $Ctx
    return (Get-CachedPartStep $Ctx 'Part_E07-modules' $Id)
}

@{
  Id = 'E07'
  Title = 'Модули: health, ленивый старт и выгрузка по простою, падение модуля, музыка'
  Author = 'integrator'
  Fill = 'ready'
  DependsOn = @()
  Steps = @(
    @{ Id = 'E07-01'; Title = 'Health MCP каждого модуля (initialize → tools/list → health) + сверка с контрактом'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 600
       Expected = 'все модули из host\modules.json: health ok'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-01' } },
    @{ Id = 'E07-02'; Title = 'voice: models.preload → RAM → models.unload → RAM (через MCP, без хоста)'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 600
       Expected = 'после unload память возвращается (если модель заняла достаточно)'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-02' } },
    @{ Id = 'E07-03'; Title = 'Хост: модули не запущены в простое → поднимаются по требованию → выгружаются по idle'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 900
       Expected = 'в простое нет python-потомков; после запроса модули есть; после idle — снова нет. -SkipIdleWait не ждёт выгрузку'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-03' } },
    @{ Id = 'E07-04'; Title = 'Убитый модуль: хост жив, в логе crashed/state=Crashed'
       Type = 'semi'; DryRun = 'run'; TimeoutSec = 300
       Expected = 'после Stop-Process хост жив, в логе crashed и state=Crashed'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-04' } },
    @{ Id = 'E07-05'; Title = 'Убитый модуль: фраза о сбое и возврат в Idle'
       Type = 'manual'; DryRun = 'skip'
       Expected = 'фраза о недоступности, индикатор Idle, следующее сообщение получает ответ'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-05' } },
    @{ Id = 'E07-06'; Title = 'SMTC: сессии Windows и app id Dotify'
       Type = 'auto'; DryRun = 'run'
       Expected = 'в SMTC есть сессия с app id Dotify (подстрока dotify/dotyfi); id записан в отчёт'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-06' } },
    @{ Id = 'E07-07'; Title = 'music (MCP): now_playing → pause → paused → play → playing'
       Type = 'auto'; DryRun = 'run'; TimeoutSec = 180
       Expected = 'paused → playing (на Linux — stub; на Windows — играющий Dotify). Стыковщик сначала делает play, если плеер молчит'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-07' } },
    @{ Id = 'E07-08'; Title = 'Пауза музыки на время озвучки ответа (сначала «что сейчас играет?»)'
       Type = 'semi'; DryRun = 'run'
       Expected = 'при уже играющем Dotify: сначала вопрос «что сейчас играет?» поднимает music; затем во время озвучки playing → paused → playing; в логе нет music duck skipped'
       Action = { param($Ctx) Get-E07Step $Ctx 'E07-08' } }
  )
}
