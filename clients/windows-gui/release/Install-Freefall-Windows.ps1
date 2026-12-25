# Freefall for Windows release installer.
#
# Run Setup.cmd next to this file. It installs the bundled official Freefall
# MSI if the preview core is not present, copies the tray app, the patched
# Windows client and the brain fast-path fix, then creates shortcuts.
param(
  [switch] $NoLaunch,
  [switch] $NoDesktopShortcut,
  [switch] $StartWithWindows
)

$ErrorActionPreference = "Stop"

function Test-Admin {
  $principal = New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent()
  )
  return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
  $argLine = '-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"'
  if ($NoLaunch) { $argLine += ' -NoLaunch' }
  if ($NoDesktopShortcut) { $argLine += ' -NoDesktopShortcut' }
  if ($StartWithWindows) { $argLine += ' -StartWithWindows' }
  try {
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $argLine
  } catch {
    Write-Host "This installer needs administrator rights." -ForegroundColor Red
    Write-Host "Right-click Setup.cmd and choose Run as administrator."
    Read-Host "Press Enter to close"
    exit 1
  }
  exit 0
}

function New-FreefallShortcut {
  param(
    [string] $Link,
    [string] $Target,
    [string] $Arguments = "",
    [string] $WorkDir = "",
    [string] $Icon = "",
    [string] $Description = ""
  )
  $shell = New-Object -ComObject WScript.Shell
  $shortcut = $shell.CreateShortcut($Link)
  $shortcut.TargetPath = $Target
  if ($Arguments) { $shortcut.Arguments = $Arguments }
  if ($WorkDir) { $shortcut.WorkingDirectory = $WorkDir }
  if ($Icon) { $shortcut.IconLocation = $Icon }
  if ($Description) { $shortcut.Description = $Description }
  $shortcut.Save()
}

try {
  $bundle = $PSScriptRoot
  $guiDist = Join-Path $bundle "gui"
  $clientSource = Join-Path $bundle "client\freefall-windows.exe"
  $gateSource = Join-Path $bundle "gate\gate.py"
  $nackPatchSource = Join-Path $bundle "brain_nack_patch.py"
  $coreMsi = Join-Path $bundle "core\Freefall-windows-x64.msi"
  $programFiles = if ($env:ProgramW6432) { $env:ProgramW6432 } else { $env:ProgramFiles }
  $installRoot = Join-Path $programFiles "Freefall"
  $coreClient = Join-Path $installRoot "bin\freefall-windows.exe"
  $brainPython = Join-Path $installRoot "brain\python\python.exe"

  if (-not (Test-Path -LiteralPath (Join-Path $guiDist "Freefall.exe"))) {
    throw "The release bundle is incomplete: gui\Freefall.exe is missing. Extract the whole ZIP first."
  }
  if (-not (Test-Path -LiteralPath $clientSource)) {
    throw "The release bundle is incomplete: client\freefall-windows.exe is missing."
  }
if (-not (Test-Path -LiteralPath $gateSource)) {
  throw "The release bundle is incomplete: gate\gate.py is missing."
}
if (-not (Test-Path -LiteralPath $nackPatchSource)) {
  throw "The release bundle is incomplete: brain_nack_patch.py is missing."
}

  Write-Host "Freefall for Windows setup"
  Write-Host "=========================="

  if (-not (Test-Path -LiteralPath $brainPython) -or -not (Test-Path -LiteralPath $coreClient)) {
    $msi = $coreMsi
    $expected = "3D8E58FE9DE50DB96F83176F8855CAC56ED002B3A0C885660820832F03C96DA9"
    if (-not (Test-Path -LiteralPath $msi)) {
      Write-Host "Downloading the official Freefall Windows preview..."
      $msi = Join-Path $env:TEMP "Freefall-windows-x64.msi"
      Invoke-WebRequest -UseBasicParsing `
        -Uri "https://github.com/walidboulanouar/freefall/releases/download/v0.3.0/Freefall-windows-x64.msi" `
        -OutFile $msi -TimeoutSec 300
    }
    if (Test-Path -LiteralPath $msi) {
      $hash = (Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash.ToUpperInvariant()
      if ($hash -ne $expected) {
        throw "The Freefall core MSI did not match the expected SHA-256. Download the official v0.3.0 installer and run this setup again."
      }
      Write-Host "Installing the official Freefall Windows preview (v0.3.0)..."
      $msiProcess = Start-Process -FilePath "msiexec.exe" `
        -ArgumentList "/i `"$msi`" /qn /norestart" -Wait -PassThru
      if ($msiProcess.ExitCode -ne 0 -and $msiProcess.ExitCode -ne 3010) {
        throw "The Freefall core MSI installer exited with code $($msiProcess.ExitCode)."
      }
    }
    if (-not (Test-Path -LiteralPath $brainPython) -or -not (Test-Path -LiteralPath $coreClient)) {
      throw "The Freefall core is still not installed at $installRoot."
    }
  } else {
    Write-Host "Freefall preview core found at $installRoot"
  }

  Write-Host "Stopping any running Freefall tray app..."
  Get-Process -Name Freefall -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  $stopDeadline = [DateTime]::UtcNow.AddSeconds(10)
  while ((Get-Process -Name Freefall -ErrorAction SilentlyContinue) -and [DateTime]::UtcNow -lt $stopDeadline) {
    Start-Sleep -Milliseconds 200
  }

  Write-Host "Installing the patched Windows client..."
  $clientBackup = Join-Path $installRoot "bin\freefall-windows.msi-original.exe"
  if (-not (Test-Path -LiteralPath $clientBackup)) {
    Copy-Item -LiteralPath $coreClient -Destination $clientBackup
  }
  Copy-Item -LiteralPath $clientSource -Destination $coreClient -Force

  Write-Host "Applying the Windows field fast-path fix to the brain..."
  $gateTarget = Join-Path $installRoot "brain\python\Lib\site-packages\freefall\safety\gate.py"
  $gateBackup = Join-Path $installRoot "brain\python\Lib\site-packages\freefall\safety\gate.py.msi-original"
  if (-not (Test-Path -LiteralPath $gateBackup)) {
    Copy-Item -LiteralPath $gateTarget -Destination $gateBackup
  }
  Copy-Item -LiteralPath $gateSource -Destination $gateTarget -Force
  Get-ChildItem -LiteralPath (Split-Path $gateTarget) -Filter "gate*.pyc" -ErrorAction SilentlyContinue |
    Remove-Item -Force
  Write-Host "Applying the Windows user-takeover fix to the brain..."
  $serverTarget = Join-Path $installRoot "brain\python\Lib\site-packages\freefall\server"
  & $brainPython -I $nackPatchSource $serverTarget
  if ($LASTEXITCODE -ne 0) {
    throw "The Windows brain takeover patch failed."
  }
  Write-Host "Adding the patched core files to the brain..."
  $corePatchRoot = Join-Path $bundle "core\patch\freefall"
  $coreTarget = Join-Path $installRoot "brain\python\Lib\site-packages\freefall"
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
    $source = Join-Path $corePatchRoot $relative
    $target = Join-Path $coreTarget $relative
    if (-not (Test-Path -LiteralPath $source)) {
      throw "The release bundle is incomplete: core\patch\freefall\$relative is missing."
    }
    if (-not (Test-Path -LiteralPath $target)) { throw "Missing installed core file: $target" }
    $backup = "$target.msi-original"
    if (-not (Test-Path -LiteralPath $backup)) { Copy-Item -LiteralPath $target -Destination $backup }
    Copy-Item -LiteralPath $source -Destination $target -Force
    $cache = Join-Path (Split-Path -Parent $target) "__pycache__"
    $stem = [IO.Path]::GetFileNameWithoutExtension((Split-Path -Leaf $target))
    Get-ChildItem -LiteralPath $cache -Filter "$stem.*.pyc" -ErrorAction SilentlyContinue | Remove-Item -Force
  }

  Write-Host "Installing the Freefall tray app..."
  $guiDir = Join-Path $installRoot "gui"
  if (Test-Path -LiteralPath $guiDir) {
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
      try {
        Remove-Item -LiteralPath $guiDir -Recurse -Force -ErrorAction Stop
        break
      } catch {
        if ($attempt -eq 19) { throw }
        Start-Sleep -Milliseconds 400
      }
    }
  }
  for ($attempt = 0; $attempt -lt 5; $attempt++) {
    try {
      Copy-Item -LiteralPath $guiDist -Destination $guiDir -Recurse -Force -ErrorAction Stop
      break
    } catch {
      if ($attempt -eq 4) { throw }
      Start-Sleep -Milliseconds 600
      if (Test-Path -LiteralPath $guiDir) {
        Remove-Item -LiteralPath $guiDir -Recurse -Force -ErrorAction SilentlyContinue
      }
    }
  }
  $guiExe = Join-Path $guiDir "Freefall.exe"

  Write-Host "Creating shortcuts..."
  $startMenu = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs"
  New-FreefallShortcut -Link (Join-Path $startMenu "Freefall.lnk") -Target $guiExe -WorkDir $guiDir `
    -Icon "$guiExe,0" -Description "Freefall - voice and screen agent (tray app)"
  $terminal = Join-Path $installRoot "freefall.cmd"
  if (Test-Path -LiteralPath $terminal) {
    New-FreefallShortcut -Link (Join-Path $startMenu "Freefall (terminal preview).lnk") -Target $terminal `
      -WorkDir $installRoot -Icon "$guiExe,0" -Description "Freefall terminal preview"
  }
  if (-not $NoDesktopShortcut) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    if ($desktop) {
      New-FreefallShortcut -Link (Join-Path $desktop "Freefall.lnk") -Target $guiExe -WorkDir $guiDir `
        -Icon "$guiExe,0" -Description "Freefall - voice and screen agent"
    }
  }
  if ($StartWithWindows) {
    $startup = [Environment]::GetFolderPath("Startup")
    if ($startup) {
      New-FreefallShortcut -Link (Join-Path $startup "Freefall.lnk") -Target $guiExe -Arguments "--tray" `
        -WorkDir $guiDir -Icon "$guiExe,0" -Description "Freefall tray companion"
    }
  }

  Write-Host ""
  Write-Host "Installed Freefall at $guiExe"
  if (-not $NoLaunch) {
    Start-Process -FilePath $guiExe -WorkingDirectory $guiDir
  }
  Write-Host "Done. Start Freefall from the Start menu or the desktop shortcut."
} catch {
  Write-Host ""
  Write-Host "Install failed: $($_.Exception.Message)" -ForegroundColor Red
  Write-Host ""
  Read-Host "Press Enter to close"
  exit 1
}
