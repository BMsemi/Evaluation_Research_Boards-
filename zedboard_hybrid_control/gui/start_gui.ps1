param(
    [string]$Vivado = $env:SENSEEVAL_VIVADO,
    [string]$HardwareTarget = $env:SENSEEVAL_HW_TARGET,
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$packageRoot = Split-Path -Parent $PSScriptRoot

if (-not $Vivado) {
    $Vivado = "C:/Xilinx/Vivado/2022.2/bin/vivado.bat"
}

$env:SENSEEVAL_TARGET = "zedboard"
$env:SENSEEVAL_VIVADO = $Vivado
if ($HardwareTarget) {
    $env:SENSEEVAL_HW_TARGET = $HardwareTarget
}

New-Item -ItemType Directory -Force -Path (Join-Path $packageRoot "runs") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $packageRoot "evidence") | Out-Null

python (Join-Path $PSScriptRoot "server.py") --host 127.0.0.1 --port $Port
