<#
.SYNOPSIS
    Ежедневный автоматический сбор данных Atlas (refresh-known -> discover -> publish-feed).
.DESCRIPTION
    Запускается вручную или через Планировщик задач Windows.
    Логи пишутся в data/daily_collect.log (папка data/ исключена из Git).
#>

param(
    [int]$PerProfile = 10,
    [string]$DbPath = "data\atlas.db"
)

$ErrorActionPreference = "Continue"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$DataDir = Join-Path $RepoRoot "data"
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

$LogFile = Join-Path $DataDir "daily_collect.log"
$UtcNow = (Get-Date).ToUniversalTime()
$UtcDate = $UtcNow.ToString("yyyy-MM-dd")
$UtcStamp = $UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")

function Write-Log {
    param([string]$Message)
    $Line = "[$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'))] $Message"
    Add-Content -Path $LogFile -Value $Line -Encoding UTF8
    Write-Output $Line
}

$env:PYTHONPATH = Join-Path $RepoRoot "src"

Write-Log "=== Старт ежедневного сбора Atlas (UTC день: $UtcDate) ==="

Write-Log "Шаг 1/3: обновление известных проектов (--refresh-known)"
$out1 = & python -B -m atlas --db $DbPath --refresh-known 2>&1
$code1 = $LASTEXITCODE
Write-Log "Шаг 1/3 завершён с кодом $code1"
if ($code1 -ne 0) {
    $out1 | ForEach-Object { Add-Content -Path $LogFile -Value "  $_" -Encoding UTF8 }
}

Write-Log "Шаг 2/3: поиск новых и растущих проектов (--discover --per-profile $PerProfile)"
$out2 = & python -B -m atlas --db $DbPath --discover --per-profile $PerProfile 2>&1
$code2 = $LASTEXITCODE
Write-Log "Шаг 2/3 завершён с кодом $code2"
if ($code2 -ne 0) {
    $out2 | ForEach-Object { Add-Content -Path $LogFile -Value "  $_" -Encoding UTF8 }
}

Write-Log "Шаг 3/3: фиксация дневного выпуска (--publish-feed $UtcDate)"
$out3 = & python -B -m atlas --db $DbPath --publish-feed $UtcDate 2>&1
$code3 = $LASTEXITCODE
Write-Log "Шаг 3/3 завершён с кодом $code3"
if ($code3 -ne 0) {
    $out3 | ForEach-Object { Add-Content -Path $LogFile -Value "  $_" -Encoding UTF8 }
}

Write-Log "=== Ежедневный сбор завершён (коды: refresh=$code1, discover=$code2, publish=$code3) ==="
