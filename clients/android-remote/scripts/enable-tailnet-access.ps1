#Requires -RunAsAdministrator
<#
Exposes the Freefall phone server on the PC's Tailscale IPv4 address only.

The server itself still listens on 127.0.0.1:8787. This adds a portproxy and a
Windows firewall rule that allows only Tailscale's 100.64.0.0/10 range. No
router port-forwarding is involved.
#>
param(
    [int]$Port = 8787,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$ruleName = "Freefall phone remote (Tailscale)"

if ($Remove) {
    netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=$Port 2>$null | Out-Null
    try {
        $ts = "C:\Program Files\Tailscale\tailscale.exe"
        if (Test-Path $ts) {
            $ip = (& $ts ip -4 2>$null | Select-Object -First 1).Trim()
            if ($ip) { netsh interface portproxy delete v4tov4 listenaddress=$ip listenport=$Port 2>$null | Out-Null }
        }
    } catch {}
    Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "Removed the Freefall phone-remote firewall rule and portproxy for port $Port."
    exit 0
}

$ts = "C:\Program Files\Tailscale\tailscale.exe"
if (-not (Test-Path $ts)) {
    $cmd = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    if ($cmd) { $ts = $cmd.Source } else { throw "Tailscale is not installed." }
}
$ip = (& $ts ip -4 2>$null | Select-Object -First 1)
if (-not $ip -or $ip -notmatch '^\d+\.\d+\.\d+\.\d+$') {
    throw "Tailscale is not connected. Sign in and connect Tailscale on this PC first."
}
$ip = $ip.Trim()

netsh interface portproxy delete v4tov4 listenaddress=$ip listenport=$Port 2>$null | Out-Null
netsh interface portproxy add v4tov4 listenaddress=$ip listenport=$Port connectaddress=127.0.0.1 connectport=$Port | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not add the portproxy rule." }

Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP `
    -LocalPort $Port -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null

Write-Host ""
Write-Host "Freefall phone remote is reachable on this PC at:"
Write-Host "  http://${ip}:$Port"
Write-Host ""
Write-Host "Use that address with the pairing code in Freefall > Settings > Behaviour > Phone access."
Write-Host "The firewall rule allows only Tailscale addresses (100.64.0.0/10)."
Write-Host "Do not forward this port from your router."
