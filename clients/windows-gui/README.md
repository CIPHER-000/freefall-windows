# Freefall for Windows — tray companion

<p>
  <img src="screenshots/live-popover.png" width="360" alt="Freefall tray popover with Live listening on and Guide mode selected">
  <img src="screenshots/annotations.png" width="620" alt="Illustration of Freefall's on-screen annotations, pointer companion and answer card">
</p>

This folder is the native Windows tray app that the stock Windows preview does
not ship. It wraps the existing Freefall brain and Rust Windows client with the
parts Mac users get from the menu-bar app:

- a **system-tray icon** and a popover with an ask field, mode picker and
  current-task card;
- **Dry-run**, **Background**, opt-in **Drive** and **Guide** modes;
- a **target-app picker** for Background mode (or "last active app");
- **hold-to-talk** (`Ctrl+Space` by default) with DeepSeek speech-to-text,
  microphone selection and optional spoken replies;
- **fast mode** by default: local safety checks, no extra hosted decision call
  per action, and smaller/fresher screen frames;
- **user takeover that resumes**: touching the mouse or keyboard while a task
  runs pauses it and re-plans; only **Esc twice** or Stop ends the task;
- **phone floating talk button**: the Android client can keep a draggable
  Freefall button over other apps; hold it to talk without opening the app;
- **live phone responses**: the agent's `say` and written `answer` replies are
  streamed to a Live Response card in the Android app, with background reply
  notifications while the app is running;
- **phone fast-mode control**: the Android app shows the PC's fast-mode state
  and can toggle it (the PC brain restarts to apply it);
- **Live listening**: an always-on microphone mode that detects speech locally,
  transcribes with DeepSeek, and sends requests without holding a key. It pauses
  while replies are spoken and queues the next request while a task is running;
- **on-screen annotations and a pointer companion**: boxes, circles, ellipses,
  arrows, lines, freehand strokes, step badges, labels, cards, answer cards,
  erase/clear, and a pointer marker that follows the action target;
- an **inline Allow / Deny card** inside the popover with the brain's countdown
  for sending, deleting, paying, closing and other steps the safety gate asks
  about;
- **multi-monitor support**: full-screen sessions use the target window's
  display, the display under the pointer, or a fixed display chosen in Settings;
- the brain's **live planned steps**, action results and a recent-history list;
- a first-run welcome, a settings window (models, key, voice, safety, privacy)
  and a small non-activating **status pill** over the desktop;
- all its windows are excluded from Windows screen capture, so Freefall does
  not capture its own popover, annotations or pointer companion.

It reuses the installed Freefall Windows core (`bin\freefall-windows.exe` and
`brain\python\python.exe`), so the planner is whatever you configure in
Settings. The setup this was built for uses DeepSeek for planning, safety
judgments and speech-to-text.

## Requirements

- Windows 10 2004+ or Windows 11, x64
- The official Freefall Windows preview MSI (v0.3.0), or the release bundle that
  installs it for you
- Python 3.11+ for building the tray app
- Rust stable with the MSVC target and the Visual Studio C++ build tools to
  build the patched client (optional if you already have that binary)

## Build

From this folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean Freefall.spec
```

or run `.\build.ps1`. The result is `dist\Freefall\Freefall.exe`.

The tray app needs the Rust client built from this tree because that build adds
Drive consent, interactive confirmations and live step output. With the MSVC
toolchain installed:

```powershell
cd ..\..
$env:CARGO_TARGET_DIR = "C:\ft"
cargo build --locked --release --manifest-path clients\Cargo.toml -p freefall-windows --bin freefall-windows
```

The binary is then `C:\ft\release\freefall-windows.exe`. (Without
`CARGO_TARGET_DIR`, use `clients\target\release\freefall-windows.exe`.)
The tray app advertises the `draw` capability and uses `--display` for the
selected monitor; both are included in this build.

## Install

For end users, download the Windows release ZIP from the repository's releases
page and run `Setup.cmd`. The bundle contains the official Freefall Windows MSI,
the tray app, the patched client, the brain fast-path fix, the Windows
user-takeover patch and the core files for named custom API providers. It installs the
core if needed, puts the tray app under `C:\Program Files\Freefall\gui`, points
the Start menu and desktop shortcuts at it, and starts Freefall.

From this source folder, run the developer installer from an elevated
PowerShell. This replaces the installed client with the patched one, applies the
Windows fast-path fix, takeover patch and custom-provider core files to the
installed Python brain, copies the tray app to
`<Program Files>\Freefall\gui`, and points the Start menu's **Freefall**
shortcut at the tray app. A **Freefall (terminal preview)** shortcut is kept for
the original command-line flow.

```powershell
.\install.ps1 -ClientExe C:\ft\release\freefall-windows.exe -DesktopShortcut
```

Add `-StartWithWindows` to also create a Startup shortcut that launches the tray
app hidden at sign-in. Pass `-NoLaunch` if you do not want the installer to
start the app when it finishes.

The official MSI must be installed first. Its uninstaller does not know about
the extra `gui` folder or the patched client/brain files.

## Use

1. Start **Freefall** from the Start menu (or sign in with the Startup shortcut).
   The first launch shows a short welcome and consent screen. The welcome
   accepts a model key already saved in the Windows user environment, or opens
   Models settings to add one.
2. Left-click the tray icon to open the popover. Type a task and press Enter.
   In **Dry-run** nothing is clicked; **Background** acts inside the selected
   app while your pointer stays put; **Drive** moves your real mouse and types
   real keys; **Guide** answers, points and draws without acting. When the
   popover closes, a small floating Freefall button stays on top; click it to
   reopen the popover and drag it to move it. The popover header has
   **Minimize** (hide it to the floating button) and **Close** (quit Freefall)
   buttons.
3. Hold **Ctrl+Space** from any app to talk. Release to transcribe and send.
   Click the microphone in the popover to start/stop by hand too. The shortcut
   and microphone are configurable in Settings > Voice.
4. Click **Live** in the popover header, or **Start Live listening** in the tray
   menu, to keep listening without holding a key. Say "stop" or "cancel" to stop
   the current task; click **Live** again to stop listening. Push-to-talk is
   disabled while Live is on.
5. **Esc twice** stops a running task. The popover's **Stop** button does the
   same (first declining any pending confirmation). When a step needs approval,
   Freefall shows an Allow/Deny card in the popover; if you do nothing it is
   declined. Settings > Behaviour has an explicit **Auto-approve every safety
   confirmation** switch that skips those cards while it is on; it is off by
   default and is dangerous, because it also approves sends, deletes and closes.
   The popover hides while a task runs so it cannot cover the target app; if it
   was open when the task started it returns with the result. Planning turns
   have **no fixed cap** by default; the task-time limit is off by default.
   The repetition guard, safety checks and **Esc twice** still stop a run.
   The planner is also told to stop immediately when the requested result is
   achieved and to ask with `say` when it is unsure; a repeated action that
   keeps returning the screen to an earlier state stops the run and asks for
   guidance instead of looping.
   While a task is
   working, hold the talk shortcut to speak a correction: releasing stops that
   run and re-plans from the current screen with the original task plus your
   correction. Saying only "stop" or "cancel" stops it without re-planning.
   With **Live** listening on, "stop" or "cancel" stops the task and other
   speech waits for the next one.

If you touch the mouse or keyboard while a task is working, Windows reports a
takeover. The current action is released and the planner re-checks the screen;
the task does not end. If you are still busy, it waits briefly and tries again.
**Esc twice** (or **Stop**) is the explicit stop.

### Settings

- **Models** — provider, model, and API key. Keys are saved as Windows user
  environment variables (for example `DEEPSEEK_API_KEY`) and are never written
  to the app's JSON settings file. Switching providers clears the key field, so
  a key cannot be applied to the wrong provider.
  The **Custom API Provider** option saves one or more named endpoints. Each
  gets its own model ID, unique API-key variable and Windows user environment
  variable, so profiles never overwrite each other. Freefall sends an
  OpenAI-compatible **Chat Completions** request to
  `<API base URL>/chat/completions`, so the endpoint must accept that request
  shape and OpenAI image content parts (the planner sends screenshots). Extra
  authentication headers, a different API shape, or servers that do not accept
  images need an adapter of their own. Remote base URLs must use `https://`;
  loopback addresses may use `http://`. Credentials are not accepted inside the
  base URL. **Test connection** sends one small non-streaming Chat Completions
  request with the current profile and key. Removing a provider clears its
  saved API-key variable and consent; changing the endpoint, model, or display
  name requires consent again, and the next task asks for it.
- **Voice** — talk shortcut, microphone, spoken replies.
- **Behaviour** — default mode, task time limit (off by default; tasks run until
  finished or stopped), the floating status pill,
  fast mode (local safety checks and lighter frames), and the Drive-mode,
  auto-approve and no-turn-limit switches, plus the full-screen capture display
  (automatic, or a specific monitor), and the floating-button switch and
  phone-access controls. The Behaviour page uses grouped cards, readable
  light-mode contrast and switch controls instead of the old raw checkboxes.
- **Privacy** — what each provider receives, and a button to forget accepted
  recipients. The tray app's own state is in `%USERPROFILE%\.freefall\windows-gui.json`.
- **About** — brain status, install path and the last brain notes.

### Phone remote (Android)

The native Android client is in [`clients/android-remote`](../android-remote/README.md).
It can send text or spoken tasks, send a correction while a task is running,
show recent history, stop the task, and keep a **floating hold-to-talk button**
over other apps. Its **Live response** card streams the agent's spoken and
written replies back to the phone, and it shows a **Fast mode on PC** switch.
It also shows the PC's access mode; if the PC is in Background mode (one shared
app only), tap the access line to switch it to Drive for the taskbar, tabs and
other windows. Screen capture and computer control remain on the PC.

The complete setup, controls, security notes and troubleshooting guide is
[`docs/phone-remote.md`](../../docs/phone-remote.md).

1. In **Settings > Behaviour > Phone access**, enable phone access. The server
   listens only on `127.0.0.1`; note the port (default `8787`) and pairing code.
2. Install Tailscale on this PC and on the phone and sign in to the same
   account. That gives access away from home without opening a router port.
3. Recommended: enable **Tailscale Serve** for your tailnet, then from an
   **Administrator** terminal run `tailscale serve --bg 8787`. Use the
   `https://<pc>.<tailnet>.ts.net` address shown by `tailscale serve status`.
   If Serve is not enabled, run the included `enable-tailnet-access.ps1` helper
   as Administrator. It exposes the loopback server on an external port (default
   8788) and allows that port only from `100.64.0.0/10`; use
   `http://<pc-tailscale-ip>:8788`. Keep Windows Firewall enabled so only
   Tailscale devices can reach it. Tailscale still encrypts that connection.
   HTTPS Serve is preferred.
4. Install the APK, enter the address and pairing code, and press Pair.

The pairing code can be reset in the same settings section; that immediately
invalidates all paired phones. Do not forward the server port to the internet.
The phone's requests require the token returned by pairing; the HTTP server is
rate-limited on wrong pairing codes.

With **fast mode** off, the **safety check** uses the planner's provider through Freefall's structured
decision API whenever the planner has a working key. That provider already
receives the screen for planning, so no new company gets it. With a local
planner or no key, the offline heuristic is used instead. The offline heuristic
is also the floor for any structured answer it cannot parse. **Fast mode** on
uses that local heuristic for every action instead, skipping the extra model
call; turn it off when you want the strict hosted safety check.

### What this adds to the stock Windows core

- `clients/core`: `--drive-consent`, `--confirm-ui` with a `confirm-request`
  JSON line and a yes/no line on stdin, `--display N`, `--draw` with `draw:`
  overlay events (`line`, `ink`, `pointer`), `step:` output for each planned
  command and the `draw` capability in `session.create`.
- `src/freefall/safety/gate.py`: Windows UIA text fields (`role: "field"`) take
  the same one-line fast path as macOS fields, and bare numeric UIA automation
  ids do not block it. Sensitive field names, dialogs and secure fields are
  still not fast-pathed.
- `src/freefall/server/session.py` and `dispatch.py`: Windows mouse/keyboard
  takeover (including a stopped typing line) interrupts the planner and
  re-plans; it no longer marks the task stopped. Esc twice still stops.

### Known limits

- **Live** uses Freefall's DeepSeek speech-to-text plus the ordinary planner, not
  a realtime full-duplex speech provider. It pauses while replies are spoken
  (so it does not hear itself) and queues the next request during a running
  task. A barge-in while a reply is playing starts after the reply finishes.
- A full-screen task captures **one display**: automatic chooses the target
  window's display or the pointer's display, and Settings > Behaviour can pin
  one. A session does not stream several displays at once.
- Drawings are painted by the Windows tray app. Element-anchored shapes are
  placed when the command arrives and do not follow a window that moves later;
  answer cards are not clickable, and the model does not see its own drawings
  in screenshots (`draw.visible` is not advertised).
- The confirmation card is inline in the popover and stays open until answered
  or the countdown ends. The title bar and window decorations of other apps are
  still part of a full-screen capture.
- The tray app does not update Freefall itself.

## Development checks

`tests\drive_live_test.py` and `tests\run_drive_live.ps1` drive Freefall's
`freefall-fixture.exe` on a real desktop (Drive mode, Name field, hidden
password field, button). Set `FREEFALL_TEST_PROMPT` and
`FREEFALL_TEST_CONFIRM=allow|deny` to test steps that need approval.
`FREEFALL_TEST_MODE=guide` tests Guide drawing and `FREEFALL_TEST_LIVE=1`
tests the Live listening pipeline with a WAV file. The fixture path defaults to
`C:\ft\release\freefall-fixture.exe`; build it with:

```powershell
cargo build --locked --release --manifest-path clients\Cargo.toml -p freefall-windows --bin freefall-fixture
```

The app itself can be started without building an executable:

```powershell
.\.venv\Scripts\python.exe -m freefall_gui
.\.venv\Scripts\python.exe -m freefall_gui --tray
.\.venv\Scripts\python.exe -m freefall_gui --diagnose
```

Pure drawing-parser / display-selection tests:

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest tests\test_drawing.py -q
```
