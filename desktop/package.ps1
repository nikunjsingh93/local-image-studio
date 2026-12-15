# Builds the desktop app and puts everything it needs in one folder (by default Documents\Models\Local Image Studio):
#   Local Image Studio.exe     the window (Tauri, using Windows' WebView2)
#   studio\                    studio.py and assets; its settings.json and studio.log are written here too
#   engines\                   sd-cli.exe and a16.exe with their licenses (not in this repository: -Engines, or kept)
#   python\                    a private Python 3.14 ARM64 with the standard library (copied from -Python)
#   webview\                   WebView2's cache, made on the first start
# Models are not included: the app imports them (Settings, Import models). With -Zip it also writes a zip of the app,
# without settings, log or cache, for a release.
param(
    [string]$Destination = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Models\Local Image Studio'),
    [string]$Engines = '',
    [string]$Python = (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314-arm64'),
    [string]$Zip = ''
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
Push-Location $here
# Paths of the sources (this folder, the crates in ~\.cargo) go into the program's messages: write ~ for the user's folder.
$rustflags = $env:RUSTFLAGS
$env:RUSTFLAGS = "--remap-path-prefix=$env:USERPROFILE=~"
try { cargo build --release; if ($LASTEXITCODE) { throw 'The build failed.' } } finally { $env:RUSTFLAGS = $rustflags; Pop-Location }
if (Get-Process 'Local Image Studio' -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$Destination*" }) {
    throw 'Close Local Image Studio first.'
}
New-Item -ItemType Directory -Force (Join-Path $Destination 'studio\assets'), (Join-Path $Destination 'engines') | Out-Null
Copy-Item (Join-Path $here 'target\release\local-image-studio.exe') (Join-Path $Destination 'Local Image Studio.exe') -Force
Copy-Item (Join-Path $repo 'studio.py') (Join-Path $Destination 'studio') -Force
Copy-Item (Join-Path $repo 'assets\*') (Join-Path $Destination 'studio\assets') -Recurse -Force
Copy-Item (Join-Path $repo 'LICENSE') $Destination -Force -ErrorAction SilentlyContinue
if ($Engines) { Copy-Item (Join-Path $Engines '*') (Join-Path $Destination 'engines') -Force }
foreach ($name in 'sd-cli.exe', 'a16.exe') {
    if (-not (Test-Path (Join-Path $Destination "engines\$name"))) { Write-Warning "engines\$name is missing: pass -Engines <folder>." }
}
& (Join-Path $Python 'python.exe') -I (Join-Path $here 'bundle_python.py') $Python (Join-Path $Destination 'python')
if ($LASTEXITCODE) { throw 'Copying Python failed.' }
Write-Output "Installed in $Destination"
if ($Zip) {
    $stage = Join-Path ([IO.Path]::GetTempPath()) ('studio-zip-' + [guid]::NewGuid())
    $top = Join-Path $stage 'Local Image Studio'
    New-Item -ItemType Directory -Force $top | Out-Null
    foreach ($item in 'Local Image Studio.exe', 'LICENSE', 'studio', 'engines', 'python') {
        if (Test-Path (Join-Path $Destination $item)) { Copy-Item (Join-Path $Destination $item) $top -Recurse }
    }
    Remove-Item (Join-Path $top 'studio\settings.json'), (Join-Path $top 'studio\studio.log*') -Force -ErrorAction SilentlyContinue
    if (Test-Path $Zip) { Remove-Item $Zip }
    Compress-Archive -Path $top -DestinationPath $Zip -CompressionLevel Optimal
    Remove-Item $stage -Recurse -Force
    & (Join-Path $Python 'python.exe') -I (Join-Path $here 'check_zip.py') $Zip $env:USERPROFILE
    if ($LASTEXITCODE) { throw "The zip has paths with the user's folder in it (above): it is not fit to publish." }
    Write-Output ("Zip: $Zip ({0:N0} MB)" -f ((Get-Item $Zip).Length / 1MB))
}
