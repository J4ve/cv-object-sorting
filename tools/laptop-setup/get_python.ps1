<#
Puts Python 3.12.10 for 64-bit Windows into -Folder, unless a working one is there already.

It is the Python Software Foundation's own build, as published on nuget.org for computers without a
Python install. The download is checked against the SHA-256 below before anything in it runs.
Nothing outside -Folder changes: no registry entry, no PATH change, no Start menu entry, and no
administrator rights are needed. Deleting the folder removes it.

Exit codes: 0 ready, 2 this Windows cannot run it, 3 download failed, 4 download did not match,
5 unpacked Python does not run.
#>
param(
    [Parameter(Mandatory = $true)][string]$Folder,
    [string]$Url = 'https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg',
    # SHA-256 of python.3.12.10.nupkg. Its SHA-512 matches the one nuget.org's catalog lists for the
    # package, and the python.exe inside carries the Python Software Foundation's valid signature.
    [string]$Sha256 = '0EB85C2DFCCCCF1B17352DE4C397F69194035B7D37149EACC16F1147D93DE3B8'
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 downloads many times slower while it draws a progress bar.
$ProgressPreference = 'SilentlyContinue'

$Folder = [System.IO.Path]::GetFullPath($Folder)
$python = Join-Path $Folder 'python.exe'
$download = "$Folder.download"
$unpack = "$Folder.unpack"

function Get-PythonVersion {
    if (-not (Test-Path -LiteralPath $python)) { return $null }
    try { return (& $python -c "import sys, venv, ensurepip; print('%d.%d.%d' % sys.version_info[:3])" 2>$null) }
    catch { return $null }
}

if (-not [Environment]::Is64BitOperatingSystem) {
    Write-Host 'PROBLEM: This is 32-bit Windows. The robot loop needs 64-bit Windows 10 or 11.'
    exit 2
}
$arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
if ($arch -eq 'ARM64') {
    Write-Host 'NOTE: This laptop has an ARM processor. Windows runs the 64-bit Intel/AMD Python under'
    Write-Host '      emulation, which is slower. The setup has not been tried on an ARM laptop.'
}

$have = Get-PythonVersion
if ($have) {
    Write-Host "Python $have is already in $Folder"
    exit 0
}
if (Test-Path -LiteralPath $Folder) {
    Write-Host "Replacing $Folder, whose Python does not run"
    Remove-Item -LiteralPath $Folder -Recurse -Force
}

Write-Host "Downloading Python 3.12.10 (about 14 MB) from nuget.org"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Folder) | Out-Null
try {
    Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $download
}
catch {
    Remove-Item -LiteralPath $download -Force -ErrorAction SilentlyContinue
    Write-Host "PROBLEM: Python could not be downloaded from $Url"
    Write-Host "         $($_.Exception.Message)"
    Write-Host '         Check the Internet connection and run the setup again.'
    exit 3
}

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $download).Hash
if ($hash -ne $Sha256) {
    Remove-Item -LiteralPath $download -Force
    Write-Host 'PROBLEM: The downloaded Python is not the expected file, so it was deleted unopened.'
    Write-Host "         Expected SHA-256 $Sha256"
    Write-Host "         Got      SHA-256 $hash"
    exit 4
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path -LiteralPath $unpack) { Remove-Item -LiteralPath $unpack -Recurse -Force }
[System.IO.Compression.ZipFile]::ExtractToDirectory($download, $unpack)
Move-Item -LiteralPath (Join-Path $unpack 'tools') -Destination $Folder
Remove-Item -LiteralPath $unpack -Recurse -Force
Remove-Item -LiteralPath $download -Force

$have = Get-PythonVersion
if (-not $have) {
    Write-Host "PROBLEM: Python was unpacked into $Folder but does not run."
    exit 5
}
Write-Host "Python $have is ready in $Folder"
exit 0
