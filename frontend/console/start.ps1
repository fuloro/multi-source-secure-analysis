param([string]$Distro = 'Ubuntu-22.04')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path 'node_modules/.bin/esbuild.cmd')) {
        & npm.cmd ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
    }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
    Set-Location ../..
    & wsl.exe -d $Distro -- bash frontend/console/start.sh
    if ($LASTEXITCODE -ne 0) { throw "Console exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
}
