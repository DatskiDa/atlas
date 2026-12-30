param(
    [ValidateRange(1, 10)][int]$PerProfile = 10,
    [string]$ScheduledAt,
    [string]$DbPath = "data\atlas.db",
    [ValidateRange(1, 2147483647)][int]$RefreshLimit = 40
)

$ErrorActionPreference = "Stop"
if ($ScheduledAt -and (Get-Date -Format 'HH:mm') -lt $ScheduledAt) { exit 0 }
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $RepoRoot
New-Item -ItemType Directory -Path "data" -Force | Out-Null
$env:PYTHONPATH = Join-Path $RepoRoot "src"
$env:PYTHONUTF8 = "1"
# In Windows PowerShell redirected stderr can terminate a native pipeline under Stop.
$Python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$LaunchArgs = @("-B", "-m", "atlas.daily", "--db", $DbPath, "--per-profile", $PerProfile, "--refresh-limit", $RefreshLimit)
if (Test-Path -LiteralPath "data/use-pane-token") {
    $Pane = Join-Path $env:USERPROFILE ".pane\bin\runpane.cmd"
    if (!(Test-Path -LiteralPath $Pane)) { throw "Pane CLI unavailable" }
    $LaunchArgs = @("secrets", "exec", "--project", "atlas", "--only", "GITHUB_TOKEN", "--", $Python) + $LaunchArgs
    $Python = $Pane
}
$ErrorActionPreference = "Continue"
$LASTEXITCODE = 1
& $Python @LaunchArgs 2>&1 |
    ForEach-Object { $_.ToString() } | Add-Content -LiteralPath "data\daily_collect.log" -Encoding UTF8 -ErrorAction Stop
exit $LASTEXITCODE
