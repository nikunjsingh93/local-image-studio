# Builds the desktop app and puts everything it needs in one folder (by default Documents\Models\Local Image Studio):
#   Local Image Studio.exe     the window (Tauri, using Windows' WebView2)
#   studio\                    studio.py and assets; its settings.json and studio.log are written here too
#   webview\                   WebView2's cache, made on the first start
# The models stay where they are (Documents\Models, or "models" in studio\settings.json). Python is the installed
# Python 3.14 ARM64, or a copy in a `python` folder beside the program.
param([string]$Destination = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Models\Local Image Studio'))
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
Push-Location $here
try { cargo build --release; if ($LASTEXITCODE) { throw 'The build failed.' } } finally { Pop-Location }
if (Get-Process 'Local Image Studio' -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$Destination*" }) {
    throw 'Close Local Image Studio first.'
}
New-Item -ItemType Directory -Force (Join-Path $Destination 'studio\assets') | Out-Null
Copy-Item (Join-Path $here 'target\release\local-image-studio.exe') (Join-Path $Destination 'Local Image Studio.exe') -Force
Copy-Item (Join-Path $repo 'studio.py') (Join-Path $Destination 'studio') -Force
Copy-Item (Join-Path $repo 'assets\*') (Join-Path $Destination 'studio\assets') -Recurse -Force
Write-Output "Installed in $Destination"
