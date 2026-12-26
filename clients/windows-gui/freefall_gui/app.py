"""The Freefall tray application for Windows."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QMessageBox,
    QSystemTrayIcon,
)

from . import APP_ID, APP_NAME, __version__, paths
from .backend import BrainManager, Install, Task, TaskRunner
from .custom_providers import CUSTOM_PROVIDER_ID
from .drawing import DrawingOverlay
from .launcher import FloatingLauncher
from .live import LiveListener
from .onboarding import WelcomeDialog
from .overlay import StatusOverlay
from .popover import NOISY_WINDOWS, Popover, short_title
from .remote import PhoneServer
from .settings import MODES, Settings, add_history, load_history, load_settings, save_settings
from .settings_dialog import ConsentDialog, SettingsDialog
from .theme import Palette, apply_theme
from .voice import HotkeyListener, Recorder, Speaker, VoiceError, transcribe_with_deepseek
from .winenv import (
    delete_user_env,
    display_for_cursor,
    display_for_window,
    displays,
    foreground_window,
    read_user_env,
    set_app_user_model_id,
    single_instance_mutex,
    write_user_env,
)


LOG = logging.getLogger("freefall.gui")
KEY_NEEDED = re.compile(r"needs ([A-Z0-9_]+), which is not (?:set|saved)")
_RESPONSE_COMMAND = re.compile(r"^(say|answer)\b(.*)$", re.S)
_QUOTED = re.compile(r'"((?:\\.|[^"\\])*)"', re.S)


def setup_logging() -> None:
    try:
        handler = RotatingFileHandler(
            paths.log_path(), maxBytes=500_000, backupCount=2, encoding="utf-8"
        )
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


class TranscriptionBridge(QObject):
    done = Signal(str)
    failed = Signal(str)

    def transcribe(self, pcm: bytes, seconds: float, key: str) -> None:
        def worker() -> None:
            try:
                text = transcribe_with_deepseek(pcm, seconds, key)
            except Exception as exc:  # noqa: BLE001 - every failure belongs in the popover
                self.failed.emit(str(exc))
                return
            self.done.emit(text)

        threading.Thread(target=worker, name="freefall-transcribe", daemon=True).start()


class FreefallController(QObject):
    """Wires the tray, popover, voice, settings and the installed Freefall core."""

    def __init__(self, app: QApplication, install: Install | None, *, show_on_launch: bool = True):
        super().__init__()
        self.app = app
        # The tray app lives on after the popover, settings or a confirmation
        # dialog closes; only Quit in the tray menu ends it.
        self.app.setQuitOnLastWindowClosed(False)
        self.install = install
        self.settings: Settings = load_settings()
        if self.settings.ensure_phone_credentials():
            save_settings(self.settings)
        self.history: list[dict] = load_history()
        self.last_foreign: dict[str, Any] | None = None
        self._show_on_launch = show_on_launch
        self._quitting = False
        self._shut = False
        self._dialog_open = False
        self._voice_active = False
        self._transcribing = False
        self._voice_mode: str | None = None
        self._voice_target: str | None = None
        self._voice_redirect: tuple[str, str, str | None] | None = None
        self._redirect_pending: tuple[str, str, str | None] | None = None
        self._hotkey_error = ""
        self._brain_note = ""
        self._startup_done = False
        self._pending_confirm_id: str | None = None
        self._show_popover_after_task = False
        self._response_seen: set[str] = set()

        self.brain = BrainManager(install, self.settings, self) if install else None
        self.tasks = TaskRunner(install, self) if install else None
        self.recorder = Recorder()
        self.speaker = Speaker()
        self.transcriber = TranscriptionBridge(self)
        self.hotkeys = HotkeyListener(self.settings.hotkey, self)
        self.overlay = StatusOverlay()
        self.drawings = DrawingOverlay()
        self.popover = Popover(self)
        self.phone = PhoneServer(self)
        self.phone.start()
        self._listen_timeout = QTimer(self)
        self._listen_timeout.setSingleShot(True)
        self._listen_timeout.timeout.connect(self.stop_listening)
        self._fg_timer = QTimer(self)
        self._fg_timer.setInterval(500)
        self._fg_timer.timeout.connect(self._track_foreground)
        self._fg_timer.start()

        self.tray: QSystemTrayIcon | None = None
        self.tray_menu = None
        self.tray_status_action = None
        self.tray_live_action = None
        self._live_active = False
        self._live_pending_text = ""
        self.live_listener: LiveListener | None = None
        self._tray_icon = QIcon(str(paths.resource("freefall.ico")))
        if self._tray_icon.isNull():
            self._tray_icon = QIcon(str(paths.resource("icon.png")))
        self._tray_last_activation = 0.0
        self.app.setWindowIcon(self._tray_icon)
        self._build_tray()
        launcher_position = None
        if self.settings.launcher_x >= 0 and self.settings.launcher_y >= 0:
            launcher_position = (int(self.settings.launcher_x), int(self.settings.launcher_y))
        self.launcher = FloatingLauncher(self._tray_icon, position=launcher_position)
        self.launcher.clicked.connect(self.show_popover)
        self.launcher.moved.connect(self._launcher_moved)
        self._connect()
        self._update_status("Starting", Palette.amber)
        if self.brain is not None:
            self.brain.start()
        else:
            self._update_status("Not installed", Palette.red)
            self.popover.set_banner(
                "The Freefall Windows preview is not installed. Run the Freefall installer, then open this app again.",
                action="dismiss",
            )
        QTimer.singleShot(260, self._startup_ui)
        QTimer.singleShot(700, self._sync_launcher)

    # ------------------------------------------------------------------ modes
    @property
    def available_modes(self) -> list[tuple[str, str, str]]:
        return list(MODES)

    @property
    def task_busy(self) -> bool:
        return self.tasks is not None and self.tasks.running

    @property
    def brain_ready(self) -> bool:
        return self.brain is not None and self.brain.ready

    # ------------------------------------------------------------- phone remote
    def remote_state(self) -> dict[str, Any]:
        task = self.tasks.task if self.tasks is not None else None
        current = None
        if self.task_busy and task is not None:
            current = {
                "text": task.text,
                "mode": task.mode,
                "actions": task.ok_count,
                "seconds": round(task.elapsed, 1),
            }
        return {
            "ready": self.brain_ready,
            "busy": self.task_busy,
            "mode": self.settings.mode,
            "voice": bool(read_user_env("DEEPSEEK_API_KEY")),
            "fast_mode": bool(self.settings.fast_mode),
            "current": current,
            "history": self.history[:8],
        }

    def remote_set_fast_mode(self, enabled: bool) -> dict[str, Any]:
        if self.task_busy or self._voice_active or self._transcribing or self._dialog_open:
            return {"ok": False, "error": "Finish the current task or close Settings on the PC first."}
        enabled = bool(enabled)
        if enabled == self.settings.fast_mode:
            return {"ok": True, "fast_mode": enabled, "restarting": False}
        self.settings.fast_mode = enabled
        save_settings(self.settings)
        if self.brain is not None:
            self.brain.settings = self.settings
            self.retry_brain()
        return {"ok": True, "fast_mode": enabled, "restarting": True}

    def remote_set_mode(self, mode: str) -> dict[str, Any]:
        """Let the paired phone enable Drive (full PC) access.

        The phone app deliberately cannot select Background or Guide, which
        need the PC's target-app picker.  This is the fix for a phone task that
        kept hitting off_target_window because the PC default was Background.
        """
        mode = (mode or "").strip().lower()
        if mode != "drive":
            return {"ok": False, "error": "The phone can only enable Drive mode (full PC access)."}
        if self.task_busy or self._voice_active or self._transcribing or self._dialog_open:
            return {"ok": False, "error": "Finish the current task or close Settings on the PC first."}
        if not self.settings.drive_allowed:
            return {
                "ok": False,
                "error": "Drive mode is off. Enable Allow Drive mode in Freefall Settings on the PC first.",
            }
        if self.settings.mode != "drive":
            if not self.request_mode("drive"):
                return {"ok": False, "error": "Could not switch the PC to Drive mode."}
            self.popover.set_settings_changed()
            LOG.info("phone switched the PC to Drive mode")
        return {"ok": True, "mode": "drive"}

    def remote_submit(self, text: str) -> dict[str, Any]:
        text = " ".join((text or "").split())[:20000]
        if not text:
            return {"ok": False, "error": "the task is empty"}
        if self.task_busy:
            task = self.tasks.task if self.tasks is not None else None
            if task is None:
                return {"ok": False, "error": "Freefall is busy"}
            prompt = self._redirect_prompt(task.text, text)
            self._redirect_pending = (prompt, task.mode, task.target)
            LOG.info("phone redirect: %s", short_title(text, 160))
            self.stop_task()
            return {"ok": True, "redirected": True}
        if not self.brain_ready:
            return {"ok": False, "error": "the Freefall brain is not ready"}
        if not self.settings.has_consent(voice=self.settings.asr_key_present()):
            return {"ok": False, "error": "approve Freefall's disclosure once on the PC first"}
        LOG.info("phone task: %s", short_title(text, 160))
        accepted = self.submit_text(text)
        if not accepted:
            return {"ok": False, "error": "could not start the task"}
        return {"ok": True, "redirected": False}

    def remote_stop(self) -> dict[str, Any]:
        self._redirect_pending = None
        if self.task_busy:
            LOG.info("phone stop")
            self.stop_task()
            return {"ok": True, "stopped": True}
        return {"ok": True, "stopped": False}

    def tray_rect(self) -> QRect:
        if self.tray is None:
            return QRect()
        try:
            geometry = self.tray.geometry()
            return geometry if geometry.isValid() else QRect()
        except Exception:
            return QRect()

    # ------------------------------------------------------------------ tray
    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            LOG.warning("No system tray available")
            return
        tray = QSystemTrayIcon(self._tray_icon, self)
        tray.setToolTip(f"Freefall {__version__}")
        menu = tray.contextMenu() or self._make_menu()
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        tray.messageClicked.connect(self.show_popover)
        tray.show()
        self.tray = tray

    def _make_menu(self):
        from PySide6.QtWidgets import QMenu

        menu = QMenu()
        open_action = menu.addAction("Ask Freefall")
        open_action.triggered.connect(lambda: self.show_popover())
        status = menu.addAction("Starting…")
        status.setEnabled(False)
        live_action = menu.addAction("Start Live listening")
        live_action.triggered.connect(lambda: self.toggle_live())
        self.tray_live_action = live_action
        menu.addSeparator()
        settings = menu.addAction("Settings…")
        settings.triggered.connect(lambda: self.open_settings())
        restart = menu.addAction("Restart brain")
        restart.triggered.connect(lambda: self.retry_brain())
        menu.addSeparator()
        quit_action = menu.addAction("Quit Freefall")
        quit_action.triggered.connect(self.quit)
        self.tray_menu = menu
        self.tray_status_action = status
        return menu

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason not in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            return
        # Windows can deliver Trigger, DoubleClick and another Trigger for one
        # double click (especially from the hidden-icons flyout). Treat the
        # burst as one activation so it cannot open and immediately close.
        now = time.monotonic()
        if now - self._tray_last_activation < 0.45:
            return
        self._tray_last_activation = now
        self.toggle_popover()

    def toggle_popover(self) -> None:
        if self.popover.confirmation_open:
            self.show_popover()
            return
        if self.popover.isVisible():
            self.popover.hide()
        else:
            self.show_popover()

    def show_popover(self) -> None:
        self.popover.popup(self.tray_rect())

    def _launcher_moved(self, x: int, y: int) -> None:
        self.settings.launcher_x = int(x)
        self.settings.launcher_y = int(y)
        save_settings(self.settings)
        LOG.info("floating launcher moved to %s,%s", x, y)

    def _on_popover_visibility(self, _visible: bool) -> None:
        self._sync_launcher()

    def _sync_launcher(self) -> None:
        """Show the floating launcher whenever the popover is not on screen."""
        if not hasattr(self, "launcher"):
            return
        visible = (
            bool(self.settings.show_launcher)
            and bool(self.settings.onboarded)
            and not self.task_busy
            and not self.popover.isVisible()
            and not self._dialog_open
            and not self._quitting
        )
        if visible:
            self.launcher.ensure_visible()
            self.launcher.show()
            self.launcher.raise_()
        else:
            self.launcher.hide()

    # --------------------------------------------------------------- signals
    def _connect(self) -> None:
        self.transcriber.done.connect(self._transcription_done)
        self.transcriber.failed.connect(self._transcription_failed)
        self.hotkeys.pressed.connect(self._hotkey_pressed)
        self.hotkeys.released.connect(self._hotkey_released)
        self.hotkeys.error.connect(self._hotkey_failed)
        if self.brain is not None:
            self.brain.state_changed.connect(self._brain_state_changed)
            self.brain.crashed.connect(self._brain_crashed)
            self.brain.notes_changed.connect(self._refresh_banner)
        if self.tasks is not None:
            self.tasks.started.connect(self._task_started)
            self.tasks.line.connect(self._task_line)
            self.tasks.confirm_requested.connect(self._confirm_requested)
            self.tasks.draw_event.connect(self._draw_event)
            self.tasks.finished.connect(self._task_finished)
            self.tasks.failed.connect(self._task_failed)
        self.hotkeys.start()
        self.popover.visibility_changed.connect(self._on_popover_visibility)

    def _startup_ui(self) -> None:
        if self._startup_done:
            return
        self._startup_done = True
        if not self._show_on_launch:
            return
        if not self.settings.onboarded:
            self.show_welcome()
        elif self.popover.isVisible():
            pass
        else:
            QTimer.singleShot(120, self.show_popover)

    # ------------------------------------------------------------------ status
    def _update_status(self, text: str, color: str) -> None:
        self.popover.set_status(text, color)
        if self.tray_status_action is not None:
            self.tray_status_action.setText(text)
        if self.tray is not None:
            self.tray.setToolTip(f"Freefall — {text} · {self.settings.label}")

    def brain_state_label(self) -> str:
        if self.brain is None:
            return "Not installed"
        return {
            "ready": "Ready",
            "starting": "Starting",
            "stopped": "Stopped",
            "error": "Not reachable",
        }.get(self.brain.state, self.brain.state.title())

    def brain_notes(self) -> list[str]:
        if self.brain is None:
            return ["Freefall's Windows preview is not installed."]
        return self.brain.notes() or ["No notes from the brain yet."]

    def privacy_summary(self) -> str:
        settings = self.settings
        voice = settings.asr_key_present()
        local = settings.info.local
        if local and voice:
            return "Planner local · Voice → DeepSeek"
        if local:
            return "Planner stays on this PC"
        if voice and settings.provider == "deepseek":
            return "Shared with DeepSeek when you ask"
        if voice:
            return f"{settings.label} + DeepSeek voice when you ask"
        return f"Shared with {settings.label} when you ask"

    # ------------------------------------------------------------------ brain
    def _brain_state_changed(self, state: str, detail: str) -> None:
        if state == "starting":
            self._brain_note = ""
            self._update_status("Starting", Palette.amber)
            self.popover.set_banner(None)
        elif state == "ready":
            if self.task_busy or self._voice_active or self._transcribing:
                self.popover.set_status("Ready" if not self.task_busy else "Working", Palette.green if not self.task_busy else Palette.blue)
            else:
                self._update_status("Ready", Palette.green)
            self._refresh_banner()
            LOG.info("brain ready: %s", self.settings.spec)
        elif state == "error":
            if self._live_active:
                self.stop_live("brain error")
            self._brain_note = detail
            self._update_status("Not reachable", Palette.red)
            self.popover.set_banner(self._short(detail) or "The Freefall brain is not reachable.", action="retry")
            LOG.warning("brain error: %s", detail.replace("\n", " ")[:300])
        elif state == "stopped":
            self._brain_note = ""
            if not self._quitting:
                self._update_status("Not connected", Palette.ink3)
                self._refresh_banner()

    def _brain_crashed(self, message: str) -> None:
        if self._live_active:
            self.stop_live("brain crashed")
        self._brain_note = message
        self._update_status("Not reachable", Palette.red)
        self.popover.set_banner(message, action="retry")
        LOG.warning("brain crashed: %s", message)

    @staticmethod
    def _short(text: str, limit: int = 320) -> str:
        cleaned = " ".join((text or "").split())
        return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"

    def _missing_key_from_notes(self) -> str:
        if self.brain is None:
            return ""
        for note in self.brain.notes():
            match = KEY_NEEDED.search(note)
            if match:
                return match.group(1)
        return ""

    def _refresh_banner(self) -> None:
        if self.brain is None:
            return
        if self.brain.state == "error":
            self.popover.set_banner(self._short(self._brain_note) or "The Freefall brain is not reachable.", action="retry")
            return
        if self.brain.state == "ready":
            missing = self._missing_key_from_notes()
            if missing:
                self.popover.set_banner(
                    f"{self.settings.label} needs {missing}. Add it in Settings to run tasks.", action="settings"
                )
                return
            if self._hotkey_error:
                self.popover.talk_hint.setText(self._hotkey_error)
            self.popover.set_banner(None)

    def retry_brain(self) -> None:
        if self.brain is None or self._quitting:
            return
        if self.task_busy:
            self._notify("Freefall", "Stop the current task before restarting the brain.", QSystemTrayIcon.MessageIcon.Warning)
            return
        if self._live_active:
            self.stop_live("brain restart")
        self.brain.settings = self.settings
        self.popover.set_banner(None)
        self._update_status("Starting", Palette.amber)
        self.brain.stop()
        QTimer.singleShot(320, lambda: self.brain and self.brain.start())

    # --------------------------------------------------------------- settings
    def complete_onboarding(self) -> None:
        self.settings.onboarded = True
        if self.settings.provider_key_present() or self.settings.info.local:
            self.settings.accept_consent(voice=self.settings.asr_key_present())
        save_settings(self.settings)
        write_user_env("FREEFALL_PROVIDER", self.settings.spec)
        self.popover.set_settings_changed()
        self._sync_launcher()

    def show_welcome(self) -> None:
        if self._dialog_open:
            return
        self._dialog_open = True
        self._sync_launcher()
        self.popover.set_modal_open(True)
        was_visible = self.popover.isVisible()
        if was_visible:
            self.popover.hide()
        dialog = WelcomeDialog(self)
        self._center(dialog)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._dialog_open = False
        self.popover.set_modal_open(False)
        if accepted:
            self.show_popover()
        QTimer.singleShot(250, self._sync_launcher)

    def open_settings(self, parent=None, from_onboarding: bool = False) -> bool:
        if self.task_busy or self._voice_active or self._transcribing:
            if not from_onboarding:
                QMessageBox.information(
                    None,
                    "Freefall",
                    "Finish the current task or voice request before opening Settings.",
                )
            return False
        was_visible = self.popover.isVisible()
        if not from_onboarding:
            self._dialog_open = True
            self._sync_launcher()
            self.popover.set_modal_open(True)
            if was_visible:
                self.popover.hide()
        dialog = SettingsDialog(self.settings, controller=self, parent=parent)
        if parent is None:
            self._center(dialog)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        if not from_onboarding:
            self._dialog_open = False
            self.popover.set_modal_open(False)
        if accepted:
            self._apply_settings(dialog)
        if not from_onboarding and was_visible:
            QTimer.singleShot(150, self.show_popover)
        QTimer.singleShot(250, self._sync_launcher)
        return accepted

    def _apply_settings(self, dialog: SettingsDialog) -> None:
        new = dialog.out_settings
        if self._live_active:
            self.stop_live("settings changed")
        provider = new.info
        if provider.env_var and new.provider != CUSTOM_PROVIDER_ID:
            if dialog.out_key:
                write_user_env(provider.env_var, dialog.out_key)
                os.environ[provider.env_var] = dialog.out_key
            elif dialog.out_remove_key:
                delete_user_env(provider.env_var)
                os.environ.pop(provider.env_var, None)
        for env_name, value in (getattr(dialog, "out_custom_keys", {}) or {}).items():
            write_user_env(env_name, value)
            os.environ[env_name] = value
        for env_name in getattr(dialog, "out_custom_remove_keys", set()) or set():
            delete_user_env(env_name)
            os.environ.pop(env_name, None)
        self.settings = new
        if self.settings.mode == "drive" and not self.settings.drive_allowed:
            self.settings.mode = "dry-run"
        save_settings(self.settings)
        self.phone.start()
        write_user_env("FREEFALL_PROVIDER", self.settings.spec)
        if self.brain is not None:
            self.brain.settings = self.settings
        try:
            self.hotkeys.set_hotkey(self.settings.hotkey)
        except ValueError as exc:
            LOG.warning("bad hotkey ignored: %s", exc)
        if not self.settings.show_overlay:
            self.overlay.hide_status()
        self.popover.set_settings_changed()
        self._sync_launcher()
        if self.brain is not None:
            self.brain.stop()
            self._update_status("Starting", Palette.amber)
            self.popover.set_banner(None)
            QTimer.singleShot(350, lambda: self.brain and self.brain.start())
        LOG.info("settings saved: provider=%s mode=%s voice=%s", self.settings.spec, self.settings.mode, self.settings.speak_replies)

    def request_mode(self, mode: str) -> bool:
        if mode not in {item[0] for item in MODES}:
            return False
        if mode == "drive" and not self.settings.drive_allowed:
            was_visible = self.popover.isVisible()
            self.popover.set_modal_open(True)
            if was_visible:
                self.popover.hide()
            previous_dialog = self._dialog_open
            self._dialog_open = True
            self._sync_launcher()
            box = QMessageBox(None)
            box.setWindowTitle("Allow Drive mode?")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(
                "Drive mode moves your real mouse and types real keys on this computer. "
                "Press Esc twice to stop everything. Freefall normally asks before sending, "
                "deleting, paying or entering a password, unless Auto-approve is on.\n\nAllow Drive mode?"
            )
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.setWindowModality(Qt.WindowModality.ApplicationModal)
            box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self._center(box)
            QTimer.singleShot(0, box.raise_)
            QTimer.singleShot(0, box.activateWindow)
            answer = box.exec()
            self._dialog_open = previous_dialog
            self.popover.set_modal_open(False)
            if was_visible:
                QTimer.singleShot(150, self.show_popover)
            QTimer.singleShot(250, self._sync_launcher)
            if answer != QMessageBox.StandardButton.Yes:
                return False
            self.settings.drive_allowed = True
        self.settings.mode = mode
        save_settings(self.settings)
        LOG.info("mode changed: %s", mode)
        return True

    def set_target_app(self, app_name: str) -> None:
        self.settings.target_app = (app_name or "").strip()
        save_settings(self.settings)

    # --------------------------------------------------------------- foreground
    def _track_foreground(self) -> None:
        if self._dialog_open or self._quitting:
            return
        info = foreground_window()
        if not info:
            return
        if int(info.get("pid") or 0) == os.getpid():
            return
        name = str(info.get("name") or "")
        if not name or name.lower() in NOISY_WINDOWS:
            return
        self.last_foreign = info

    def resolve_target(self) -> str | None:
        if self.settings.mode != "background":
            return None
        if self.settings.target_app:
            return self.settings.target_app
        current = foreground_window()
        if current:
            name = str(current.get("name") or "")
            if int(current.get("pid") or 0) != os.getpid() and name and name.lower() not in NOISY_WINDOWS:
                return name
        if self.last_foreign:
            return str(self.last_foreign.get("name") or "") or None
        return None

    def resolve_display(self) -> int:
        """Full-screen display to share: an explicit choice, else target window/pointer."""
        if self.settings.display and any(row["id"] == self.settings.display for row in displays()):
            return int(self.settings.display)
        info = foreground_window()
        hwnd = 0
        if info and int(info.get("pid") or 0) != os.getpid():
            hwnd = int(info.get("hwnd") or 0)
        if not hwnd and self.last_foreign:
            hwnd = int(self.last_foreign.get("hwnd") or 0)
        if hwnd:
            resolved = display_for_window(hwnd)
            if resolved:
                return resolved
        return display_for_cursor() or 1

    # ------------------------------------------------------------------- voice
    def toggle_listen(self) -> None:
        if self._voice_active:
            self.stop_listening()
        elif not self._transcribing:
            self.start_listening(source="click")

    def _hotkey_pressed(self) -> None:
        self.start_listening(source="hotkey")

    def _hotkey_released(self) -> None:
        if self._voice_active:
            self.stop_listening()

    def _hotkey_failed(self, message: str) -> None:
        self._hotkey_error = message
        self.popover.talk_hint.setText(message)
        LOG.warning("hotkey: %s", message)

    def start_listening(self, *, source: str = "click") -> None:
        if (
            self._dialog_open
            or self._quitting
            or self._voice_active
            or self._transcribing
            or self._live_active
            or self._pending_confirm_id
        ):
            return
        self._voice_redirect = None
        if self.task_busy:
            task = self.tasks.task if self.tasks is not None else None
            if task is not None:
                self._voice_redirect = (task.text, task.mode, task.target)
            else:
                self._voice_redirect = ("", self.settings.mode, None)
        key = read_user_env("DEEPSEEK_API_KEY")
        if not key:
            self._voice_problem(
                "Voice needs a DeepSeek key in DEEPSEEK_API_KEY. Add one in Settings.",
                action="settings",
                show=True,
            )
            return
        self._voice_mode = self.settings.mode
        self._voice_target = self.resolve_target()
        try:
            self.recorder.start(self.settings.microphone)
        except VoiceError as exc:
            self._voice_problem(str(exc), action="dismiss", show=True)
            return
        self._voice_active = True
        self.popover.set_mic_recording(True)
        self.popover.set_banner(None)
        self._update_status("Listening", Palette.amber)
        if self.settings.show_overlay:
            self.overlay.show_status("Listening — release to send", accent=Palette.accent)
        self._listen_timeout.start(118_000)

    def stop_listening(self) -> None:
        if not self._voice_active:
            return
        self._listen_timeout.stop()
        self._voice_active = False
        self.popover.set_mic_recording(False)
        try:
            pcm, seconds = self.recorder.stop()
        except Exception as exc:  # noqa: BLE001
            self._voice_problem(f"The microphone stopped unexpectedly: {exc}", action="dismiss")
            return
        if seconds < 0.2 or not pcm:
            self._voice_redirect = None
            if self.settings.show_overlay:
                self.overlay.finish("That was too short", success=False, hold_ms=1800)
            self._restore_ready_status()
            return
        key = read_user_env("DEEPSEEK_API_KEY")
        if not key:
            self._voice_problem("Voice needs a DeepSeek key in DEEPSEEK_API_KEY.", action="settings", show=True)
            return
        self._transcribing = True
        self._update_status("Transcribing", Palette.amber)
        if self.settings.show_overlay:
            self.overlay.show_status("Transcribing", accent=Palette.amber)
        self.transcriber.transcribe(pcm, seconds, key)

    def _transcription_done(self, text: str) -> None:
        self._transcribing = False
        self._restore_ready_status()
        redirect = self._voice_redirect
        self._voice_redirect = None
        if redirect is not None:
            original, mode, target = redirect
            if self._is_stop_phrase(text):
                if self.task_busy:
                    self.stop_task()
                return
            if not self.task_busy:
                self._notify(
                    "Freefall",
                    "The task finished before your correction arrived; it was not applied.",
                    QSystemTrayIcon.MessageIcon.Information,
                )
                return
            prompt = self._redirect_prompt(original, text)
            self._redirect_pending = (prompt, mode, target)
            if self.settings.show_overlay:
                self.overlay.show_status("Redirecting...", accent=Palette.amber, hold_ms=0)
            LOG.info("voice redirect: %s", short_title(text, 160))
            self.stop_task()
            return
        self.popover.ask_input.setText(text)
        submitted = self.submit_text(text, mode=self._voice_mode, target=self._voice_target)
        if submitted:
            self.popover.ask_input.clear()
        else:
            self.show_popover()

    def _transcription_failed(self, message: str) -> None:
        self._transcribing = False
        self._voice_redirect = None
        self._voice_problem(message, action="dismiss", show=False)

    def _voice_problem(self, message: str, *, action: str, show: bool) -> None:
        self._voice_active = False
        self._transcribing = False
        self._voice_redirect = None
        self.popover.set_mic_recording(False)
        self._restore_ready_status()
        if self.settings.show_overlay:
            self.overlay.finish("Voice needs attention", success=False, hold_ms=1800)
        if self.popover.isVisible() or show:
            self.popover.set_banner(message, action=action)
            if show and not self.popover.isVisible():
                self.show_popover()
        else:
            self._notify("Freefall voice", message, QSystemTrayIcon.MessageIcon.Warning)
        LOG.warning("voice: %s", message)

    @staticmethod
    def _redirect_prompt(original: str, correction: str) -> str:
        if original.strip():
            return (
                "The user interrupted the previous run to correct it. Continue the original task "
                "from the current screen; do not start over unless the correction requires it.\n"
                f"Original task: {original}\n"
                f"User correction: {correction}"
            )
        return f"User correction: {correction}"

    def _start_redirect(self, prompt: str, mode: str, target: str | None) -> None:
        if self._quitting:
            return
        if not self.submit_text(prompt, mode=mode, target=target):
            self.show_popover()

    def _restore_ready_status(self) -> None:
        if self.task_busy:
            self._update_status("Working", Palette.blue)
        elif self._live_active:
            self._update_status("Live", Palette.accent)
        elif self.brain_ready:
            self._update_status("Ready", Palette.green)
        elif self.brain is not None and self.brain.state == "starting":
            self._update_status("Starting", Palette.amber)
        elif self.brain is None:
            self._update_status("Not installed", Palette.red)
        else:
            self._update_status("Not reachable", Palette.red)

    # -------------------------------------------------------------------- live
    def toggle_live(self) -> None:
        if self._live_active:
            self.stop_live()
        else:
            self.start_live()

    def _update_live_action(self) -> None:
        if self.tray_live_action is not None:
            self.tray_live_action.setText("Stop Live listening" if self._live_active else "Start Live listening")

    def _live_muted(self) -> bool:
        return bool(
            self._quitting
            or not self._live_active
            or self._dialog_open
            or self._pending_confirm_id
            or self.speaker.speaking
        )

    def start_live(self, *, open_mic: bool = True) -> bool:
        if self._live_active or self._quitting:
            return False
        if self._dialog_open or self._voice_active or self._transcribing or self.task_busy:
            self.popover.set_live(False)
            self._update_live_action()
            self._notify_live("Finish the current task or voice request before starting Live.", show=True)
            return False
        if self.install is None or self.brain is None:
            self.popover.set_live(False)
            self._update_live_action()
            self._notify_live("The Freefall Windows preview is not installed.", show=True)
            return False
        if not self.brain_ready:
            self.popover.set_live(False)
            self._update_live_action()
            self._notify_live("The Freefall brain is still starting. Try Live again in a moment.", show=True)
            return False
        if not self.settings.asr_key_present():
            self.popover.set_live(False)
            self._update_live_action()
            self._notify_live("Live listening needs a DeepSeek key in DEEPSEEK_API_KEY. Add one in Settings.", show=True, action="settings")
            return False
        if not self.settings.has_consent(voice=True):
            if not self._ask_consent(True):
                self.popover.set_live(False)
                self._update_live_action()
                return False
        listener = LiveListener(muted=self._live_muted, parent=self)
        listener.utterance.connect(self._live_utterance)
        listener.error.connect(self._live_error)
        listener.speech_started.connect(self._live_speech_started)
        listener.speech_ended.connect(self._live_speech_ended)
        self._live_active = True
        self._live_pending_text = ""
        try:
            listener.start(self.settings.microphone, open_mic=open_mic)
        except VoiceError as exc:
            self._live_active = False
            self.popover.set_live(False)
            self._update_live_action()
            self._notify_live(str(exc), show=True)
            return False
        self.live_listener = listener
        self.popover.set_live(True)
        self.popover.set_mic_recording(False)
        self._update_live_action()
        self._update_status("Live", Palette.accent)
        if self.settings.show_overlay:
            self.overlay.show_status("Live listening", accent=Palette.accent, hold_ms=0)
        LOG.info("live listening started (mic=%s)", self.settings.microphone or "default")
        return True

    def stop_live(self, reason: str = "toggled") -> None:
        if not self._live_active and self.live_listener is None:
            self.popover.set_live(False)
            return
        self._live_active = False
        self._live_pending_text = ""
        listener, self.live_listener = self.live_listener, None
        if listener is not None:
            try:
                listener.utterance.disconnect()
                listener.error.disconnect()
                listener.speech_started.disconnect()
                listener.speech_ended.disconnect()
            except Exception:
                pass
            threading.Thread(target=listener.stop, name="freefall-live-stop", daemon=True).start()
        self.popover.set_live(False)
        self._update_live_action()
        if self.settings.show_overlay:
            if self.task_busy:
                self.overlay.show_status("Working", accent=Palette.blue)
            else:
                self.overlay.hide_status()
        self._restore_ready_status()
        LOG.info("live listening stopped (%s)", reason)

    def _live_speech_started(self) -> None:
        if not self._live_active:
            return
        if self.settings.show_overlay:
            self.overlay.show_status("Live - hearing you", accent=Palette.accent, hold_ms=0)

    def _live_speech_ended(self) -> None:
        if not self._live_active:
            return
        if self.settings.show_overlay:
            self.overlay.show_status("Live - transcribing", accent=Palette.amber, hold_ms=0)

    @staticmethod
    def _is_stop_phrase(text: str) -> bool:
        phrase = " ".join(re.sub(r"[^a-z0-9\s]", " ", text.lower()).split())
        return phrase in {
            "stop",
            "stop it",
            "stop please",
            "stop that",
            "stop now",
            "stop the task",
            "stop the current task",
            "cancel",
            "cancel that",
            "cancel it",
            "abort",
            "never mind",
            "nevermind",
            "stop freefall",
            "stop listening",
            "wait",
        }

    def _live_utterance(self, text: str) -> None:
        if not self._live_active:
            return
        text = " ".join((text or "").split())
        if not text:
            return
        LOG.info("live heard: %s", short_title(text, 160))
        if self._is_stop_phrase(text):
            self._live_pending_text = ""
            if self.task_busy:
                self.stop_task()
            self._restore_live_overlay()
            return
        if self.task_busy:
            self._live_pending_text = text
            if self.settings.show_overlay:
                self.overlay.show_status("Live - next request queued", accent=Palette.accent, hold_ms=0)
            return
        if self.settings.show_overlay:
            self.overlay.show_status("Live listening", accent=Palette.accent, hold_ms=0)
        if not self.submit_text(text):
            self._restore_live_overlay()

    def _live_error(self, message: str) -> None:
        LOG.warning("live: %s", message)
        self._restore_live_overlay()
        if self._live_active:
            if self.popover.isVisible():
                self.popover.set_banner(message, action="settings" if "key" in message.lower() else "dismiss")
            else:
                self._notify("Freefall Live", message, QSystemTrayIcon.MessageIcon.Warning)

    def _restore_live_overlay(self) -> None:
        if self.task_busy:
            if self.settings.show_overlay:
                self.overlay.show_status("Working", accent=Palette.blue)
            self._restore_ready_status()
            return
        if self.settings.show_overlay:
            if self._live_active:
                self.overlay.show_status("Live listening", accent=Palette.accent, hold_ms=0)
            else:
                self.overlay.hide_status()
        self._restore_ready_status()

    def _live_after_task(self) -> None:
        if not self._live_active:
            return
        if self.speaker.speaking:
            if self.settings.show_overlay:
                self.overlay.show_status("Live - speaking reply", accent=Palette.accent, hold_ms=0)
            QTimer.singleShot(300, self._live_after_task)
            return
        if self._live_pending_text:
            text, self._live_pending_text = self._live_pending_text, ""
            self._restore_live_overlay()
            if not self.submit_text(text):
                self._restore_live_overlay()
            return
        self._restore_live_overlay()

    def _notify_live(self, message: str, *, show: bool = False, action: str = "dismiss") -> None:
        self.popover.set_banner(message, action=action)
        LOG.warning("live: %s", message)
        if show and not self.popover.isVisible():
            self.show_popover()
        elif not show:
            self._notify("Freefall Live", message, QSystemTrayIcon.MessageIcon.Warning)

    # -------------------------------------------------------------------- task
    def submit_text(
        self,
        text: str,
        *,
        mode: str | None = None,
        target: str | None = None,
    ) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        if self.task_busy:
            self.popover.set_banner("Freefall is already working. Stop that task before asking something else.", action="dismiss")
            return False
        if self._transcribing or self._voice_active:
            self.popover.set_banner("Finish the voice request first.", action="dismiss")
            return False
        if self.install is None or self.tasks is None or self.brain is None:
            self.popover.set_banner(
                "The Freefall Windows preview is not installed. Run the Freefall installer first.", action="dismiss"
            )
            self.show_popover()
            return False
        if not self.brain_ready:
            if self.brain.state == "error":
                self.popover.set_banner(self._short(self._brain_note) or "The Freefall brain is not reachable.", action="retry")
                self.show_popover()
            elif self.brain.state == "starting":
                self.popover.set_banner("The Freefall brain is still starting.", action="retry")
                self.show_popover()
            else:
                self.retry_brain()
                self.popover.set_banner("Starting the Freefall brain.", action="dismiss")
                self.show_popover()
            return False
        use_mode = mode if mode in {item[0] for item in MODES} else self.settings.mode
        if use_mode == "drive" and not self.settings.drive_allowed:
            self.popover.set_banner(
                "Drive mode is off. Allow it in Settings > Behaviour, or pick it from the mode row and agree.",
                action="settings",
            )
            self.show_popover()
            return False
        resolved = self.settings.target_app if use_mode == "background" else None
        if use_mode == "background":
            resolved = (target or "").strip() or resolved or self.resolve_target()
            if not resolved:
                self.popover.set_banner(
                    "Background mode needs an app. Switch to the app you want Freefall to work in, or pick one below.",
                    action="dismiss",
                )
                self.show_popover()
                return False
        self.popover.set_banner(None)
        voice_possible = self.settings.asr_key_present()
        if not self.settings.has_consent(voice=voice_possible):
            if not self._ask_consent(voice_possible):
                return False
        target_value = resolved if use_mode == "background" else None
        started = self.tasks.run(
            brain_url=self.brain.url,
            token=self.brain.token or "",
            settings=self.settings,
            text=text,
            mode=use_mode,
            target=target_value,
            display=self.resolve_display(),
            timeout_s=self.settings.runtime_limit_s,
        )
        if not started:
            self.popover.set_banner("Freefall could not start that task.", action="dismiss")
        return started

    def _ask_consent(self, voice_possible: bool) -> bool:
        mode = self.settings.mode
        if mode == "background":
            target = self.resolve_target() or "the chosen app"
            mode_text = f"This is Background mode, inside {target}."
        elif mode == "drive":
            mode_text = (
                "This is Drive mode: Freefall will move your real mouse and type real keys. "
                "Esc twice stops everything."
            )
        elif mode == "guide":
            mode_text = "This is Guide mode: Freefall explains, points and draws on screen; it never clicks or types."
        else:
            mode_text = "This is Dry-run: Freefall plans the steps and clicks nothing."
        services = self.consent_services(voice_possible)
        was_visible = self.popover.isVisible()
        self.popover.set_modal_open(True)
        previous_dialog = self._dialog_open
        self._dialog_open = True
        self._sync_launcher()
        dialog = ConsentDialog(services, mode_text, parent=self.popover if was_visible else None)
        self._center(dialog)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._dialog_open = previous_dialog
        self.popover.set_modal_open(False)
        QTimer.singleShot(250, self._sync_launcher)
        if not accepted:
            return False
        self.settings.accept_consent(voice=voice_possible)
        save_settings(self.settings)
        return True

    def consent_services(self, voice_possible: bool) -> list[str]:
        settings = self.settings
        if settings.provider == CUSTOM_PROVIDER_ID:
            custom = settings.active_custom_provider
            roles = ["planner", "safety check"] if settings.uses_hosted_safety else ["planner"]
            if custom is not None:
                try:
                    host = urlsplit(custom.base_url).hostname or custom.base_url
                except ValueError:
                    host = custom.base_url
                services = [
                    f"{custom.name} (custom OpenAI-compatible endpoint at {host}; {', '.join(roles)})"
                ]
            else:
                services = [f"{settings.label} ({', '.join(roles)})"]
        elif settings.info.local:
            services = ["This PC (local model — screen and text stay here)"]
        else:
            roles = ["planner", "safety check"] if settings.uses_hosted_safety else ["planner"]
            services = [f"{settings.label} ({', '.join(roles)})"]
        if voice_possible:
            if settings.provider == "deepseek":
                roles = ["planner", "speech-to-text"] + (["safety check"] if settings.uses_hosted_safety else [])
                services[0] = f"DeepSeek ({', '.join(roles)})"
            else:
                services.append("DeepSeek (speech-to-text, while you talk or use Live listening)")
        return services

    def _confirm_requested(self, payload: dict) -> None:
        """Show the brain's confirmation inline in the popover, not as a modal."""
        summary = str(payload.get("summary") or "Freefall needs your OK before this step.")
        self._pending_confirm_id = str(payload.get("confirm_id") or "")
        if self.settings.auto_approve:
            LOG.info("confirmation auto-approved: %s", short_title(summary, 160))
            self.answer_confirmation(self._pending_confirm_id, True)
            return
        self.popover.set_hold_open(True)
        if not self.popover.isVisible():
            self.show_popover()
        self.popover.show_confirmation(payload)
        if self.settings.show_overlay:
            self.overlay.show_status("Waiting for your OK", accent=Palette.amber)
        LOG.info("confirmation asked: %s", short_title(summary, 160))

    def _draw_event(self, event: dict) -> None:
        try:
            self.drawings.handle_event(event)
        except Exception as exc:  # noqa: BLE001 - a drawing must never stop a task
            LOG.warning("drawing: %s", exc)
        try:
            if not isinstance(event, dict) or event.get("kind") != "line":
                return
            line = event.get("line")
            if not isinstance(line, str):
                return
            response = self._parse_reply_command(line)
            if response is not None and response[0] == "answer":
                self._publish_response("answer", response[1], live=True)
        except Exception:  # noqa: BLE001 - a feed must never disturb a drawing
            pass

    def answer_confirmation(self, confirm_id: str, approved: bool) -> None:
        if not self._pending_confirm_id or confirm_id != self._pending_confirm_id:
            return
        self._pending_confirm_id = None
        self.popover.set_hold_open(False)
        self.popover.clear_confirmation()
        if self.tasks is not None:
            self.tasks.answer_confirm(approved)
        if self._dialog_open:
            return
        if self.task_busy and self.popover.isVisible():
            self.popover.hide()
        if self.settings.show_overlay:
            if self.task_busy:
                self.overlay.show_status("Working", accent=Palette.blue)
            else:
                self.overlay.hide_status()
        self._restore_ready_status()
        LOG.info("confirmation %s", "allowed" if approved else "declined")

    def stop_task(self) -> None:
        self._live_pending_text = ""
        if self._pending_confirm_id:
            self.answer_confirmation(self._pending_confirm_id, False)
        if self.tasks is not None and self.tasks.running:
            self.drawings.clear()
            self.tasks.stop()
            self.popover.stop_button.setEnabled(False)
            self.popover.stop_button.setText("Stopping…")
            self._update_status("Stopping", Palette.amber)

    def _task_started(self, task: Task) -> None:
        self.speaker.stop()
        self.drawings.clear()
        self._response_seen = set()
        self.phone.publish_response("task", task.text)
        self._show_popover_after_task = self.popover.isVisible()
        if self._show_popover_after_task:
            # The popover is always on top and excluded from the agent's
            # screenshots; leaving it open over the target hides clicks from
            # the planner. Get out of its way while it works.
            self.popover.hide()
        self._pending_confirm_id = None
        self.popover.clear_confirmation()
        self.popover.set_hold_open(False)
        self.popover.set_banner(None)
        self.popover.task_started(task)
        self._update_status("Working", Palette.blue)
        self._sync_launcher()
        if self.settings.show_overlay:
            self.overlay.show_status("Working", accent=Palette.blue)
        LOG.info("task started: mode=%s voice=%s", task.mode, bool(self._voice_active))

    def _task_line(self, line: str) -> None:
        # The popover's timer reads the Task object's counts as lines arrive.
        # Forward the planner's spoken/written replies to the phone stream.
        try:
            if line.startswith("step: "):
                response = self._parse_reply_command(line[6:].strip())
                if response is not None and response[0] == "say":
                    self._publish_response("say", response[1], live=True)
            elif line.startswith("say: "):
                # The client repeats `say` at exit; use it only if no live
                # `step: say` line was seen for this task.
                self._publish_response("say", line[5:].strip(), live=False)
        except Exception:  # noqa: BLE001 - a feed must never disturb the task
            pass

    @staticmethod
    def _parse_reply_command(body: str) -> tuple[str, str] | None:
        match = _RESPONSE_COMMAND.match(body.strip())
        if not match:
            return None
        quoted = _QUOTED.findall(match.group(2))
        if not quoted:
            return None
        try:
            text = json.loads('"' + quoted[-1] + '"')
        except ValueError:
            text = quoted[-1]
        text = str(text).strip()
        return (match.group(1), text) if text else None

    def _publish_response(self, label: str, text: str, *, live: bool) -> None:
        text = str(text or "").strip()
        if not text:
            return
        if not live and text in self._response_seen:
            return
        self._response_seen.add(text)
        task = self.tasks.task.text if self.tasks is not None and self.tasks.task is not None else ""
        self.phone.publish_response("reply", text, task=task, label=label)

    def _publish_task_status(self, task: Task) -> None:
        if task.stopped:
            text = "Stopped."
        elif task.success:
            actions = task.ok_count
            text = f"Done in {task.elapsed:.1f}s" + (f" - {actions} action{'s' if actions != 1 else ''}." if actions else ".")
        else:
            text = f"Task failed: {task.error or 'the client stopped'}"
        self.phone.publish_response("status", text, task=task.text)

    def _task_finished(self, task: Task) -> None:
        redirect = self._redirect_pending
        self._redirect_pending = None
        self._restore_ready_status()
        self._pending_confirm_id = None
        self.popover.set_hold_open(False)
        self.popover.clear_confirmation()
        self.popover.task_finished(task)
        self._sync_launcher()
        if self.settings.show_overlay:
            if task.stopped:
                self.overlay.finish("Stopped", success=False, hold_ms=2200)
            elif task.success:
                self.overlay.finish("Done", success=True)
            else:
                self.overlay.finish("Task failed", success=False, hold_ms=2600)
        entry = {
            "task": task.text,
            "mode": task.mode,
            "target": task.target,
            "ok": bool(task.success),
            "stopped": bool(task.stopped),
            "error": task.error[:500] if task.error else "",
            "seconds": round(task.elapsed, 1),
            "actions": task.ok_count,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.history = add_history(entry)
        self.popover.set_history(self.history)
        self._publish_task_status(task)
        if self.tasks is not None:
            self.tasks.task = task
        if not self.popover.isVisible() and redirect is None:
            if task.stopped:
                message = "Task stopped."
            elif task.success:
                message = task.said[0] if task.said else f"Done{f' — {task.ok_count} action' if task.ok_count else ''}"
            else:
                message = f"Task failed: {task.error or 'the client stopped'}"
            self._notify(
                "Freefall",
                short_title(message, 220),
                QSystemTrayIcon.MessageIcon.Information if (task.success or task.stopped) else QSystemTrayIcon.MessageIcon.Warning,
            )
        if self.settings.speak_replies and task.said and not task.stopped:
            self.speaker.speak(" ".join(task.said))
        if self._live_active:
            QTimer.singleShot(0, self._live_after_task)
        if redirect is not None and not self._quitting:
            self._show_popover_after_task = False
            prompt, mode, target = redirect
            QTimer.singleShot(0, lambda p=prompt, m=mode, t=target: self._start_redirect(p, m, t))
        elif self._show_popover_after_task and not self._quitting and not self._dialog_open:
            self._show_popover_after_task = False
            QTimer.singleShot(0, self.show_popover)
        LOG.info(
            "task finished: ok=%s stopped=%s actions=%s seconds=%.1f error=%s",
            task.success,
            task.stopped,
            task.ok_count,
            task.elapsed,
            short_title(task.error, 200) or "-",
        )

    def _task_failed(self, message: str) -> None:
        self._restore_ready_status()
        self._show_popover_after_task = False
        self._redirect_pending = None
        self._pending_confirm_id = None
        self.popover.set_hold_open(False)
        self.popover.clear_confirmation()
        self.popover.task_failed(message)
        self._sync_launcher()
        if self.settings.show_overlay:
            self.overlay.finish("Could not start", success=False, hold_ms=2200)
        self.show_popover()
        if self._live_active:
            QTimer.singleShot(0, self._live_after_task)

    # ------------------------------------------------------------------ notify
    def _notify(self, title: str, message: str, icon: QSystemTrayIcon.MessageIcon) -> None:
        if self.tray is not None and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(title, message, icon, 5000)

    # ------------------------------------------------------------------- dialogs
    @staticmethod
    def _center(dialog: QDialog) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        dialog.adjustSize()
        area = screen.availableGeometry()
        dialog.move(
            area.center().x() - dialog.width() // 2,
            area.center().y() - dialog.height() // 2,
        )

    # -------------------------------------------------------------------- quit
    def quit(self) -> None:
        self._quitting = True
        self.app.quit()

    def shutdown(self) -> None:
        if self._shut:
            return
        self._shut = True
        self._quitting = True
        try:
            self._fg_timer.stop()
            self._listen_timeout.stop()
            self.phone.stop()
            if self._live_active or self.live_listener is not None:
                self.stop_live("shutdown")
            self.hotkeys.stop()
            if self.tasks is not None:
                self.tasks.kill()
            self.speaker.stop()
            if self.brain is not None:
                self.brain.stop()
            self.overlay.hide_status()
            self.drawings.close()
            self.popover.hide()
            self.launcher.hide()
            if self.tray is not None:
                self.tray.hide()
        except Exception:
            LOG.exception("shutdown")
        LOG.info("Freefall for Windows stopped")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--tray", action="store_true", help="start without opening the popover")
    parser.add_argument("--open", action="store_true", help="open the popover at launch (default)")
    parser.add_argument("--diagnose", action="store_true", help="print setup diagnostics and exit")
    return parser.parse_known_args(argv)[0]


def _diagnose() -> int:
    install = Install.discover()
    settings = load_settings()
    print(f"Freefall for Windows {__version__}")
    print(f"core: {install.root if install else 'not installed'}")
    print(f"provider: {settings.spec}")
    print(f"{settings.info.env_var or 'key'}: {'saved' if settings.provider_key_present() else 'missing'}")
    print(f"deepseek voice key: {'saved' if settings.asr_key_present() else 'missing'}")
    print(f"mode: {settings.mode}")
    if install:
        for problem in install.check():
            print(f"problem: {problem}")
    return 0 if install and not install.check() else 1


def _install_excepthook() -> None:
    def hook(kind, value, traceback) -> None:
        LOG.error("unhandled exception", exc_info=(kind, value, traceback))
        try:
            QMessageBox.critical(None, "Freefall", f"Freefall hit an unexpected error:\n{value}")
        except Exception:
            pass

    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = _parse_args(argv)
    setup_logging()
    if args.version:
        print(f"Freefall for Windows {__version__}")
        return 0
    if args.diagnose:
        return _diagnose()
    set_app_user_model_id(APP_ID)
    app = QApplication([sys.argv[0], *argv])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("Freefall")
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    _install_excepthook()
    mutex = single_instance_mutex("Local\\FreefallForWindowsTray")
    if mutex is None:
        QMessageBox.information(
            None,
            "Freefall",
            "Freefall is already running. Click its icon in the notification area of the taskbar.",
        )
        app.quit()
        return 0
    install = Install.discover()
    controller = FreefallController(app, install, show_on_launch=not args.tray)
    app.aboutToQuit.connect(controller.shutdown)
    LOG.info("Freefall for Windows %s started (core=%s)", __version__, install.root if install else "missing")
    code = app.exec()
    controller.shutdown()
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
