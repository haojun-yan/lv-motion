function Use-LVRuntime([string]$Root) {
    $pythonDir = Join-Path $Root 'runtime/python'
    if (-not (Test-Path -LiteralPath (Join-Path $pythonDir 'python.exe'))) {
        throw 'The LV Motion Python environment is missing. Run Configure-LVMotion.ps1 first.'
    }
    $env:PATH = ((Join-Path $pythonDir 'Library/bin'), $pythonDir, (Join-Path $pythonDir 'Scripts'), (Join-Path $Root 'runtime/node'), $env:PATH) -join ';'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONPATH = $Root
    $env:PYTHONUTF8 = '1'
}

function Assert-LVFrontendTool([string]$Root, [string]$Name, [string]$Version) {
    $folder = Join-Path $Root "runtime/$Name"
    $recovery = "Move $folder aside and rerun Configure-LVMotion.ps1."
    if ($Name -eq 'node') {
        $entry = Join-Path $folder 'node.exe'
        if (!(Test-Path -LiteralPath $entry -PathType Leaf)) { throw "Missing $entry. $recovery" }
        $reported = & $entry --version
        if ($LASTEXITCODE) { throw "Node version check failed with exit code $LASTEXITCODE. $recovery" }
        $actual = ($reported -join ' ').TrimStart('v')
    } else {
        $entry = Join-Path $folder 'node_modules/pnpm/bin/pnpm.cjs'
        if (!(Test-Path -LiteralPath $entry -PathType Leaf)) { throw "Missing $entry. $recovery" }
        $metadata = Join-Path $folder 'node_modules/pnpm/package.json'
        try {
            $package = Get-Content -LiteralPath $metadata -Raw | ConvertFrom-Json
        } catch {
            throw "Cannot read pnpm version from $metadata. $($_.Exception.Message) $recovery"
        }
        $actual = $package.version
    }
    if ($actual -cne $Version) {
        throw "Expected $Name $Version, found '$actual'. $recovery"
    }
}
