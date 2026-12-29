<#
.SYNOPSIS
    Регистрирует или удаляет ежедневную задачу AtlasDailyCollect в Планировщике задач Windows.
.EXAMPLE
    .\scripts\install_daily_task.ps1 -Time "10:00"
    .\scripts\install_daily_task.ps1 -Uninstall
#>

param(
    [string]$Time = "10:00",
    [string]$TaskName = "AtlasDailyCollect",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Output "Задача '$TaskName' удалена из Планировщика задач Windows."
    } else {
        Write-Output "Задача '$TaskName' не найдена."
    }
    exit 0
}

$ScriptPath = Join-Path $PSScriptRoot "daily_collect.ps1"
if (-not (Test-Path $ScriptPath)) {
    throw "Не найден скрипт $ScriptPath"
}

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ScriptPath`""

$Trigger = New-ScheduledTaskTrigger -Daily -At $Time

$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Ежедневный сбор и публикация ленты Atlas (refresh-known -> discover -> publish-feed)" `
    -Force | Out-Null

Write-Output "Задача '$TaskName' настроена: ежедневный запуск в $Time (с догоняющим запуском после сна)."
Write-Output "Логи будут сохраняться в data\daily_collect.log"
