# Real-desktop Drive test: start Freefall's fixture app, keep it in front, and
# let drive_live_test.py run one model task against it.
param(
  [string] $Fixture = "C:\ft\release\freefall-fixture.exe",
  [string] $Pythonw = "$PSScriptRoot\..\.venv\Scripts\pythonw.exe"
)

$ErrorActionPreference = "Stop"
$test = Join-Path $PSScriptRoot "drive_live_test.py"
$logDir = Join-Path $PSScriptRoot "out"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$testOut = Join-Path $logDir "drive-live.out.log"
$testErr = Join-Path $logDir "drive-live.err.log"
Remove-Item $testOut, $testErr -ErrorAction SilentlyContinue

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class FreefallFocus {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  public static IntPtr Focus(IntPtr h) {
    IntPtr fg = GetForegroundWindow();
    uint fgPid; uint fgThread = GetWindowThreadProcessId(fg, out fgPid);
    uint cur = GetCurrentThreadId();
    AttachThreadInput(cur, fgThread, true);
    ShowWindow(h, 9);
    BringWindowToTop(h);
    SetForegroundWindow(h);
    AttachThreadInput(cur, fgThread, false);
    return GetForegroundWindow();
  }
}
"@

Get-Process freefall-fixture -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

$info = New-Object System.Diagnostics.ProcessStartInfo
$info.FileName = $Fixture
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$fixtureProc = [System.Diagnostics.Process]::Start($info)
$deadline = [DateTime]::UtcNow.AddSeconds(10)
do {
  Start-Sleep -Milliseconds 200
  $fixtureProc.Refresh()
} while ($fixtureProc.MainWindowHandle -eq 0 -and [DateTime]::UtcNow -lt $deadline)
if ($fixtureProc.MainWindowHandle -eq 0) { throw "fixture window did not appear" }
$hwnd = $fixtureProc.MainWindowHandle
$fg = [FreefallFocus]::Focus($hwnd)
Write-Host "fixture pid=$($fixtureProc.Id) hwnd=$hwnd foreground=$fg"

$testProc = Start-Process -FilePath $Pythonw -ArgumentList @($test) -WorkingDirectory (Join-Path $PSScriptRoot "..") `
  -RedirectStandardOutput $testOut -RedirectStandardError $testErr -PassThru
$waitDeadline = [DateTime]::UtcNow.AddSeconds(160)
while (-not $testProc.HasExited -and [DateTime]::UtcNow -lt $waitDeadline) {
  Start-Sleep -Milliseconds 500
}
if (-not $testProc.HasExited) {
  $testProc.Kill()
}
Start-Sleep -Milliseconds 300
if ($fixtureProc.HasExited -eq $false) { $fixtureProc.Kill() }
$fixtureOut = ""
try { $fixtureOut = $fixtureProc.StandardOutput.ReadToEnd() } catch {}
$fixtureErr = ""
try { $fixtureErr = $fixtureProc.StandardError.ReadToEnd() } catch {}
Write-Host "--- test stdout ---"
if (Test-Path $testOut) { Get-Content $testOut }
Write-Host "--- test stderr ---"
if (Test-Path $testErr) { Get-Content $testErr }
Write-Host "--- fixture stdout ---"
Write-Host $fixtureOut
if ($fixtureErr) { Write-Host "--- fixture stderr ---"; Write-Host $fixtureErr }
