#Requires -RunAsAdministrator
<#
Exposes the Freefall phone server to devices on the PC's tailnet.

The server itself still listens on 127.0.0.1:8787. This adds a portproxy on a
separate external port (default 8788) that forwards to that loopback server, and
a Windows firewall rule that allows only Tailscale's 100.64.0.0/10 range. Using
a separate external port lets the proxy bind to 0.0.0.0 at boot without
colliding with Freefall's own loopback server. No router port-forwarding is
involved. Keep Windows Firewall enabled: it is what limits this port to the
tailnet.
#>
param(
    [int]$Port = 8787,
    [int]$ExternalPort = 0,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$ruleName = "Freefall phone remote (Tailscale)"
$legacyTaskName = "Freefall phone remote (Tailscale) refresh"
$legacyTaskScript = Join-Path $env:ProgramData "Freefall\enable-tailnet-access.ps1"

function Get-TailscaleExe {
    foreach ($candidate in @(
        "C:\Program Files\Tailscale\tailscale.exe",
        "C:\Program Files (x86)\Tailscale\tailscale.exe"
    )) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $cmd = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Get-TailscaleIp {
    param([string]$TailscaleExe)
    if (-not $TailscaleExe) { return $null }
    try {
        $values = @(& $TailscaleExe ip -4 2>$null)
        if ($LASTEXITCODE -ne 0) { return $null }
        $value = $values | Select-Object -First 1
        if (-not $value) { return $null }
        $value = $value.Trim()
        if ($value -notmatch '^\d+\.\d+\.\d+\.\d+$') { return $null }
        return $value
    } catch {
        return $null
    }
}

function Remove-LegacyRepairTask {
    Get-ScheduledTask -TaskName $legacyTaskName -ErrorAction SilentlyContinue |
        Unregister-ScheduledTask -Confirm:$false -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $legacyTaskScript) { Remove-Item -LiteralPath $legacyTaskScript -Force }
}

function Remove-PortProxy {
    param([string]$Ip, [int]$ListenPort)
    netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=$ListenPort 2>$null | Out-Null
    if ($Ip) {
        netsh interface portproxy delete v4tov4 listenaddress=$Ip listenport=$ListenPort 2>$null | Out-Null
    }
}

if ($ExternalPort -le 0) { $ExternalPort = $Port + 1 }
if ($ExternalPort -lt 1024 -or $ExternalPort -gt 65535 -or $ExternalPort -eq $Port) {
    throw "Choose an external port between 1024 and 65535 that differs from the local server port $Port."
}

$ts = Get-TailscaleExe
$ip = Get-TailscaleIp -TailscaleExe $ts

if ($Remove) {
    Remove-LegacyRepairTask
    Remove-PortProxy -Ip $ip -ListenPort $Port
    Remove-PortProxy -Ip $ip -ListenPort $ExternalPort
    Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "Removed the Freefall phone-remote firewall rule and portproxy for ports $Port/$ExternalPort."
    exit 0
}

if (-not $ts) { throw "Tailscale is not installed." }
if (-not $ip) {
    throw "Tailscale is not connected. Sign in and connect Tailscale on this PC first."
}

# Recover from the old direct-IP helper and any legacy background repair task.
Remove-LegacyRepairTask
Remove-PortProxy -Ip $ip -ListenPort $Port
Remove-PortProxy -Ip $ip -ListenPort $ExternalPort

$iphlp = Get-Service -Name iphlpsvc -ErrorAction SilentlyContinue
if ($iphlp -and $iphlp.Status -ne "Running") {
    Start-Service -Name iphlpsvc
}

netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=$ExternalPort connectaddress=127.0.0.1 connectport=$Port | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not add the portproxy rule." }

Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP `
    -LocalPort $ExternalPort -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null

$firewallOff = @(Get-NetFirewallProfile | Where-Object { -not $_.Enabled } | ForEach-Object Name)
if ($firewallOff.Count) {
    Write-Warning "Windows Firewall is disabled for: $($firewallOff -join ', '). Enable Windows Firewall to keep the phone server limited to Tailscale."
}

Write-Host ""
Write-Host "Freefall phone remote is reachable on this PC at:"
Write-Host "  http://${ip}:$ExternalPort"
Write-Host ""
Write-Host "The PC's local Freefall port remains $Port."
Write-Host "Use the printed address with the pairing code in Freefall > Settings > Behaviour > Phone access."
Write-Host "The firewall rule allows only Tailscale addresses (100.64.0.0/10)."
Write-Host "Do not forward this port from your router."
