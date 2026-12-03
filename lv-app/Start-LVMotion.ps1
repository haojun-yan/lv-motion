[CmdletBinding()]
param([string]$DataRoot, [ValidateRange(0,65535)][int]$DebugPort = 0, [switch]$Headless)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts/Runtime.ps1')
Use-LVRuntime $PSScriptRoot
$arguments = @('-m', 'desktop')
if ($DataRoot) { $arguments += @('--data-root', [IO.Path]::GetFullPath($DataRoot)) }
if ($DebugPort) { $arguments += @('--debug-port', $DebugPort) }
if ($Headless) { $arguments += '--headless' }
Push-Location $PSScriptRoot
try {
    & (Join-Path $PSScriptRoot 'runtime/python/python.exe') @arguments
    exit $LASTEXITCODE
} finally { Pop-Location }
