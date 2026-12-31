# Keep the Grafana mirror in step with FUXA's DAQ store.
#
#     powershell -ExecutionPolicy Bypass -File .\start-mirror.ps1
#
# Rebuilds the mirror every 20 seconds from every DAQ file FUXA has written,
# live and archived, opening all of them READ-ONLY. Stop it and the dashboard
# freezes with the MIRROR AGE panel climbing -- which is the point: a board
# that cannot tell a dead collector from an idle machine is worse than none.

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
python (Join-Path $root 'daq_mirror.py') --interval 20
