# LinkedIn post draft — Freefall phone remote

## Main post

I just gave my computer-use agent a phone line.

Freefall is an open-source voice + screen agent: it sees the screen, understands the task, and uses the mouse and keyboard. I forked it, turned it into a Windows tray app, and built a native Android remote on top.

The part I care about: I can now be away from my desk, send a task from my phone, and watch it work on the PC. If it starts going sideways, I can send a correction and it re-plans from the current screen. I can also stop it, check status, and see recent history from the phone.

What went into this build:

- Native Android APK — no browser wrapper.
- Floating hold-to-talk button over other Android apps; the remote never has to open.
- Live response stream on the phone: spoken and written agent replies, answer cards, and background notifications.
- Pairing code + token authentication; the server listens only on localhost.
- Tailscale for encrypted access from anywhere, with no router port forwarding.
- Windows tray app with Drive/Background/Guide modes, voice, auto-approve opt-in, a floating launcher, a popover that hides while a task runs, and clear stop reasons.
- Removed the fixed planning-turn cap; safety and time guards remain.
- Phone controls for text tasks, hold-to-talk, corrections while a task is running, stop, status, and recent history.
- Touch the PC's mouse or keyboard and the task pauses/re-plans instead of ending; Esc twice or Stop is the explicit stop.
- Fast mode: local safety checks and lighter screen frames for lower action latency.
- Phone fast-mode switch and a redesigned Windows Behaviour settings page with readable light-mode cards and switches.

Demo attached: a task typed on my Android phone being executed in Notepad on my PC. It is a real-time excerpt from the session.

Install: Freefall for Windows and the Android APK are in the release:
https://github.com/CIPHER-000/freefall-windows/releases/tag/windows-v0.6.0.0

Setup and controls:
https://github.com/CIPHER-000/freefall-windows/blob/main/docs/phone-remote.md

Enable Phone access, pair once, and keep Tailscale connected on both devices.

Built on the open-source Freefall project by Walid Boulanouar. If you're shipping computer-use agents, I'd love to compare notes on what you'd add next.

#Freefall #AIAgents #ComputerUse #Android #Tailscale #OpenSource #BuildInPublic

## Media

Attach `docs/media/phone-remote-demo.mp4` (15 seconds, real-time excerpt).
Optional caption on the video post: "Sent from my Android phone · Freefall + Tailscale"

## Short version

I gave my open-source computer-use agent a phone remote.

Freefall now runs as a Windows tray app, and I built a native Android client for it. From my phone I can send a task, talk to it, correct a running task, and stop it — while the PC captures the screen and does the work. Tailscale handles access from anywhere, with no router port forwarding.

Demo attached: a task typed on my phone, executed in Notepad on my PC.

Setup guide and install: https://github.com/CIPHER-000/freefall-windows

#Freefall #AIAgents #ComputerUse #Android #Tailscale #OpenSource
