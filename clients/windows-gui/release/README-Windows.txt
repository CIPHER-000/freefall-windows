Freefall for Windows - tray app release
========================================

This is a Windows desktop port of the Freefall voice and screen agent.
Upstream's Windows release is a terminal preview; this fork adds a native
desktop/tray app, Live listening, Guide annotations, a pointer companion,
multi-monitor capture selection, inline confirmations and named custom
OpenAI-compatible API providers.

Quick install
-------------

1. Extract the whole ZIP into a folder.
2. Double-click Setup.cmd. Accept the Windows administrator prompt.
3. Let the installer finish. It installs the official Freefall Windows preview
   core if needed, then installs the tray app and shortcuts.

Setup.cmd launches Install-Freefall-Windows.ps1 with the needed permissions.
You can also run that script from an elevated PowerShell:

  powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-Freefall-Windows.ps1

Add -NoLaunch, -NoDesktopShortcut or -StartWithWindows if you want those
options.

What it installs
----------------

- C:\Program Files\Freefall\gui\Freefall.exe  (the tray app)
- C:\Program Files\Freefall\bin\freefall-windows.exe  (patched client)
- C:\Program Files\Freefall\brain\...\safety\gate.py  (Windows field fix)
- C:\Program Files\Freefall\brain\...\freefall\...  (Windows custom-provider
  support in the core)

The Start menu and desktop shortcuts launch the tray app. The old terminal
flow stays available as "Freefall (terminal preview)".

Phone remote (optional)
-----------------------

The same ZIP includes `enable-tailnet-access.ps1` (or find it in
clients\android-remote\scripts in the source tree). With Tailscale installed
and connected on the PC, run it from an Administrator PowerShell. It exposes
the local server on an external port (default 8788) and prints the PC's
Tailscale URL, usually http://100.x.y.z:8788. A Windows Firewall rule limits
that port to Tailscale addresses; keep it enabled. Use that URL with the
pairing code from Freefall > Settings > Behaviour > Phone access; install the
latest Freefall Remote APK from the GitHub release. Tailscale Serve with HTTPS
is still the preferred phone path when available.

Using it
--------

- Click the tray icon to open the popover and type a request.
- Hold Ctrl+Space to talk from any app.
- Click Live (or tray menu > Start Live listening) for always-on listening.
  Say "stop" or "cancel" to stop the current task.
- Use Guide mode for answers, arrows, circles, boxes, labels and cards drawn
  on screen, with a pointer companion.
- Dry-run only plans. Background acts inside the chosen app. Drive uses your
  real mouse and keyboard and asks for confirmation on sensitive steps.
- When Freefall needs your OK, the Allow/Deny card appears in the popover.
- Esc twice stops a running task.

The first run asks for agreement and uses the API key already saved in your
Windows user environment (DeepSeek is the default). Settings > Models can add
or change the provider key.

Notes
-----

- DeepSeek key: put DEEPSEEK_API_KEY in your user environment or save it in
  Settings > Models. The app never writes the key to its settings file.
- Settings > Models > Custom API Provider adds named endpoints. They must
  speak the OpenAI Chat Completions API (including image content parts for the
  screen planner) and have their own saved API key. Remote base URLs must be
  https://; loopback servers may use http://.
- Live listening uses DeepSeek speech-to-text plus the ordinary planner. It
  pauses while spoken replies play and queues the next request during a task.
- A full-screen task captures one display at a time. Settings > Behaviour lets
  you choose a display or leave it automatic.
- The Windows binaries are not code-signed; SmartScreen may ask for confirmation.
- Upstream license and copyright: see LICENSE.txt. Upstream project:
  https://github.com/walidboulanouar/freefall
 - Source and build instructions: https://github.com/CIPHER-000/freefall-windows
