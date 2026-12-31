# Start Grafana for the colour sorter's analytics board.
#
#     powershell -ExecutionPolicy Bypass -File .\start-grafana.ps1
#
# Portable: nothing is installed, no service is registered, no admin rights
# are needed. Everything Grafana writes stays under this folder, so removing
# `grafana/` removes Grafana. The Node-RED runtime is untouched and keeps
# its own --userDir launch exactly as it is.
#
# Paths are passed here rather than written into grafana.ini, so the ini
# carries nothing machine-specific. The admin password is read from the
# environment if it is set and is never stored in this repository.

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$home_path = Join-Path $root 'dist\grafana-12.4.13'

if (-not (Test-Path $home_path)) {
    throw "Grafana is not unpacked at $home_path. See README.md -- the zip is not committed."
}

$env:GF_PATHS_CONFIG       = Join-Path $root 'grafana.ini'
$env:GF_PATHS_DATA         = Join-Path $root 'data'
$env:GF_PATHS_LOGS         = Join-Path $root 'data\logs'
$env:GF_PATHS_PLUGINS      = Join-Path $root 'plugins'
$env:GF_PATHS_PROVISIONING = Join-Path $root 'provisioning'
$env:GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH = Join-Path $root 'dashboards\colour-sorter-production-analytics.json'

Write-Host "Grafana   http://localhost:3000"
Write-Host "Dashboard http://localhost:3000/d/colour-sorter-analytics"
Write-Host "Data      $(Join-Path (Split-Path -Parent $root) 'nodered\data\colour_sorter.db')  (written by Node-RED)"

# --config, not GF_PATHS_CONFIG alone: the environment variable is honoured
# by the Docker image, not reliably by the binary, and a Grafana started
# without this flag ignores grafana.ini without saying so. It showed up as
# anonymous viewer access not taking effect while every other setting looked
# fine, because the rest of them happened to match Grafana's own defaults.
& (Join-Path $home_path 'bin\grafana.exe') server --homepath $home_path --config $env:GF_PATHS_CONFIG
