[CmdletBinding()]
param([switch]$ReadOnly, [string]$Symbol, [double]$MaxQuoteAge)
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    function Invoke-Checked ([string]$Exe, [string[]]$Arguments) {
        & $Exe @Arguments
        if ($LASTEXITCODE -ne 0) { throw "$Exe failed; exit $LASTEXITCODE" }
    }
    Invoke-Checked python @('-c', "import struct,sys; assert sys.platform=='win32' and sys.version_info[:3]==(3,11,9) and struct.calcsize('P')==8; print(sys.version)")
    if (!(Test-Path .venv)) { Invoke-Checked python @('-m','venv','.venv') }
    $Python = '.\.venv\Scripts\python.exe'
    Invoke-Checked $Python @('-c', "import struct,sys; assert sys.version_info[:3]==(3,11,9) and struct.calcsize('P')==8")
    Invoke-Checked $Python @('-m','pip','install','--only-binary=:all:','--require-hashes','-r','requirements-windows.lock')
    Invoke-Checked $Python @('-m','pip','check')
    Invoke-Checked $Python @('tools/offline_tests.py','-q','--tb=short')
    Push-Location (Join-Path $PSScriptRoot '..\dashboard\frontend')
    try {
        Invoke-Checked node @('-e', "if (process.versions.node.split('.')[0] !== '24') process.exit(1)")
        Invoke-Checked npm.cmd @('ci','--no-audit','--no-fund')
        Invoke-Checked npm.cmd @('run','build')
    } finally { Pop-Location }
    if ($ReadOnly) {
        if (!$Symbol -or $MaxQuoteAge -le 0) { throw 'Supply approved exact symbol and positive max quote age (seconds).' }
        Invoke-Checked $Python @('-m','tools.mt5_readonly','--symbol',$Symbol,'--max-age',$MaxQuoteAge.ToString([Globalization.CultureInfo]::InvariantCulture))
    }
} finally {
    Pop-Location
}
