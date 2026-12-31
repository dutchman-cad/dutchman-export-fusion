param([Parameter(Mandatory)][string]$Version,
      [Parameter(Mandatory)][string]$Binary,
      [Parameter(Mandatory)][string]$Archive,
      [Parameter(Mandatory)][string]$Artwork,
      [Parameter(Mandatory)][string]$Output)
$ErrorActionPreference = 'Stop'
$compiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (!(Test-Path $compiler)) { throw 'The runner must provide Inno Setup 6; no unpinned download is allowed.' }
& $compiler /? | Select-Object -First 3
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead((Resolve-Path $Archive))
try {
    $bytes = ($zip.Entries | Where-Object { $_.FullName -match '/(DutchmanExport/|bin/)' } |
        Measure-Object -Property Length -Sum).Sum
} finally { $zip.Dispose() }
New-Item -ItemType Directory -Force $Output | Out-Null
$numeric = ($Version -split '[-+]')[0]
& $compiler "/DVersion=$Version" "/DNumericVersion=$numeric" "/DBinary=$((Resolve-Path $Binary).Path)" `
    "/DArtwork=$((Resolve-Path $Artwork).Path)" "/DOutput=$((Resolve-Path $Output).Path)" `
    "/DPayloadSize=$bytes" "/DInstalledKiB=$([int][Math]::Ceiling($bytes / 1024) + 1024)" `
    "$PSScriptRoot/windows.iss"
if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed.' }
