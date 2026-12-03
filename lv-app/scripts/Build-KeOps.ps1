[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$SourceArchive,
    [Parameter(Mandatory)][string]$ToolchainArchive,
    [Parameter(Mandatory)][string]$BuildDirectory,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$deps = Join-Path $root 'dependencies'
# The archive is the llvm-mingw-20250305-ucrt-x86_64.zip release at
# https://github.com/mstorsjo/llvm-mingw/releases/tag/20250305 .
# The builder verifies both input archives before extraction.
$python = Join-Path $root 'runtime/python/python.exe'
& $python -I -B (Join-Path $deps 'keops-windows/build.py') `
    --upstream-zip $SourceArchive `
    --toolchain-zip $ToolchainArchive --work $BuildDirectory --output $OutputDirectory
if ($LASTEXITCODE) { throw "KeOps build exited with code $LASTEXITCODE." }
