# Freefall Phone Remote

Freefall can be driven from an Android phone while the computer-use work stays
on the PC. The phone sends **text or voice tasks**, can **correct a running
task**, shows **current status and recent history**, and can **stop** the task.
The PC still captures the screen, calls the model, and controls the mouse and
keyboard.

The client is a native Android app. It talks to a small server inside the
Windows tray app. That server listens only on `127.0.0.1`; a private Tailscale
tunnel is used for access away from home. No router port-forwarding is needed.

Demo: [phone-remote-demo.mp4](media/phone-remote-demo.mp4) — a task sent from an
Android phone was typed into Notepad on the PC by Freefall.

## What you need

- Freefall for Windows 0.6.0.0 or newer.
- Android 8.0 or newer for the phone app.
- Tailscale installed and signed in on the PC and the phone, using the same
  tailnet account.
- A DeepSeek key on the PC for spoken tasks.

## 1. Turn on the PC phone server

In Freefall on the PC open **Settings > Behaviour > Phone access** and enable
it. The server starts on `127.0.0.1:8787`. Note the port and the **pairing
code**. Treat the code like a password.

The server is reached by the phone through one of these two private paths:

### Option A: direct Tailscale address (no Tailscale Serve setup)

Run the included helper from an **Administrator** PowerShell on the PC:

```powershell
clients\android-remote\scripts\enable-tailnet-access.ps1
```

The helper is also included at the root of `Freefall-Windows-Setup.zip`.
It forwards the loopback server (local port 8787) through an external wildcard
port (default 8788), so the proxy can bind at boot without colliding with
Freefall's loopback server. It opens the Windows firewall only to Tailscale's
`100.64.0.0/10` range; keep Windows Firewall enabled. The helper prints the URL
to enter in the phone app, usually `http://100.x.y.z:8788`.

To do it manually:

```powershell
netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8788 connectaddress=127.0.0.1 connectport=8787
New-NetFirewallRule -DisplayName "Freefall phone remote (Tailscale)" -Direction Inbound -Protocol TCP -LocalPort 8788 -RemoteAddress 100.64.0.0/10 -Action Allow
```

Traffic on this path is HTTP inside Tailscale's encrypted WireGuard tunnel.
It is only reachable by devices on the tailnet.

### Option B: Tailscale Serve (HTTPS)

Enable Tailscale Serve for your tailnet when prompted in the Tailscale admin
console, then run from an **Administrator** terminal:

```powershell
tailscale serve --bg 8787
```

Use the address shown by `tailscale serve status`, usually
`https://<pc>.<tailnet>.ts.net`. This gives the phone a trusted HTTPS URL and
keeps the listener on loopback.

Do **not** forward the phone ports (local 8787 or external 8788) from your router.

## 2. Install the Android app

Download the APK from the
[latest release](https://github.com/CIPHER-000/freefall-windows/releases/latest), or
install it over USB debugging:

```powershell
adb install -r -g Freefall-Remote-Android-0.3.4.apk
```

`-g` grants the microphone permission at install time. On the phone, allow
installation from the browser or file manager if Android asks.

Build from source is documented in
[`clients/android-remote/README.md`](../clients/android-remote/README.md).

## 3. Pair once

1. Open **Freefall Remote** on the phone.
2. Enter the address from step 1.
3. Enter the pairing code from the PC settings.
4. Press **Pair phone**.

The phone stores the long-lived token. If you press **Reset pairing** on the PC,
the code and token change and every paired phone must pair again.

## 4. Keep the floating talk button on screen

The phone app can leave a small Freefall parachute button over other apps, like
the PC launcher. You do not have to open the full remote to talk.

1. In the phone app, press **Show floating talk button**.
2. Allow **Display over other apps** when Android opens that setting.
3. Allow the microphone if asked. The button also uses a low-priority
   notification, so allow notifications for Freefall.

The button sits on top of the home screen and other apps. **Drag** it to move
it; the position is remembered. **Hold** it to record, then release to send the
audio to the PC. Release too early and it asks you to hold and speak. The
button turns red while it is recording. The PC transcribes the speech and
sends it as a task, or as a correction while a task is running.

The notification action **Hide** or the app's **Hide floating talk button**
control removes it. If the app was left with the button enabled, opening the app
again restores it once the permissions are present.

Android may show a microphone privacy indicator while the floating button is
available. Freefall only captures audio while you hold the button; the rest of
the time the button is idle.

## 5. Read live responses and control fast mode

The app now keeps a **Live response** card open to the PC. When a task is
running, the card shows:

- the request you sent;
- each spoken (`say`) or written (`answer`) reply from the agent as it arrives;
- a short completion line with actions and time, or the failure/stop reason.

If the agent finishes without an explicit spoken or written reply, the final
done summary is forwarded to the card as the reply.

The card watches the PC over an authenticated Server-Sent Events stream and
replays recent responses when the app reconnects. If it ever looks stale, pull
down at the top of the page to refresh state, Recent and the Live Response card
without restarting the app. If the app is in the background, new replies also
arrive as Android notifications (notifications must be allowed for Freefall
Remote).

The same card has a **Fast mode on PC** switch. Turning it off/on changes the
PC's fast-mode setting and restarts the PC brain. The switch is disabled while
a task is running; stop the task first. Changing it from the phone is equivalent
to changing Settings > Behaviour > Speed on the PC.

The line under the status shows the PC's current access mode. **PC access: Full
(Drive mode)** gives Freefall the taskbar, browser tabs and every window.
**Background** limits it to one shared app: it cannot open or close tabs, click
the taskbar, or switch to another window. **Dry-run** and **Guide** do not act.
If access is limited, tap the line to switch the PC to Drive mode; this needs
**Allow Drive mode** in the PC's Behavior settings. The Background limitation
is deliberate, so tasks that ask for another window stop and tell you to switch
to Drive instead of retrying the taskbar.

Notifications are delivered while the app process is alive. With the floating
talk button enabled, its foreground service keeps the process and the response
stream running while you use other apps.

## 6. Control Freefall from the phone

| Control | What it does |
|---|---|
| **Send task** | Sends the text as a task to the PC. The PC's current mode (Drive, Guide, etc.) is used. |
| **Hold to talk** | Records 16 kHz mono audio. Release to send it to the PC for DeepSeek speech-to-text, then the transcript becomes the task or correction. |
| While a task is running, **Send task** highlights **Send correction** | Stops the current run and re-plans from the current screen using the original task plus your correction. |
| **Stop task** | Stops the running task. |
| **Show/Hide floating talk button** | Leaves the hold-to-talk parachute icon over other apps, or removes it. |
| **Fast mode on PC** | Mirrors the PC setting. Changing it restarts the PC brain. |
| **Recent** | Shows status and the last few tasks with DONE / FAILED / STOPPED, error text and duration. |
| **Ready / Working** | Polls the PC every 1.5 seconds; “Ready” means the PC brain is up. |

The phone is a remote control, not a screen viewer: the PC still does the
screen capture and the mouse/keyboard work.

## Security

- The PC server binds to `127.0.0.1` only.
- Every endpoint except pairing requires the token returned by pairing.
- Wrong pairing codes are rate-limited.
- Access from another network requires the phone to be connected to Tailscale.
- Prefer HTTPS via Tailscale Serve when possible; the direct Tailscale-IP path
  is encrypted by Tailscale but still uses HTTP.
- Reset the pairing code if a phone is lost. Do not expose ports 8787/8788 publicly.

## Troubleshooting

- **Connection error / timeout** — on the phone, confirm Tailscale is connected
  (the VPN key in the status bar), and on the PC confirm `tailscale status`
  shows the phone online. Confirm the Freefall tray app is running and phone
  access is enabled. From the phone's network, ping the PC's Tailscale IP.
- **Pairing failed** — re-check the code in Settings > Behaviour > Phone
  access. After repeated wrong attempts pairing is locked briefly.
- **Voice failed** — check the microphone permission and confirm the PC has a
  `DEEPSEEK_API_KEY` saved. A very short recording is rejected.
- **Floating button does not appear** — allow **Display over other apps** for
  Freefall Remote in Android settings, and allow notifications for the
  foreground-service notification. On Xiaomi/MIUI, also allow autostart if the
  button disappears after the phone sleeps.
- **No live responses** — confirm the phone app shows **Live** in the Live
  Response card and that the PC is running Freefall 0.6.0.0 or newer. Task
  replies are shown only after the agent has produced its `say`/`answer` reply.
- **URL stopped working after a reinstall/network change** — re-run
  `enable-tailnet-access.ps1` and use the printed URL (external port 8788 by
  default), or use the HTTPS Tailscale Serve address. Keep Windows Firewall
  enabled so only Tailscale devices can reach it.
- **Pairing expired** — the PC pairing was reset; pair again with the new code.

## Release history

- **0.7.3.0 / Android 0.3.4** — the phone now shows the PC's access mode (Full
  Drive, limited Background, Dry-run or Guide) and lets you tap to switch the PC
  to Drive. Windows Background mode now tells the planner to stop instead of
  clicking the taskbar or other windows; the Windows prompt guides Drive actions
  through Start-menu search, Ctrl+T/Ctrl+W and Alt+Space minimizing. Failure
  messages for `off_target_window` explain the Background limitation.
- **0.7.2.1 / Android 0.3.3** — the Android Live Response card now scrolls
  independently, shows a scrollbar, and preserves your reading position when
  new replies arrive. Windows has no functional change in this release.
- **0.7.2.0 / Android 0.3.2** — stronger completion and clarification rules
  for the planner, a generalized repeated-action/recurring-screen loop guard
  that stops runaway tasks and asks for guidance, and more detailed failure
  errors from failed commands. Windows-only change; Android APK is unchanged.
- **0.7.1.1 / Android 0.3.2** — fixes a correction/restart race where the old
  run's delayed force-kill could terminate the replacement run with exit code
  15. Android 0.3.2 adds pull-to-refresh for Live Response and Recent and
  defaults a bare Tailscale `100.x:8788` address to `http://`.
- **0.7.1.0 / Android 0.3.1** — Windows tasks have **No time limit** on by
  default, so long-running work is no longer cut off at 15 minutes. The old
  seconds limit remains available as an optional switch.
- **0.7.0.1 / Android 0.3.1** — Android Remote automatically moves a saved
  direct PC address from port 8787 to 8788 when the newer helper responds, and
  falls back to 8787 for older PC setups. Existing pairings are preserved; no
  PC CONNECTION field edit is needed.
- **0.7.0.0 / Android 0.3.0** — named custom OpenAI-compatible API providers
  with per-provider keys and connection tests; the Tailscale access helper now
  uses a separate external port (default 8788) so its proxy can bind at boot
  without colliding with Freefall's loopback server, with Windows Firewall
  kept tailnet-only.
- **0.6.0.0 / Android 0.3.0** — live response stream (spoken and written
  replies), background reply notifications while the app is running, fast-mode
  status and toggle in the phone app, redesigned Windows Behaviour settings.
- **0.5.0.0 / Android 0.2.0** — floating hold-to-talk button over other apps,
  draggable position, foreground-service notification, phone pairing preserved
  across upgrades.
- **0.4.0.0** — paired phone server, native Android client, pairing reset,
  authenticated status/text/voice/correction/stop API, Tailscale instructions.
