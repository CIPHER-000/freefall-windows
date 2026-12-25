# Package the Windows tray app and the bundled official Freefall core into the
# ZIP attached to the GitHub release.
param(
  [string] $CoreMsi = "",
  [string] $ClientExe = "",
  [string] $OutputZip = ""
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$releaseRoot = Join-Path $root "dist\Freefall-Windows-Release"
$gui = Join-Path $PSScriptRoot "dist\Freefall"
if (-not $CoreMsi) { $CoreMsi = Join-Path $root "dist\Freefall-windows-x64.msi" }
if (-not $ClientExe) {
  $candidates = @(
    "C:\ft\release\freefall-windows.exe",
    (Join-Path $root "clients\target\release\freefall-windows.exe")
  )
  $ClientExe = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $OutputZip) { $OutputZip = Join-Path $root "dist\Freefall-Windows-Setup.zip" }

if (-not (Test-Path -LiteralPath (Join-Path $gui "Freefall.exe"))) {
  throw "Build the tray app first (build.ps1)."
}
if (-not $ClientExe -or -not (Test-Path -LiteralPath $ClientExe)) {
  throw "The patched freefall-windows.exe was not found. Pass -ClientExe."
}
if (-not (Test-Path -LiteralPath $CoreMsi)) {
  throw "The official Freefall-windows-x64.msi was not found. Pass -CoreMsi."
}

if (Test-Path -LiteralPath $releaseRoot) {
  Remove-Item -LiteralPath $releaseRoot -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $releaseRoot | Out-Null

Copy-Item -LiteralPath (Join-Path $PSScriptRoot "release\Setup.cmd") -Destination $releaseRoot
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "release\Install-Freefall-Windows.ps1") -Destination $releaseRoot
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "release\README-Windows.txt") -Destination $releaseRoot
Copy-Item -LiteralPath (Join-Path $root "LICENSE") -Destination (Join-Path $releaseRoot "LICENSE.txt")
Copy-Item -LiteralPath (Join-Path $root "clients\android-remote\scripts\enable-tailnet-access.ps1") -Destination $releaseRoot

Copy-Item -LiteralPath $gui -Destination (Join-Path $releaseRoot "gui") -Recurse
New-Item -ItemType Directory -Force -Path (Join-Path $releaseRoot "client") | Out-Null
Copy-Item -LiteralPath $ClientExe -Destination (Join-Path $releaseRoot "client\freefall-windows.exe")
New-Item -ItemType Directory -Force -Path (Join-Path $releaseRoot "gate") | Out-Null
Copy-Item -LiteralPath (Join-Path $root "src\freefall\safety\gate.py") -Destination (Join-Path $releaseRoot "gate\gate.py")
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "brain_nack_patch.py") -Destination (Join-Path $releaseRoot "brain_nack_patch.py")
New-Item -ItemType Directory -Force -Path (Join-Path $releaseRoot "core") | Out-Null
Copy-Item -LiteralPath $CoreMsi -Destination (Join-Path $releaseRoot "core\Freefall-windows-x64.msi")
$corePatchRoot = Join-Path $releaseRoot "core\patch\freefall"
$customCoreFiles = @(
  "brain\loop.py",
  "brain\prompt.py",
  "config.py",
  "providers\__init__.py",
  "providers\openai_compatible.py",
  "providers\base.py",
  "cli.py",
  "safety\egress.py"
)
foreach ($relative in $customCoreFiles) {
  $source = Join-Path $root "src\freefall\$relative"
  $target = Join-Path $corePatchRoot $relative
  if (-not (Test-Path -LiteralPath $source)) { throw "Missing core source file: $source" }
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
  Copy-Item -LiteralPath $source -Destination $target
}

if (Test-Path -LiteralPath $OutputZip) {
  Remove-Item -LiteralPath $OutputZip -Force
}
Compress-Archive -Path (Join-Path $releaseRoot "*") -DestinationPath $OutputZip -CompressionLevel Optimal
$info = Get-Item -LiteralPath $OutputZip
$hash = (Get-FileHash -LiteralPath $OutputZip -Algorithm SHA256).Hash
Write-Host "Release ZIP: $($info.FullName)"
Write-Host "Size: $([math]::Round($info.Length / 1MB, 1)) MB"
Write-Host "SHA256: $hash"
