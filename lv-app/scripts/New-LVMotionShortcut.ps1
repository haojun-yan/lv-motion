[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'Runtime.ps1')
Use-LVRuntime $root
Push-Location $root
try {
    & (Join-Path $root 'runtime/python/python.exe') -m desktop.windows_shell
    if ($LASTEXITCODE) { throw "Could not create the LV Motion shortcut ($LASTEXITCODE)." }
} finally { Pop-Location }
