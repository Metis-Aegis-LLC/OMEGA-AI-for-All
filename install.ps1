# Omega Lab installer for Windows. No admin rights; installs for you only (in %LOCALAPPDATA%\Programs\Omega Lab);
# nothing starts by itself. In PowerShell:
#
#   irm https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.ps1 | iex
#
# It downloads the latest release's installer from GitHub, checks it against the release's SHA256SUMS.txt,
# and runs it silently. Downloaded this way the installer isn't flagged as "from the internet", so Windows
# doesn't stop it with a SmartScreen warning (the app isn't code-signed; that costs money and isn't needed).
#
# Options (environment variables, set before running):
#   $env:OMEGA_LAB_VERSION = "v0.4.0"   a specific release instead of the latest
#   $env:OMEGA_LAB_FILE = "C:\path\Omega-Lab-Setup.exe"   install this file instead of downloading
#   $env:OMEGA_LAB_NO_START = "1"       don't open Omega Lab when done
#   $env:OMEGA_LAB_BASE_URL = "url"     download from a mirror holding the same files (used by the project's tests)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is many times faster without the progress bar

$Repo = 'Metis-Aegis-LLC/OMEGA-AI-for-All'
$Asset = 'Omega-Lab-Setup.exe'
$Version = if ($env:OMEGA_LAB_VERSION) { $env:OMEGA_LAB_VERSION } else { 'latest' }
$Base = if ($env:OMEGA_LAB_BASE_URL) { $env:OMEGA_LAB_BASE_URL } elseif ($Version -eq 'latest') { "https://github.com/$Repo/releases/latest/download" } else { "https://github.com/$Repo/releases/download/$Version" }

if (-not [Environment]::Is64BitOperatingSystem) { throw 'Omega Lab needs 64-bit Windows.' }

$Tmp = Join-Path ([IO.Path]::GetTempPath()) ("omega-lab-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $Tmp | Out-Null
try {
  $Setup = Join-Path $Tmp $Asset
  if ($env:OMEGA_LAB_FILE) {
    if (-not (Test-Path $env:OMEGA_LAB_FILE)) { throw "No such file: $($env:OMEGA_LAB_FILE)" }
    Copy-Item $env:OMEGA_LAB_FILE $Setup
    Write-Host "Installing $($env:OMEGA_LAB_FILE)"
  } else {
    Write-Host "Downloading $Asset ($Version) from github.com/$Repo"
    Invoke-WebRequest -UseBasicParsing -Uri "$Base/$Asset" -OutFile $Setup
    $Sums = Invoke-WebRequest -UseBasicParsing -Uri "$Base/SHA256SUMS.txt"
    $Text = if ($Sums.Content -is [byte[]]) { [Text.Encoding]::UTF8.GetString($Sums.Content) } else { $Sums.Content }
    $Want = ($Text -split "`n" | Where-Object { $_ -match "\s\*?$([regex]::Escape($Asset))\s*$" } | Select-Object -First 1) -replace '\s.*$', ''
    if (-not $Want) { throw "$Asset isn't listed in SHA256SUMS.txt" }
    $Got = (Get-FileHash -Algorithm SHA256 $Setup).Hash.ToLower()
    if ($Got -ne $Want.Trim().ToLower()) { throw "The download doesn't match its published SHA-256 (got $Got); nothing was installed." }
    Write-Host "Checked: sha256 $Got"
  }
  $p = Start-Process -FilePath $Setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "The installer stopped with exit code $($p.ExitCode)." }
  $Exe = Join-Path $env:LOCALAPPDATA 'Programs\Omega Lab\Omega Lab.exe'
  if (-not (Test-Path $Exe)) { throw "The installer finished, but $Exe isn't there." }
  Write-Host ''
  Write-Host 'Omega Lab is installed. Open it from the Start menu (Omega Lab).'
  Write-Host 'The first time, it opens a short setup in your browser.'
  if (-not $env:OMEGA_LAB_NO_START) { Start-Process -FilePath $Exe }
} finally {
  Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
}
