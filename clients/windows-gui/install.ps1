# Install the Freefall Windows tray app next to the installed Freefall core.
#
# This is an add-on installer for this repository's build:
#   - replaces the installed freefall-windows.exe with the Rust client built
#     here (Drive consent, interactive confirmations, live steps);
#   - applies the Windows fast-path fix to the installed Python brain;
#   - copies the PyInstaller tray app to <Freefall>\gui and points the Start
#     menu's "Freefall" shortcut at it (leaving a terminal-preview shortcut).
#
# The official Freefall Windows MSI must already be installed. Run elevated.
param(
  [string] $GuiDist = (Join-Path $PSScriptRoot "dist\Freefall"),
  [string] $ClientExe = "",
  [string] $InstallDir = "",
  [switch] $DesktopShortcut,
  [switch] $StartWithWindows,
  [switch] $NoLaunch
)

$ErrorActionPreference = "Stop"
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "Run this installer as administrator (it updates files under Program Files)."
}

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$programFiles = [IO.Path]::GetFullPath($(if ($env:ProgramW6432) { $env:ProgramW6432 } else { $env:ProgramFiles })).TrimEnd("\")
if (-not $InstallDir) { $InstallDir = Join-Path $programFiles "Freefall" }
$installRoot = [IO.Path]::GetFullPath($InstallDir).TrimEnd("\")
if (-not $installRoot.StartsWith($programFiles + "\", [StringComparison]::OrdinalIgnoreCase)) {
  throw "InstallDir must be under $programFiles"
}
if (-not (Test-Path -LiteralPath (Join-Path $installRoot "bin\freefall-windows.exe")) -or
    -not (Test-Path -LiteralPath (Join-Path $installRoot "brain\python\python.exe"))) {
  throw "Freefall's Windows preview is not installed at $installRoot. Install the official MSI first."
}
if (-not (Test-Path -LiteralPath (Join-Path $GuiDist "Freefall.exe"))) {
  throw "The tray app is not built. Run build.ps1 first (missing $GuiDist\Freefall.exe)."
}

function New-FreefallShortcut {
  param([string] $Link, [string] $Target, [string] $Arguments = "", [string] $WorkDir = "", [string] $Icon = "", [string] $Description = "")
  $shell = New-Object -ComObject WScript.Shell
  $shortcut = $shell.CreateShortcut($Link)
  $shortcut.TargetPath = $Target
  if ($Arguments) { $shortcut.Arguments = $Arguments }
  if ($WorkDir) { $shortcut.WorkingDirectory = $WorkDir }
  if ($Icon) { $shortcut.IconLocation = $Icon }
  if ($Description) { $shortcut.Description = $Description }
  $shortcut.Save()
}

Write-Host "1/4 client (patched Rust build)"
if (-not $ClientExe) {
  $candidates = @(
    (Join-Path $repo "clients\target\release\freefall-windows.exe"),
    "C:\ft\release\freefall-windows.exe"
  )
  $ClientExe = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if ($ClientExe -and (Test-Path -LiteralPath $ClientExe)) {
  $installedClient = Join-Path $installRoot "bin\freefall-windows.exe"
  $backup = Join-Path $installRoot "bin\freefall-windows.msi-original.exe"
  if (-not (Test-Path -LiteralPath $backup)) { Copy-Item -LiteralPath $installedClient -Destination $backup }
  Copy-Item -LiteralPath $ClientExe -Destination $installedClient -Force
  Write-Host "   client: $ClientExe"
} else {
  Write-Warning "No patched freefall-windows.exe found; Drive mode and confirmation prompts will not work. Build it with cargo or pass -ClientExe."
}

Write-Host "2/4 Windows fast-path fix in the brain"
$gateSource = Join-Path $repo "src\freefall\safety\gate.py"
$gateTarget = Join-Path $installRoot "brain\python\Lib\site-packages\freefall\safety\gate.py"
$gateBackup = Join-Path $installRoot "brain\python\Lib\site-packages\freefall\safety\gate.py.msi-original"
if (-not (Test-Path -LiteralPath $gateBackup)) { Copy-Item -LiteralPath $gateTarget -Destination $gateBackup }
Copy-Item -LiteralPath $gateSource -Destination $gateTarget -Force
Get-ChildItem -LiteralPath (Split-Path $gateTarget) -Filter "gate*.pyc" -ErrorAction SilentlyContinue | Remove-Item -Force

Write-Host "2b/4 Windows user-takeover fix in the brain"
$serverTarget = Join-Path $installRoot "brain\python\Lib\site-packages\freefall\server"
& (Join-Path $installRoot "brain\python\python.exe") -I (Join-Path $repo "clients\windows-gui\brain_nack_patch.py") $serverTarget
if ($LASTEXITCODE -ne 0) { throw "The Windows brain takeover patch failed." }

Write-Host "2c/4 Custom API provider core files in the brain"
$coreSource = Join-Path $repo "src\freefall"
$coreTarget = Join-Path $installRoot "brain\python\Lib\site-packages\freefall"
$customCoreFiles = @(
  "config.py",
  "providers\__init__.py",
  "providers\openai_compatible.py",
  "providers\base.py",
  "cli.py",
  "safety\egress.py"
)
foreach ($relative in $customCoreFiles) {
  $source = Join-Path $coreSource $relative
  $target = Join-Path $coreTarget $relative
  if (-not (Test-Path -LiteralPath $source)) { throw "Missing core source file: $source" }
  if (-not (Test-Path -LiteralPath $target)) { throw "Missing installed core file: $target" }
  $backup = "$target.msi-original"
  if (-not (Test-Path -LiteralPath $backup)) { Copy-Item -LiteralPath $target -Destination $backup }
  Copy-Item -LiteralPath $source -Destination $target -Force
  $cache = Join-Path (Split-Path -Parent $target) "__pycache__"
  $stem = [IO.Path]::GetFileNameWithoutExtension((Split-Path -Leaf $target))
  Get-ChildItem -LiteralPath $cache -Filter "$stem.*.pyc" -ErrorAction SilentlyContinue | Remove-Item -Force
}

Write-Host "3/4 tray app"
$guiDir = Join-Path $installRoot "gui"
if (Test-Path -LiteralPath $guiDir) { Remove-Item -LiteralPath $guiDir -Recurse -Force }
Copy-Item -LiteralPath $GuiDist -Destination $guiDir -Recurse -Force
$guiExe = Join-Path $guiDir "Freefall.exe"

Write-Host "4/4 shortcuts"
$startMenu = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs"
New-FreefallShortcut -Link (Join-Path $startMenu "Freefall.lnk") -Target $guiExe -WorkDir $guiDir `
  -Icon "$guiExe,0" -Description "Freefall - voice and screen agent (tray app)"
$terminal = Join-Path $installRoot "freefall.cmd"
if (Test-Path -LiteralPath $terminal) {
  New-FreefallShortcut -Link (Join-Path $startMenu "Freefall (terminal preview).lnk") -Target $terminal -WorkDir $installRoot `
    -Icon "$guiExe,0" -Description "Freefall terminal preview"
}
if ($DesktopShortcut) {
  $desktop = [Environment]::GetFolderPath("Desktop")
  if ($desktop) {
    New-FreefallShortcut -Link (Join-Path $desktop "Freefall.lnk") -Target $guiExe -WorkDir $guiDir `
      -Icon "$guiExe,0" -Description "Freefall - voice and screen agent"
  }
}
if ($StartWithWindows) {
  $startup = [Environment]::GetFolderPath("Startup")
  if ($startup) {
    New-FreefallShortcut -Link (Join-Path $startup "Freefall.lnk") -Target $guiExe -Arguments "--tray" -WorkDir $guiDir `
      -Icon "$guiExe,0" -Description "Freefall tray companion"
  }
}

Write-Host "Installed Freefall tray app: $guiExe"
Write-Host "Start menu: Freefall (tray app) and Freefall (terminal preview)"
if (-not $NoLaunch) {
  Start-Process -FilePath $guiExe -WorkingDirectory $guiDir
}
