# Start Node-RED for the colour sorter.
#
# -u is not optional. Without it Node-RED loads ~/.node-red, which holds the
# Festo MPS 203 flow, and the first deploy here would overwrite that project.
#
#   dashboard   http://127.0.0.1:1880/ui
#   editor      http://127.0.0.1:1880/
#
# Loopback only, set in settings.js. Nothing here is authenticated.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

if (-not (Test-Path (Join-Path $here 'node_modules'))) {
    Write-Host 'node_modules missing - running npm install first' -ForegroundColor Yellow
    npm install
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

node-red -u $here -p 1880
