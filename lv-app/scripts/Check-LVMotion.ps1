[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'Runtime.ps1')
Use-LVRuntime $root
Push-Location $root
try {
    foreach ($file in 'frontend/dist/index.html','resources/lv-motion.ico','runtime/python/Lib/site-packages/lv-motion.pth','runtime/node/node.exe','runtime/python/Library/bin/ffmpeg.exe','runtime/python/Library/bin/ffprobe.exe','runtime/pnpm/node_modules/pnpm/bin/pnpm.cjs') {
        if (-not (Test-Path -LiteralPath (Join-Path $root $file) -PathType Leaf)) { throw "Missing $file" }
    }
    $pins = Get-Content -LiteralPath (Join-Path $root 'dependencies/downloads-win-64.json') -Raw | ConvertFrom-Json
    Assert-LVFrontendTool $root 'node' $pins.node.version
    Assert-LVFrontendTool $root 'pnpm' $pins.pnpm.version
    Write-Output "Node.js $($pins.node.version), pnpm $($pins.pnpm.version)"
    & (Join-Path $root 'runtime/python/python.exe') -m desktop.check
    if ($LASTEXITCODE) { throw 'Desktop dependencies check failed.' }
} finally { Pop-Location }

