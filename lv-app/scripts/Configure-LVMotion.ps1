[CmdletBinding()]
param([string]$CondaPython)

$ErrorActionPreference = 'Stop'

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE) { throw "$Exe exited with code $LASTEXITCODE." }
}

function Get-LVVerifiedInput($Record, [string]$Directory) {
    if ([IO.Path]::GetFileName($Record.filename) -ne $Record.filename) {
        throw "Unexpected download file name: $($Record.filename)."
    }
    $algorithm = 'SHA512'
    $digest = $Record.PSObject.Properties['sha512']
    if ($Record.PSObject.Properties['sha256']) {
        $algorithm = 'SHA256'
        $digest = $Record.PSObject.Properties['sha256']
    }
    if (!$digest) { throw "No expected checksum for $($Record.filename)." }
    $target = Join-Path $Directory $Record.filename
    $partial = "$target.part"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Record.url -OutFile $partial
        if ((Get-FileHash -Algorithm $algorithm -LiteralPath $partial).Hash -ne $digest.Value) {
            throw "$algorithm checksum mismatch for $($Record.filename)."
        }
        Move-Item -LiteralPath $partial -Destination $target
    } finally {
        if (Test-Path -LiteralPath $partial -PathType Leaf) {
            Remove-Item -LiteralPath $partial
        }
    }
    return $target
}

function Assert-LVPlainDirectory([string]$Directory) {
    $item = Get-Item -LiteralPath $Directory -Force
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an ordinary directory at $Directory."
    }
}

function Remove-LVGeneratedDirectory([string]$Directory, [string]$Parent) {
    $expected = [IO.Path]::GetFullPath($Directory)
    if ((Split-Path -Parent $expected) -ne [IO.Path]::GetFullPath($Parent).TrimEnd('\') -or
        (Resolve-Path -LiteralPath $Directory).Path -ne $expected) {
        throw "Could not verify the location of $Directory."
    }
    Assert-LVPlainDirectory $Parent
    Assert-LVPlainDirectory $expected
    $pending = New-Object 'System.Collections.Generic.Stack[string]'
    $pending.Push($expected)
    while ($pending.Count) {
        foreach ($entry in [IO.Directory]::EnumerateFileSystemEntries($pending.Pop())) {
            $attributes = [IO.File]::GetAttributes($entry)
            if ($attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Setup left $expected in place because it contains a link: $entry"
            }
            if ($attributes -band [IO.FileAttributes]::Directory) { $pending.Push($entry) }
        }
    }
    Remove-Item -LiteralPath $expected -Recurse -Force
}

function Reset-LVOwnedPrefix([string]$Runtime, [string]$OwnershipFile, [string]$Owner = $Runtime) {
    $prefix = Join-Path $Runtime 'python'
    $owned = Test-Path -LiteralPath $OwnershipFile -PathType Leaf
    if ($owned -and ((Get-Item -LiteralPath $OwnershipFile -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an ordinary ownership marker at $OwnershipFile."
    }
    if (Test-Path -LiteralPath $prefix) {
        if (!$owned -or [IO.File]::ReadAllText($OwnershipFile) -ne $Owner) {
            throw "An unowned environment already uses $prefix. Move that folder aside yourself or configure a fresh checkout."
        }
        Remove-LVGeneratedDirectory $prefix $Runtime
    }
    [IO.File]::WriteAllText($OwnershipFile, $Owner)
}

function Find-LVCondaPython([string]$Requested) {
    if ($Requested) {
        if (!(Test-Path -LiteralPath $Requested -PathType Leaf)) {
            throw "Could not find the Miniforge base Python at $Requested."
        }
        return (Resolve-Path -LiteralPath $Requested).Path
    }
    $candidates = @()
    if ($env:CONDA_EXE) { $candidates += Join-Path (Split-Path (Split-Path $env:CONDA_EXE)) 'python.exe' }
    foreach ($dir in @((Join-Path $env:USERPROFILE 'miniforge3'), (Join-Path $env:LOCALAPPDATA 'miniforge3'))) {
        $candidates += Join-Path $dir 'python.exe'
    }
    $found = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (!$found) { throw 'Install Miniforge for Windows x64, then pass -CondaPython with its base python.exe path.' }
    return (Resolve-Path -LiteralPath $found).Path
}

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runtime = Join-Path $root 'runtime'
$deps = Join-Path $root 'dependencies'
$ownershipFile = Join-Path $runtime '.python-owner'
$completeFile = Join-Path $runtime '.configured'
$downloadLock = Join-Path $deps 'downloads-win-64.json'
$setupLock = $null
$temporaryCache = $null
$toolStage = $null
$mappedDrive = $null
$previousEnvironment = @{}
$environmentNames = 'CONDA_PKGS_DIRS','CONDA_REGISTER_ENVS','PATH','PIP_CONFIG_FILE',
    'PYTHONDONTWRITEBYTECODE','PYTHONNOUSERSITE','PYTHONPATH','PYTHONUTF8','TEMP','TMP'
foreach ($name in $environmentNames) { $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name) }

$phase = 'preparing the project runtime'
try {
    Assert-LVPlainDirectory $root
    if (!(Test-Path -LiteralPath $runtime)) { New-Item -ItemType Directory -Path $runtime | Out-Null }
    Assert-LVPlainDirectory $runtime
    $setupLockPath = Join-Path $runtime '.configure.lock'
    if ((Test-Path -LiteralPath $setupLockPath) -and
        ((Get-Item -LiteralPath $setupLockPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an ordinary setup lock file at $setupLockPath."
    }
    $setupLock = [IO.File]::Open($setupLockPath, 'OpenOrCreate', 'ReadWrite', 'None')

    . (Join-Path $PSScriptRoot 'Runtime.ps1')
    $downloads = Get-Content -LiteralPath $downloadLock -Raw | ConvertFrom-Json
    $phase = 'checking locally installed frontend tools'
    $hasAllFrontendTools = $true
    foreach ($tool in 'node','pnpm') {
        if (Test-Path -LiteralPath (Join-Path $runtime $tool)) {
            Assert-LVPlainDirectory (Join-Path $runtime $tool)
            Assert-LVFrontendTool $root $tool $downloads.$tool.version
        } else {
            $hasAllFrontendTools = $false
        }
    }

    $configurationFiles = @(
        'dependencies/conda-win-64.lock',
        'dependencies/requirements-win-64.lock',
        'dependencies/downloads-win-64.json',
        'dependencies/vendor/windows_compatibility.patch',
        'dependencies/keops-windows/build.py',
        'dependencies/keops-windows/binder.py',
        'frontend/pnpm-lock.yaml',
        'scripts/Build-Deformetrica.py',
        'scripts/Build-KeOps.ps1'
    )
    $fingerprint = ($configurationFiles | ForEach-Object {
        (Get-FileHash -LiteralPath (Join-Path $root $_) -Algorithm SHA256).Hash
    }) -join [Environment]::NewLine
    if (Test-Path -LiteralPath $completeFile -PathType Leaf) {
        if ((Get-Item -LiteralPath $completeFile -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Expected an ordinary installation marker at $completeFile."
        }
        if ($hasAllFrontendTools -and [IO.File]::ReadAllText($completeFile) -eq $fingerprint) {
            $phase = 'building the frontend with the existing installation'
            & (Join-Path $PSScriptRoot 'Build-LVMotion.ps1')
            $phase = 'checking the existing installation'
            try {
                & (Join-Path $PSScriptRoot 'Check-LVMotion.ps1')
            } catch {
                Remove-Item -LiteralPath $completeFile
                throw
            }
            $phase = 'creating the local shortcut'
            & (Join-Path $PSScriptRoot 'New-LVMotionShortcut.ps1')
            return
        }
    }

    $phase = 'checking build prerequisites'
    $CondaPython = Find-LVCondaPython $CondaPython
    Get-Command git.exe,tar.exe,subst.exe -ErrorAction Stop | Out-Null
    $tempParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
    $cacheName = 'lvm-' + [Guid]::NewGuid().ToString('N').Substring(0,12)
    $temporaryCache = (New-Item -ItemType Directory -Path (Join-Path $tempParent $cacheName)).FullName
    $env:TEMP = $temporaryCache
    $env:TMP = $temporaryCache
    $env:PIP_CONFIG_FILE = 'nul'

    $phase = 'verifying and downloading native build inputs'
    Write-Output 'Downloading Deformetrica, KeOps, LLVM-MinGW, and IPC Toolkit.'
    $deformetricaSource = Get-LVVerifiedInput $downloads.deformetricaSource $temporaryCache
    $keopsSource = Get-LVVerifiedInput $downloads.keopsSource $temporaryCache
    $toolchain = Get-LVVerifiedInput $downloads.keopsToolchain $temporaryCache
    $ipcWheel = Get-LVVerifiedInput $downloads.ipcToolkit $temporaryCache

    # Keep paths short when Conda and pip extract deeply nested wheel resources.
    $phase = 'preparing the project Python environment'
    $drive = [char[]](90..68) | ForEach-Object { "$($_):" } |
        Where-Object { !(Test-Path "$_\") -and !(Get-PSDrive -Name $_.Substring(0,1) -ErrorAction SilentlyContinue) } |
        Select-Object -First 1
    if (!$drive) { throw 'Setup needs a free drive letter to extract application dependencies.' }
    Invoke-Checked 'subst.exe' @($drive,$root)
    $mappedDrive = $drive
    $installRoot = "$drive\"
    $shortRuntime = Join-Path $installRoot 'runtime'
    $prefix = Join-Path $shortRuntime 'python'
    if (Test-Path -LiteralPath $completeFile) { Remove-Item -LiteralPath $completeFile }
    Reset-LVOwnedPrefix $shortRuntime $ownershipFile $runtime
    $env:CONDA_PKGS_DIRS = $temporaryCache
    $env:CONDA_REGISTER_ENVS = 'false'
    Write-Output 'Creating the project-local Conda environment.'
    Invoke-Checked $CondaPython @('-m','conda','create','--yes','--copy','--no-default-packages',
        '--prefix',$prefix,'--file',(Join-Path $deps 'conda-win-64.lock'))

    Use-LVRuntime $installRoot
    $python = Join-Path $prefix 'python.exe'
    $phase = 'installing the pinned Python packages'
    Invoke-Checked $python @('-m','pip','--isolated','install','--disable-pip-version-check','--no-cache-dir','--no-input',
        '--index-url','https://pypi.org/simple','--extra-index-url','https://download.pytorch.org/whl/cu128',
        '--requirement',(Join-Path $deps 'requirements-win-64.lock'))

    $phase = 'building the Deformetrica and KeOps wheels'
    Write-Output 'Building the two project-specific Windows wheels from source.'
    $wheelDirectory = (New-Item -ItemType Directory -Path (Join-Path $temporaryCache 'wheels')).FullName
    $keopsBuild = (New-Item -ItemType Directory -Path (Join-Path $temporaryCache 'keops')).FullName
    Invoke-Checked $python @('-I','-B',(Join-Path $PSScriptRoot 'Build-Deformetrica.py'),
        '--source-archive',$deformetricaSource,'--work-dir',$temporaryCache,'--output',$wheelDirectory)
    $keopsArguments = @{
        SourceArchive = $keopsSource
        ToolchainArchive = $toolchain
        BuildDirectory = $keopsBuild
        OutputDirectory = $wheelDirectory
    }
    & (Join-Path $PSScriptRoot 'Build-KeOps.ps1') @keopsArguments

    $phase = 'installing the locally built wheels and IPC Toolkit'
    $deformetricaWheel = Join-Path $wheelDirectory 'deformetrica-4.3.0+windows.3-py3-none-any.whl'
    $keopsWheel = Join-Path $wheelDirectory 'pykeops-2.3+lvwin.1-py3-none-win_amd64.whl'
    Invoke-Checked $python @('-m','pip','--isolated','install','--disable-pip-version-check','--no-cache-dir','--no-input',
        '--no-index','--no-deps',$deformetricaWheel,$keopsWheel,$ipcWheel)
    Invoke-Checked $python @('-m','pip','--isolated','check','--disable-pip-version-check')
    Invoke-Checked 'subst.exe' @($mappedDrive,'/D')
    $mappedDrive = $null

    $phase = 'preparing the pinned Node.js and pnpm tools'
    $toolStage = (New-Item -ItemType Directory -Path (Join-Path $runtime $cacheName)).FullName
    foreach ($tool in @(
        @{Name='node'; Entry='node.exe'; Requested=$downloads.node},
        @{Name='pnpm'; Entry='node_modules/pnpm/bin/pnpm.cjs'; Requested=$downloads.pnpm}
    )) {
        $target = Join-Path $runtime $tool.Name
        if (Test-Path -LiteralPath $target) {
            continue
        }
        $archive = Get-LVVerifiedInput $tool.Requested $temporaryCache
        if ($tool.Name -eq 'node') {
            Expand-Archive -LiteralPath $archive -DestinationPath $toolStage
            $builtTool = Join-Path $toolStage "node-v$($tool.Requested.version)-win-x64"
        } else {
            $builtTool = Join-Path $toolStage 'pnpm'
            $package = Join-Path $builtTool 'node_modules/pnpm'
            New-Item -ItemType Directory -Path $package | Out-Null
            Invoke-Checked 'tar.exe' @('-xzf',$archive,'--strip-components=1','-C',$package)
        }
        if (!(Test-Path -LiteralPath (Join-Path $builtTool $tool.Entry) -PathType Leaf)) {
            throw "Could not find $($tool.Name) at its expected path after extraction."
        }
        Assert-LVPlainDirectory $builtTool
        Move-Item -LiteralPath $builtTool -Destination $target
        Assert-LVFrontendTool $root $tool.Name $tool.Requested.version
    }

    $phase = 'building the frontend'
    $env:PATH = $previousEnvironment['PATH']
    & (Join-Path $PSScriptRoot 'Build-LVMotion.ps1')
    $phase = 'checking the installed application'
    & (Join-Path $PSScriptRoot 'Check-LVMotion.ps1')
    [IO.File]::WriteAllText($completeFile, $fingerprint)
    $phase = 'creating the local shortcut'
    & (Join-Path $PSScriptRoot 'New-LVMotionShortcut.ps1')
} catch {
    throw "LV Motion setup failed while $phase. $($_.Exception.Message) Resolve this error and rerun the same Configure-LVMotion.ps1 command."
} finally {
    foreach ($name in $environmentNames) { [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name]) }
    if ($mappedDrive) {
        & subst.exe $mappedDrive /D
        if ($LASTEXITCODE) { Write-Warning "Could not release the temporary drive $mappedDrive." }
    }
    foreach ($scratch in @($toolStage,$temporaryCache)) {
        if ($scratch -and (Test-Path -LiteralPath $scratch)) {
            $parent = if ($scratch -eq $toolStage) { $runtime } else { $tempParent }
            try {
                Remove-LVGeneratedDirectory $scratch $parent
            } catch {
                Write-Warning "Setup could not remove its temporary directory $scratch. $($_.Exception.Message)"
            }
        }
    }
    if ($setupLock) { $setupLock.Dispose() }
}
