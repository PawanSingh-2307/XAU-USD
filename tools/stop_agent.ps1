[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    # Acknowledgement means shutdown was requested. Reconcile before restarting.
    $Script = @'
from src.config_loader import config
import httpx
with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as client:
    result = client.post(f"http://127.0.0.1:{config.dashboard.port}/api/control/shutdown",
                         headers={"Authorization": "Bearer " + config.dashboard.secret_key})
    result.raise_for_status()
    if result.json().get("ok") is not True:
        raise SystemExit("Shutdown request was not acknowledged")
print("Shutdown requested. Verify the agent exited and reconcile broker state.")
'@
    & '.\.venv\Scripts\python.exe' -c $Script
    if ($LASTEXITCODE -ne 0) { throw 'Shutdown not confirmed; inspect the local agent console.' }
} finally { Pop-Location }
