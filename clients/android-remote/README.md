# Freefall Remote for Android

Native Android phone client for the Freefall Windows tray app. It sends text
tasks or recorded speech to the PC, can send a correction while a task is
running, shows the current PC state and recent history, and can stop the task.
It can also leave a floating hold-to-talk parachute button over other apps, so
you can talk to the PC without opening the full app. A **Live response** card
streams the agent's spoken and written replies back from the PC, and shows a
fast-mode switch for the PC.

The client is a thin remote. Freefall's screen capture, model planning and
mouse/keyboard control stay on the PC. The phone only talks to the PC app's
phone server.

## Requirements

- Android 8.0 (API 26) or newer.
- The Freefall Windows tray app with **Settings > Behaviour > Phone access**
  enabled.
- A private way to reach the PC. The recommended setup is
  [Tailscale](https://tailscale.com/) on both the PC and phone, signed in to the
  same tailnet.
- A DeepSeek API key on the PC for spoken tasks.

## Build

Requirements: JDK 17, Android SDK platform 34 and build-tools 34.0.0, and
Gradle 8.7. The project includes a Gradle wrapper.

```powershell
$env:JAVA_HOME = "C:\Android\jdk\jdk-17.0.21.1+2"
$env:ANDROID_HOME = "C:\Android\sdk"
.\gradlew.bat assembleRelease
```

The APK is written to `app\build\outputs\apk\release\app-release.apk`. It is
signed with this machine's Android debug key for sideloading; `assembleDebug`
produces a debug-signed build at `app\build\outputs\apk\debug\app-debug.apk`.

Install it over USB debugging:

```powershell
adb install -r -g Freefall-Remote-Android-0.3.4.apk
```

`-g` grants the microphone permission at install time.

## Connect

1. On the PC, open Freefall **Settings > Behaviour > Phone access**. Enable it,
   note the local port (default `8787`) and copy the **pairing code**.
2. Install Tailscale on the PC and phone and sign in to the same account.
3. Recommended: enable Tailscale Serve for your tailnet and run it once on the
   PC from an **Administrator** terminal:

   ```powershell
   tailscale serve --bg 8787
   ```

   Use the HTTPS address shown by `tailscale serve status`, for example
   `https://my-pc.tailnet-name.ts.net`.
   If Serve is not enabled on your tailnet, you can instead make the loopback
   server reachable from devices on the tailnet. For example, on the PC:

   ```powershell
   clients\android-remote\scripts\enable-tailnet-access.ps1
   ```

   Run that from an Administrator PowerShell. It exposes the local server on
   an external port (default `8788`) and prints the URL, usually
   `http://100.x.y.z:8788`. The firewall rule allows only `100.64.0.0/10`;
   keep Windows Firewall enabled. This is still inside Tailscale's encrypted
   tunnel, but prefer the HTTPS Serve address when available.
   Android Remote 0.3.4 automatically uses `:8788` when a saved direct address
   is on `:8787` and the newer helper answers; it falls back to `:8787` for PCs
   still running the older helper. No PC CONNECTION edit is needed, and updating
   the APK keeps the existing pairing. A bare Tailscale address such as
   `100.x.y.z:8788` now defaults to `http://`; use `https://` only for a
   Tailscale Serve `.ts.net` address.
4. Install the APK on the phone. Enter the address and pairing code, then press
   **Pair phone**.
5. Type a task or hold **Hold to talk**. While a task is running, sending a
   task from the phone is treated as a correction: the PC stops that run and
   re-plans from the current screen.

## Floating talk button

1. Press **Show floating talk button** in the app.
2. Grant **Display over other apps** and the microphone/notification permissions
   when Android asks.
3. The blue Freefall parachute stays above other apps. Drag it to move it.
   **Hold** to record (it turns red), release to send the audio to the PC.

The button runs in a foreground service with a low-priority notification. Use
**Hide** in that notification or **Hide floating talk button** in the app to
remove it. Android may display a microphone privacy indicator while the button
is enabled; Freefall only records while the button is held. On Xiaomi/MIUI,
autostart may also be needed if the manufacturer kills the service after the
screen sleeps.

Required permissions: microphone, notifications, and display over other apps.
The app requests these the first time you enable the floating button. The app
keeps the same pairing token when upgraded over an older version.

## Live responses

With the app connected to Freefall for Windows 0.6.0.0 or newer, a
**LIVE RESPONSE** card stays connected to the PC over an authenticated
Server-Sent Events stream. It shows your request, the agent's `say` or `answer`
reply as it arrives, and a small completion/failure line. Recent messages are
replayed when the app reconnects.

Pull down at the top of the page to refresh immediately. This reloads the
current state and Recent list, clears and rebuilds the Live Response card from
the PC's recent response feed, and reconnects the stream if it was stuck. A
small indicator at the top shows Refreshing while it works.

The Live Response card is an independent scrolling feed. Drag inside it to
read older or newer replies without moving the outer page. If you are reading
older replies, newly arriving responses are added without jumping your
position; when you are at the bottom it follows the newest replies.

The line under the status shows the PC's access mode. **PC access: Full (Drive
mode)** means Freefall can use the taskbar, browser tabs and any window.
**Background** means it can only work inside one shared app; **Dry-run** and
**Guide** do not act. If access is limited, tap that line to switch the PC to
Drive mode. This requires **Allow Drive mode** on the PC. Phone tasks cannot
open or close browser tabs, click the taskbar, or use other windows while the
PC is in Background mode.

If the app is in the background, replies also arrive as Android notifications
(notifications must be allowed). The stream runs while the app process is alive;
the floating talk button's foreground service helps keep it alive while you use
other apps.

The same card contains a **Fast mode on PC** switch. It mirrors the PC's
Settings > Behaviour > Speed value and restarts the PC brain. The switch is
disabled while a task is running; stop the task before changing it.

## Security

- The PC server listens on `127.0.0.1` only. Do not forward its port from your
  router or expose it directly to the internet.
- Every endpoint except pairing requires the long-lived token returned by a
  successful pairing. The pairing code can be reset in Freefall's settings,
  which invalidates all already-paired phones.
- Tailscale Serve provides HTTPS and limits access to devices in your tailnet.
  The phone should be connected to Tailscale whenever it is away from the PC.
- If you use a plain `http://` private address instead (for example a
  Tailscale IP), the traffic is still inside the encrypted Tailscale tunnel,
  but prefer the HTTPS Serve address.
- Pairing is rate-limited: repeated wrong codes lock pairing for a few minutes.

## Files

- `MainActivity.java` — single-activity UI, pairing, polling, text/voice
  submission, stop.
- `AndroidManifest.xml` — internet and microphone permissions.
- `app/build.gradle` — Android application module (Java, no third-party
  dependencies).
- `scripts/enable-tailnet-access.ps1` — administrator helper for the direct
  Tailscale-IP path.

See the [phone remote guide](../../docs/phone-remote.md) for full setup,
controls, security and troubleshooting.
