<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/freefall-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/freefall-logo-light.png">
    <img src="assets/freefall-logo-light.png" alt="Freefall" width="280">
  </picture>
  <br>
  for Windows &amp; Android
</h1>

<p align="center">
  <b>A native Windows tray app and Android phone remote for the open-source Freefall voice-and-screen agent.</b>
</p>

<p align="center">
  <a href="https://github.com/CIPHER-000/freefall-windows/releases/latest"><img src="https://img.shields.io/github/v/release/CIPHER-000/freefall-windows?style=flat-square" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Windows-10%2F11%20x64-0078D4?logo=windows" alt="Windows 10/11 x64">
  <img src="https://img.shields.io/badge/Android-8.0%2B-3DDC84?logo=android" alt="Android 8.0+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

<p align="center">
  <a href="https://github.com/CIPHER-000/freefall-windows/releases/latest/download/Freefall-Windows-Setup.zip"><img src="https://img.shields.io/badge/Download-Freefall%20for%20Windows-0078D4?style=for-the-badge&logo=windows" alt="Download Freefall for Windows"></a>
  <a href="https://github.com/CIPHER-000/freefall-windows/releases/latest"><img src="https://img.shields.io/badge/Download-Android%20APK-3DDC84?style=for-the-badge&logo=android" alt="Download the Android APK"></a>
</p>

> **Community fork.** Freefall was created by [Walid Boulanouar](https://github.com/walidboulanouar/freefall) and contributors. This repository keeps the upstream commit history and adds the Windows tray application, native Android remote and the related fixes. The original upstream documentation is kept in [UPSTREAM-README.md](UPSTREAM-README.md).

<p align="center">
  <img src="clients/windows-gui/screenshots/live-popover.png" width="360" alt="Freefall tray popover on Windows">
  <img src="clients/windows-gui/screenshots/settings-behaviour.png" width="420" alt="Redesigned Freefall Behaviour settings">
</p>

## What this fork adds

- **A real Windows desktop app.** The upstream Windows release is a terminal preview. This fork provides a tray icon, popover, onboarding, settings, Voice/push-to-talk and Live listening.
- **Native Android remote.** Send text or voice tasks from the phone, watch status and history, send corrections, and stop tasks. The PC still captures the screen and controls the mouse and keyboard.
- **A floating talk button.** Keep a draggable Freefall parachute over other Android apps; hold it to record, release to send. The full remote never has to open.
- **Live response stream.** A Live Response card on the phone shows your request, the agent's spoken (`say`) or written (`answer`) replies, and a completion line. If the agent ends with only a `done` summary, that summary is forwarded as the reply.
- **Background reply notifications.** While the Android app process is alive, replies also arrive as notifications, so you can use other apps.
- **Fast mode.** A switch on the phone and in Windows Behaviour settings skips the extra hosted safety-model call per action and lightens screen frames. It is an incremental speed win; the turn-based planner is still the main latency.
- **Phone PC-access control.** The phone shows whether the PC is in **Drive** (full PC access) or **Background** (one app only). If it is limited, tap the line to switch the PC to Drive without touching Windows.
- **Named custom API providers.** Settings > Models can save one or more OpenAI-compatible Chat Completions endpoints with their own provider name, base URL, model ID, API key and connection test. Each provider gets a unique Windows user-environment key variable; keys never go into the app's JSON settings.
- **No task time limit by default.** Long-running tasks can keep going for hours without the old 15-minute runtime cap; the old limit remains available as an optional switch.
- **Runaway-loop guard and clarification.** The planner is told to write `done` immediately when the requested result is achieved and to ask with `say` when it is unsure. Repeated actions that keep returning the screen to an earlier state now stop the run and ask the user for guidance.
- **Pull-to-refresh on Android.** Pull down at the top of the phone app to reload Live Response and Recent from the PC without restarting the app.
- **Scrollable Live Response feed.** The Android Live Response card scrolls independently so long agent replies can be read in full without moving the outer page or jumping to new content while you are reading.
- **Less stopping during help.** Touching the PC's mouse or keyboard now pauses/re-plans the current task instead of ending it. **Esc twice** or **Stop** is the explicit stop.
- **A complete installer.** `Freefall-Windows-Setup.zip` bundles the official upstream Windows core MSI, the patched Rust client, the tray app and the installed-brain patches. End users do not need Python or Rust.

## Install

### Windows

1. Download the [latest Windows setup ZIP](https://github.com/CIPHER-000/freefall-windows/releases/latest/download/Freefall-Windows-Setup.zip) and extract the whole archive.
2. Run `Setup.cmd` and accept the Windows administrator prompt. The setup installs the core if needed, the patched client, the tray app and shortcuts.
3. Start **Freefall** from the Start menu or the tray. Open **Settings > Models**, choose a provider and save its API key (DeepSeek is the default).
4. Pick a mode. **Drive** uses the real mouse and keyboard; **Background** works inside one target app (so the taskbar, browser tabs and other windows are unavailable); **Dry-run** only plans. The default mode can be changed in **Settings > Behaviour**. The phone shows the current access mode and can switch the PC to Drive with one tap.

Requirements: Windows 10 version 2004 or newer on x64, or Windows 11. The phone remote additionally needs Tailscale on the PC and phone. The full Windows guide is in [clients/windows-gui/README.md](clients/windows-gui/README.md).

### Android

1. On the PC, enable **Settings > Behaviour > Phone access**, then copy the pairing code (and note the port; default `8787`).
2. Install Tailscale on the PC and phone and sign in to the same tailnet. Either run the [Tailscale access helper](clients/android-remote/scripts/enable-tailnet-access.ps1) (also included in the Windows setup ZIP) as Administrator, or enable Tailscale Serve with `tailscale serve --bg 8787` and use the HTTPS address.
3. Download the APK from the [latest release](https://github.com/CIPHER-000/freefall-windows/releases/latest), install it, enter the PC address and pairing code, then press **Pair phone**.
4. Press **Show floating talk button** to keep the parachute over other apps. Allow display-over-other-apps and notifications when Android asks.

Requirements: Android 8.0 or newer. Full setup, controls, security notes and troubleshooting are in [docs/phone-remote.md](docs/phone-remote.md); the Android source and build notes are in [clients/android-remote/README.md](clients/android-remote/README.md).

<p align="center">
  <img src="docs/media/phone-live-response.png" width="300" alt="Freefall Remote Live Response card">
</p>
<p align="center"><sub>Live response card on Android — streaming replies and the Fast mode switch.</sub></p>

## Try it

- **PC voice:** Hold `Ctrl+Space` and speak a request. Release to send it. When a task asks for confirmation, use the inline Allow/Deny controls; if you do nothing, it declines. **Esc twice** stops everything.
- **Phone:** Type a task or hold-to-talk; while a task is running, sending another request is a correction. The Live Response card keeps the replies visible.
- **Floating button:** Hold the icon from any app, speak, and release. A short tap shows the hold-to-talk hint; drag it to move it. The button can be removed from the notification or from the app.
- **Live listening:** Turn it on in the tray app for an always-on microphone session; push-to-talk waits while it is active.

## Documentation

- [Windows tray app — features, build and known limits](clients/windows-gui/README.md)
- [Android remote — build and setup](clients/android-remote/README.md)
- [Phone remote guide — Tailscale, pairing, floating button, live responses](docs/phone-remote.md)
- [Release notes for 0.7.3.0](https://github.com/CIPHER-000/freefall-windows/releases/tag/windows-v0.7.3.0)
- [Upstream Freefall README](UPSTREAM-README.md)

## Status and limits

- Current release: **Windows 0.7.3.0** and **Android 0.3.4**.
- The planner path is still **turn-based**: screenshots are sent to the model, then commands are streamed back and executed. The next major speed step is a realtime/Skydive-class model path for a later release.
- Phone replies are text and notifications. Spoken phone replies are not implemented yet.
- Upstream macOS/Linux features and documentation remain in the upstream project; this fork's packaging and focus are Windows and Android.

## Development

The Windows tray app is in [clients/windows-gui](clients/windows-gui/README.md) and the Android app is in [clients/android-remote](clients/android-remote/README.md). Both guides cover building from source. The release ZIP is produced by `clients/windows-gui/package-release.ps1`; the Android APK is built with Gradle from the same folder.

## Credits and license

Freefall is by [Walid Boulanouar](https://github.com/walidboulanouar/freefall) and contributors. The upstream project, history and documentation are preserved here under the [MIT License](LICENSE). This fork's Windows tray app, Android remote, patches and documentation are additions to that work.
