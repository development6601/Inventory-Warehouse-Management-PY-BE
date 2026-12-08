# Forward Stripe Test/sandbox webhooks to local API.
# Uses STRIPE_SECRET_KEY from .env (does not print the key).
# After start, copy the printed whsec_... into .env as STRIPE_WEBHOOK_SECRET and restart uvicorn.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$envFile = Join-Path $root ".env"
if (-not (Test-Path $envFile)) {
    Write-Error ".env not found at $envFile"
}

$secret = $null
Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*STRIPE_SECRET_KEY\s*=\s*(.+)\s*$') {
        $secret = $Matches[1].Trim().Trim('"').Trim("'")
    }
}
if (-not $secret) {
    Write-Error "STRIPE_SECRET_KEY missing in .env"
}

Write-Host "Starting stripe listen -> http://127.0.0.1:8000/api/v1/webhooks/stripe"
Write-Host "Keep this window open while testing payments."
Write-Host "Copy the whsec_ value into .env as STRIPE_WEBHOOK_SECRET, then restart uvicorn."

& stripe listen --api-key $secret --forward-to "localhost:8000/api/v1/webhooks/stripe"
