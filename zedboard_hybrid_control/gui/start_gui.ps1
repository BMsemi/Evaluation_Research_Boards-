param(
    [string]$Vivado = $env:SENSEEVAL_VIVADO,
    [string]$HardwareTarget = $env:SENSEEVAL_HW_TARGET,
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$packageRoot = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $packageRoot "customer_config.json"
$config = $null

if (Test-Path -LiteralPath $configPath) {
    $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
}

if (-not $Vivado) {
    $Vivado = if ($config -and $config.vivado) {
        $config.vivado
    } else {
        "C:/Xilinx/Vivado/2022.2/bin/vivado.bat"
    }
}
if (-not $HardwareTarget -and $config -and $config.jtag_target -notmatch "REPLACE") {
    $HardwareTarget = $config.jtag_target
}
if (-not (Test-Path -LiteralPath $Vivado)) {
    throw "Vivado was not found. Update customer_config.json or pass -Vivado."
}
if (-not $HardwareTarget) {
    throw "Set jtag_target in customer_config.json or pass -HardwareTarget."
}

$env:SENSEEVAL_TARGET = "zedboard"
$env:SENSEEVAL_VIVADO = $Vivado
$env:SENSEEVAL_HW_TARGET = $HardwareTarget
if ($config -and $config.hw_server_url) {
    $env:SENSEEVAL_HW_SERVER = $config.hw_server_url
}

New-Item -ItemType Directory -Force -Path (Join-Path $packageRoot "runs") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $packageRoot "evidence") | Out-Null

python (Join-Path $PSScriptRoot "server.py") --host 127.0.0.1 --port $Port
