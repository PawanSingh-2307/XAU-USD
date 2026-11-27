[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    $Python = '.\.venv\Scripts\python.exe'
    if (!(Test-Path -LiteralPath $Python)) { throw 'Run tools/windows_acceptance.ps1 and complete the host acceptance gates first.' }
    & $Python -c "from src.config_loader import config; import sys; sys.exit(0 if config.trading.mode == 'DEMO' and config.demo_trading_enabled else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'This launcher requires an explicitly enabled DEMO profile. It cannot enable trading.' }
    & $Python '.\run_all.py'
    if ($LASTEXITCODE -ne 0) { throw "Agent exited with status $LASTEXITCODE" }
} finally { Pop-Location }
