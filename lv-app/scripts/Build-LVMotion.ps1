[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'Runtime.ps1')
Use-LVRuntime $root
# Keep the Windows Shell relaunch command short even under deeply nested folders.
# This path is resolved relative to site-packages by the bundled Python runtime.
[IO.File]::WriteAllText((Join-Path $root 'runtime/python/Lib/site-packages/lv-motion.pth'), "../../../..`n")
$node = Join-Path $root 'runtime/node/node.exe'
$pnpm = Join-Path $root 'runtime/pnpm/node_modules/pnpm/bin/pnpm.cjs'
Push-Location (Join-Path $root 'frontend')
try {
    & $node $pnpm install --frozen-lockfile --prefer-offline --store-dir (Join-Path $root 'runtime/pnpm-store') --cache-dir (Join-Path $root 'runtime/pnpm-cache')
    if ($LASTEXITCODE) { throw "Installing frontend dependencies failed ($LASTEXITCODE)." }
    & $node $pnpm run build
    if ($LASTEXITCODE) { throw "Frontend build failed ($LASTEXITCODE)." }
} finally { Pop-Location }

