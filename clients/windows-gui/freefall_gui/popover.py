"""The tray popover: ask, choose a mode, watch the task and stop it."""

from __future__ import annotations

import os
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .backend import Task
from .theme import Palette, ui_font
from .widgets import DropMark, Divider, IconButton, SegmentedControl, StatusDot
from .winenv import visible_windows

if TYPE_CHECKING:
    from .app import FreefallController


NOISY_WINDOWS = {
    "applicationframehost",
    "textinputhost",
    "shellexperiencehost",
    "startmenuexperiencehost",
    "searchhost",
    "lockapp",
    "program manager",
    "freefall",
}


def pretty_hotkey(hotkey: str) -> str:
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "windows": "Win", "space": "Space"}
    parts = [part.strip() for part in str(hotkey or "").split("+") if part.strip()]
    return "+".join(names.get(part.lower(), part.capitalize()) for part in parts)


def short_title(text: str, limit: int = 60) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class Popover(QWidget):
    visibility_changed = Signal(bool)

    def __init__(self, controller: "FreefallController") -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        super().__init__(None, flags)
        self.controller = controller
        self._modal_open = False
        self._suppress_hide = False
        self._hold_open = False
        self._live_active = False
        self._busy = False
        self._last_task: Task | None = None
        self._history: list[dict] = []
        self._confirm_id: str | None = None
        self._confirm_total = 1.0
        self._confirm_remaining = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Freefall")
        self.setFixedWidth(402)
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        self._confirm_timer = QTimer(self)
        self._confirm_timer.setInterval(100)
        self._confirm_timer.timeout.connect(self._confirm_tick)

    # ------------------------------------------------------------------- build
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(0)
        card = QFrame()
        card.setObjectName("Card")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 70))
        card.setGraphicsEffect(shadow)
        root.addWidget(card)
        self._card = card
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 13, 16, 11)
        layout.setSpacing(0)

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 10)
        header.setSpacing(8)
        header.addWidget(DropMark(18))
        title = QLabel("Freefall")
        title.setObjectName("PopTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.live_button = QPushButton("Live")
        self.live_button.setObjectName("LiveButton")
        self.live_button.setCheckable(True)
        self.live_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.live_button.setToolTip("Always-on listening with DeepSeek speech-to-text")
        self.live_button.clicked.connect(self.controller.toggle_live)
        header.addWidget(self.live_button)
        self.status_dot = StatusDot()
        header.addWidget(self.status_dot)
        self.status_label = QLabel("Starting")
        self.status_label.setStyleSheet(f"color: {Palette.ink2}; font-size: 8.5pt;")
        header.addWidget(self.status_label)
        self.settings_button = IconButton("\ue713", "Settings", 27)
        self.settings_button.clicked.connect(lambda: self.controller.open_settings())
        header.addWidget(self.settings_button)
        self.minimize_button = IconButton("\ue921", "Minimize to the floating button", 27)
        self.minimize_button.clicked.connect(self.hide)
        header.addWidget(self.minimize_button)
        self.close_button = IconButton("\ue8bb", "Close Freefall", 27)
        self.close_button.clicked.connect(self.controller.quit)
        header.addWidget(self.close_button)
        layout.addLayout(header)

        # Brain/setup banner
        self.banner = QFrame()
        self.banner.setObjectName("Banner")
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(10, 8, 8, 8)
        banner_layout.setSpacing(8)
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        self.banner_text.setStyleSheet(f"color: {Palette.ink}; font-size: 9pt;")
        banner_layout.addWidget(self.banner_text, 1)
        self.banner_button = QPushButton("Retry")
        self.banner_button.setObjectName("BannerLink")
        self.banner_button.setCursor(Qt.CursorShape.PointingHandCursor)
        banner_layout.addWidget(self.banner_button, 0, Qt.AlignmentFlag.AlignTop)
        self._banner_mode = "retry"
        self.banner_button.clicked.connect(self._banner_action)
        self.banner.hide()
        banner_wrap = QVBoxLayout()
        banner_wrap.setContentsMargins(0, 0, 0, 10)
        banner_wrap.addWidget(self.banner)
        layout.addLayout(banner_wrap)

        # Ask field
        self.ask_frame = QFrame()
        self.ask_frame.setObjectName("AskField")
        self.ask_frame.setFixedHeight(42)
        ask = QHBoxLayout(self.ask_frame)
        ask.setContentsMargins(5, 4, 8, 4)
        ask.setSpacing(7)
        self.mic_button = QPushButton("\ue720")
        self.mic_button.setObjectName("MicButton")
        self.mic_button.setFixedSize(30, 30)
        self.mic_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_button.setFont(self._icon_font(11.0))
        self.mic_button.setToolTip("Talk")
        self.mic_button.setAccessibleName("Talk")
        self.mic_button.clicked.connect(self.controller.toggle_listen)
        ask.addWidget(self.mic_button)
        self.ask_input = QLineEdit()
        self.ask_input.setObjectName("AskInput")
        self.ask_input.setPlaceholderText("Ask Freefall to do something")
        self.ask_input.returnPressed.connect(self._submit)
        self.ask_input.installEventFilter(self)
        ask.addWidget(self.ask_input, 1)
        self.keycap = QLabel(pretty_hotkey(self.controller.settings.hotkey))
        self.keycap.setObjectName("Keycap")
        ask.addWidget(self.keycap)
        layout.addWidget(self.ask_frame)

        # Talk hint
        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(2, 7, 2, 0)
        hint_row.setSpacing(6)
        self.talk_hint = QLabel()
        self.talk_hint.setObjectName("Hint")
        hint_row.addWidget(self.talk_hint)
        hint_row.addStretch(1)
        self.instant_hint = QLabel('Instant: "scroll down"')
        self.instant_hint.setObjectName("Hint")
        self.instant_hint.setToolTip(
            "Instant commands need no model: scroll, next tab, zoom, click, type, open, again."
        )
        hint_row.addWidget(self.instant_hint)
        layout.addLayout(hint_row)

        # Mode
        mode_wrap = QVBoxLayout()
        mode_wrap.setContentsMargins(0, 12, 0, 0)
        mode_wrap.setSpacing(6)
        self.modes = SegmentedControl([(mode, label) for mode, label, _help in self.controller.available_modes])
        self.modes.changed.connect(self._mode_changed)
        mode_wrap.addWidget(self.modes)
        self.mode_help = QLabel()
        self.mode_help.setWordWrap(True)
        self.mode_help.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        mode_wrap.addWidget(self.mode_help)
        layout.addLayout(mode_wrap)

        # Target app (Background mode only)
        self.target_row = QWidget()
        target_layout = QHBoxLayout(self.target_row)
        target_layout.setContentsMargins(0, 8, 0, 0)
        target_layout.setSpacing(7)
        target_label = QLabel("Target")
        target_label.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        target_layout.addWidget(target_label)
        self.target_combo = QComboBox()
        self.target_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.target_combo.setFont(ui_font(9.0))
        self.target_combo.currentIndexChanged.connect(self._target_changed)
        target_layout.addWidget(self.target_combo, 1)
        self.target_refresh = IconButton("\ue72c", "Refresh running apps", 27)
        self.target_refresh.clicked.connect(self.refresh_targets)
        target_layout.addWidget(self.target_refresh)
        self.target_row.hide()
        layout.addWidget(self.target_row)

        # Current task and recent tasks
        self.activity = QWidget()
        activity_layout = QVBoxLayout(self.activity)
        activity_layout.setContentsMargins(0, 11, 0, 0)
        activity_layout.setSpacing(0)
        self.activity_divider = Divider()
        activity_layout.addWidget(self.activity_divider)
        self.now_header = QLabel("Now")
        self.now_header.setStyleSheet(
            f"color: {Palette.ink3}; font-size: 8.5pt; font-weight: 600; padding: 9px 2px 5px 2px;"
        )
        activity_layout.addWidget(self.now_header)
        self.task_card = QFrame()
        self.task_card.setObjectName("TaskCard")
        task_layout = QVBoxLayout(self.task_card)
        task_layout.setContentsMargins(12, 10, 12, 11)
        task_layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.task_title = QLabel()
        self.task_title.setObjectName("TaskTitle")
        self.task_title.setWordWrap(True)
        top.addWidget(self.task_title, 1)
        self.task_elapsed = QLabel("0:00")
        self.task_elapsed.setStyleSheet(f"color: {Palette.ink2}; font-size: 8.5pt;")
        top.addWidget(self.task_elapsed, 0, Qt.AlignmentFlag.AlignTop)
        self.stop_button = QPushButton("■ Stop")
        self.stop_button.setObjectName("Stop")
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.clicked.connect(self.controller.stop_task)
        top.addWidget(self.stop_button, 0, Qt.AlignmentFlag.AlignTop)
        task_layout.addLayout(top)
        self.task_summary = QLabel()
        self.task_summary.setWordWrap(True)
        self.task_summary.setStyleSheet(f"color: {Palette.ink2}; font-size: 9.5pt;")
        task_layout.addWidget(self.task_summary)
        self.task_steps = QLabel()
        self.task_steps.setWordWrap(True)
        self.task_steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.task_steps.setStyleSheet(f"color: {Palette.ink2}; font-size: 8.5pt;")
        self.task_steps.hide()
        task_layout.addWidget(self.task_steps)
        self.task_reply = QLabel()
        self.task_reply.setWordWrap(True)
        self.task_reply.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.task_reply.setStyleSheet(f"color: {Palette.ink}; font-size: 10pt;")
        self.task_reply.hide()
        task_layout.addWidget(self.task_reply)
        activity_layout.addWidget(self.task_card)
        self.confirm_card = QFrame()
        self.confirm_card.setObjectName("ConfirmCard")
        confirm_layout = QVBoxLayout(self.confirm_card)
        confirm_layout.setContentsMargins(13, 11, 13, 11)
        confirm_layout.setSpacing(6)
        self.confirm_title = QLabel("Freefall needs your OK")
        self.confirm_title.setObjectName("TaskTitle")
        confirm_layout.addWidget(self.confirm_title)
        self.confirm_summary = QLabel()
        self.confirm_summary.setWordWrap(True)
        self.confirm_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.confirm_summary.setStyleSheet("font-size: 10pt;")
        confirm_layout.addWidget(self.confirm_summary)
        self.confirm_countdown = QLabel()
        self.confirm_countdown.setObjectName("Hint")
        confirm_layout.addWidget(self.confirm_countdown)
        self.confirm_progress = QProgressBar()
        self.confirm_progress.setTextVisible(False)
        self.confirm_progress.setRange(0, 1000)
        self.confirm_progress.setFixedHeight(5)
        confirm_layout.addWidget(self.confirm_progress)
        confirm_buttons = QHBoxLayout()
        confirm_buttons.setSpacing(7)
        confirm_buttons.addStretch(1)
        self.confirm_deny = QPushButton("Deny")
        self.confirm_deny.setDefault(True)
        self.confirm_deny.clicked.connect(lambda: self._confirm_answer(False))
        confirm_buttons.addWidget(self.confirm_deny)
        self.confirm_allow = QPushButton("Allow")
        self.confirm_allow.setObjectName("Primary")
        self.confirm_allow.setAutoDefault(False)
        self.confirm_allow.clicked.connect(lambda: self._confirm_answer(True))
        confirm_buttons.addWidget(self.confirm_allow)
        confirm_layout.addLayout(confirm_buttons)
        self.confirm_card.hide()
        activity_layout.addWidget(self.confirm_card)
        self.recent_header = QLabel("Recent")
        self.recent_header.setStyleSheet(
            f"color: {Palette.ink3}; font-size: 8.5pt; font-weight: 600; padding: 11px 2px 3px 2px;"
        )
        activity_layout.addWidget(self.recent_header)
        self.recent_box = QWidget()
        self.recent_layout = QVBoxLayout(self.recent_box)
        self.recent_layout.setContentsMargins(0, 0, 0, 0)
        self.recent_layout.setSpacing(0)
        activity_layout.addWidget(self.recent_box)
        self.activity.hide()
        layout.addWidget(self.activity)

        # Footer
        footer_divider = Divider()
        footer_divider.setStyleSheet("margin-top: 2px;")
        footer_wrap = QVBoxLayout()
        footer_wrap.setContentsMargins(0, 11, 0, 0)
        footer_wrap.addWidget(footer_divider)
        layout.addLayout(footer_wrap)
        footer = QHBoxLayout()
        footer.setContentsMargins(2, 8, 2, 0)
        self.footer_note = QLabel()
        self.footer_note.setObjectName("Hint")
        footer.addWidget(self.footer_note)
        footer.addStretch(1)
        stop_hint = QLabel("Esc twice stops")
        stop_hint.setObjectName("Hint")
        footer.addWidget(stop_hint)
        layout.addLayout(footer)

    @staticmethod
    def _icon_font(size: float):
        from .widgets import icon_font

        return icon_font(size)

    # ---------------------------------------------------------------- lifecycle
    def popup(self, tray_rect: QRect | None = None) -> None:
        self.prepare_for_show()
        self.adjustSize()
        self._place(tray_rect)
        self.show()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._reposition)
        if not self.controller.task_busy:
            QTimer.singleShot(40, self._focus_input)

    def _reposition(self) -> None:
        if self.isVisible():
            self._place(self.controller.tray_rect())

    def _focus_input(self) -> None:
        if self.isVisible() and self.ask_input.isEnabled():
            self.ask_input.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.ask_input.selectAll()

    def _place(self, tray_rect: QRect | None) -> None:
        screen = None
        if tray_rect is not None and tray_rect.isValid() and not tray_rect.isEmpty():
            screen = QGuiApplication.screenAt(tray_rect.center())
        screen = screen or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = area.right() - self.width() - 16
        if tray_rect is not None and tray_rect.isValid():
            candidate = tray_rect.center().x() - self.width() // 2
            x = min(max(candidate, area.left() + 8), area.right() - self.width() - 8)
        y = area.bottom() - self.height() - 22
        self.move(QPoint(int(x), int(y)))

    def prepare_for_show(self) -> None:
        settings = self.controller.settings
        self.keycap.setText(pretty_hotkey(settings.hotkey))
        if self.talk_hint.text() == "":
            self._update_talk_hint()
        self.modes.set_current(settings.mode)
        self._apply_mode(settings.mode)
        self.footer_note.setText(self.controller.privacy_summary())
        self.set_history(self.controller.history)
        if self._last_task is not None:
            self._show_task(self._last_task, finished=self._last_task.finished)

    def event(self, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.WindowDeactivate and self.isVisible() and not self._suppress_hide:
            QTimer.singleShot(130, self._maybe_hide)
        return super().event(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.isVisible():
            QTimer.singleShot(0, self._reposition)

    def _maybe_hide(self) -> None:
        if self._modal_open or self._suppress_hide or self._hold_open or not self.isVisible():
            return
        if QApplication.activePopupWidget() is not None:
            return
        active = QApplication.activeWindow()
        if active is not None and (active is self or active.window() is self):
            return
        self.hide()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def set_modal_open(self, open_: bool) -> None:
        self._modal_open = open_

    def set_hold_open(self, hold: bool) -> None:
        self._hold_open = hold

    @property
    def confirmation_open(self) -> bool:
        return self._confirm_id is not None

    def show_confirmation(self, payload: dict) -> None:
        self._confirm_id = str(payload.get("confirm_id") or "")
        self._confirm_total = max(1.0, float(payload.get("countdown_s") or 60.0))
        self._confirm_remaining = self._confirm_total
        self.confirm_summary.setText(str(payload.get("summary") or "Freefall needs your OK before this step."))
        self.confirm_card.show()
        self.activity.show()
        self._confirm_tick()
        self._confirm_timer.start()
        self.adjustSize()
        QTimer.singleShot(0, self._reposition)

    def clear_confirmation(self) -> None:
        self._confirm_timer.stop()
        self._confirm_id = None
        self.confirm_card.hide()
        self.adjustSize()
        QTimer.singleShot(0, self._reposition)

    def _confirm_tick(self) -> None:
        if self._confirm_id is None:
            return
        self._confirm_remaining = max(0.0, self._confirm_remaining - 0.1)
        self.confirm_countdown.setText(
            f"Runs only if you allow it. Declines in {int(self._confirm_remaining + 0.99)} s."
        )
        self.confirm_progress.setValue(int(1000 * self._confirm_remaining / self._confirm_total))
        if self._confirm_remaining <= 0:
            self._confirm_answer(False)

    def _confirm_answer(self, approved: bool) -> None:
        confirm_id = self._confirm_id
        if not confirm_id:
            return
        self.clear_confirmation()
        self.controller.answer_confirmation(confirm_id, approved)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._suppress_hide = True
        QTimer.singleShot(600, lambda: setattr(self, "_suppress_hide", False))
        from .winenv import hide_from_capture

        hide_from_capture(int(self.winId()))
        self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    # ---------------------------------------------------------------- ask/mode
    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is self.ask_input:
            if event.type() == QEvent.Type.FocusIn:
                self.ask_frame.setProperty("focused", True)
                self._repolish(self.ask_frame)
            elif event.type() == QEvent.Type.FocusOut:
                self.ask_frame.setProperty("focused", False)
                self._repolish(self.ask_frame)
        return super().eventFilter(watched, event)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _submit(self) -> None:
        text = self.ask_input.text().strip()
        if not text:
            return
        if self.controller.submit_text(text):
            self.ask_input.clear()

    def _mode_changed(self, mode: str) -> None:
        if not self.controller.request_mode(mode):
            self.modes.set_current(self.controller.settings.mode)
            return
        self._apply_mode(mode)

    def _apply_mode(self, mode: str) -> None:
        help_text = next((help_ for name, _label, help_ in self.controller.available_modes if name == mode), "")
        self.mode_help.setText(help_text)
        self.target_row.setVisible(mode == "background")
        if mode == "background":
            self.refresh_targets()
        self.adjustSize()
        if self.isVisible():
            self._place(self.controller.tray_rect())

    def _target_changed(self, index: int) -> None:
        if index < 0:
            return
        self.controller.set_target_app(str(self.target_combo.itemData(index) or ""))

    def refresh_targets(self) -> None:
        current = self.controller.settings.target_app
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        last = self.controller.last_foreign
        auto_label = "Last active app"
        if last and last.get("name"):
            auto_label += f" ({last['name']})"
        self.target_combo.addItem(auto_label, "")
        seen: set[str] = set()
        if last and last.get("name"):
            seen.add(str(last["name"]).lower())
        for row in visible_windows(exclude_pids={os.getpid()}):
            name = str(row.get("name") or "")
            if not name or name.lower() in NOISY_WINDOWS or name.lower() in seen:
                continue
            seen.add(name.lower())
            title = str(row.get("title") or "")
            label = name + (f" — {short_title(title, 42)}" if title else "")
            self.target_combo.addItem(label, name)
            self.target_combo.setItemData(self.target_combo.count() - 1, title, Qt.ItemDataRole.ToolTipRole)
        if current:
            found = self.target_combo.findData(current)
            if found < 0:
                self.target_combo.addItem(f"{current} (not running)", current)
                found = self.target_combo.count() - 1
            self.target_combo.setCurrentIndex(found)
        else:
            self.target_combo.setCurrentIndex(0)
        self.target_combo.blockSignals(False)

    # ----------------------------------------------------------------- statuses
    def set_status(self, text: str, color: str = Palette.ink2) -> None:
        self.status_label.setText(text)
        self.status_dot.set_color(color)
        self.status_label.setStyleSheet(f"color: {Palette.ink2}; font-size: 8.5pt;")

    def set_banner(self, text: str | None, *, action: str = "retry") -> None:
        self._banner_mode = action
        if not text:
            self.banner.hide()
            return
        self.banner_text.setText(text)
        self.banner_button.setText({"settings": "Settings", "retry": "Retry", "dismiss": "OK"}.get(action, "OK"))
        self.banner.show()
        self.adjustSize()
        if self.isVisible():
            self._place(self.controller.tray_rect())

    def _banner_action(self) -> None:
        if self._banner_mode == "settings":
            self.controller.open_settings()
        elif self._banner_mode == "retry":
            self.controller.retry_brain()
        else:
            self.banner.hide()

    def set_mic_recording(self, recording: bool) -> None:
        self.mic_button.setProperty("recording", recording)
        self.mic_button.setText("\ue71a" if recording else "\ue720")
        self.mic_button.setToolTip("Stop listening" if recording else "Talk")
        self.mic_button.setAccessibleName("Stop listening" if recording else "Talk")
        self._repolish(self.mic_button)

    def set_live(self, active: bool) -> None:
        self._live_active = active
        self.live_button.setChecked(active)
        self.live_button.setToolTip(
            "Live is listening - click to stop" if active else "Always-on listening with DeepSeek speech-to-text"
        )
        self._update_talk_hint()
        self._apply_mic_enabled()

    def _apply_mic_enabled(self) -> None:
        enabled = not self._busy and not self._live_active
        self.mic_button.setEnabled(enabled)
        if self._live_active:
            self.mic_button.setToolTip("Live is listening - use Live to stop")
        elif not self._busy:
            self.mic_button.setToolTip("Stop listening" if self.mic_button.property("recording") else "Talk")

    def _update_talk_hint(self) -> None:
        if self._live_active:
            self.talk_hint.setText("Live listening - speak naturally")
            return
        hotkey = pretty_hotkey(self.controller.settings.hotkey)
        if hotkey:
            self.talk_hint.setText(f"Hold {hotkey} to talk from any app")
        else:
            self.talk_hint.setText("Talk shortcut is off")

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.ask_input.setEnabled(not busy)
        self._apply_mic_enabled()
        self.ask_input.setPlaceholderText(
            "Working…" if busy else "Ask Freefall to do something"
        )
        self.keycap.setVisible(not busy)
        self._suppress_hide = False

    def set_settings_changed(self) -> None:
        self._update_talk_hint()
        self.prepare_for_show()

    # -------------------------------------------------------------------- tasks
    def task_started(self, task: Task) -> None:
        self._last_task = task
        self.now_header.setText("Now")
        self.now_header.show()
        self.task_card.show()
        self.task_title.setText(task.text)
        self.task_elapsed.setText("0:00")
        self.stop_button.setText("■ Stop")
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.task_reply.hide()
        self.task_steps.hide()
        self.task_summary.setStyleSheet(f"color: {Palette.ink2}; font-size: 9.5pt;")
        self._show_task(task, finished=False)
        self.set_busy(True)
        self.activity.show()
        self._timer.start()
        self.adjustSize()
        if self.isVisible():
            self._place(self.controller.tray_rect())

    def task_finished(self, task: Task) -> None:
        self._last_task = task
        self._timer.stop()
        self.now_header.setText("Last task")
        self.stop_button.hide()
        self.task_elapsed.setText(self._fmt_elapsed(task.elapsed))
        self._show_task(task, finished=True)
        self.set_busy(False)
        self.activity.show()
        self.set_history(self.controller.history)
        self.adjustSize()
        if self.isVisible():
            self._place(self.controller.tray_rect())

    def task_failed(self, message: str) -> None:
        self.set_busy(False)
        self.set_status("Ready", Palette.green)
        self.banner_text.setText(message)
        self.banner_button.setText("OK")
        self._banner_mode = "dismiss"
        self.banner.show()
        self.adjustSize()

    def _show_task(self, task: Task, *, finished: bool) -> None:
        self.task_title.setText(task.text)
        self.task_elapsed.setText(self._fmt_elapsed(task.elapsed))
        self.stop_button.setVisible(not finished)
        if not finished:
            self.task_summary.setStyleSheet(f"color: {Palette.ink2}; font-size: 9.5pt;")
            self.task_summary.setText(self._running_summary(task))
            self.task_reply.hide()
            self._show_steps(task, finished=False)
            return
        if task.stopped:
            self.task_summary.setStyleSheet(f"color: {Palette.ink2}; font-size: 9.5pt;")
            self.task_summary.setText("Stopped.")
        elif task.success:
            self.task_summary.setStyleSheet(f"color: {Palette.green}; font-size: 9.5pt;")
            count = task.ok_count
            self.task_summary.setText("Done" + (f" — {count} action{'s' if count != 1 else ''}" if count else " — no actions"))
        else:
            self.task_summary.setStyleSheet(f"color: {Palette.red}; font-size: 9.5pt;")
            self.task_summary.setText(task.error or "Something went wrong.")
        reply = "\n".join(line for line in task.said if line.strip())
        if reply:
            self.task_reply.setText(reply)
            self.task_reply.show()
        else:
            self.task_reply.hide()
        self._show_steps(task, finished=True)

    def _show_steps(self, task: Task, *, finished: bool) -> None:
        steps = task.steps[-6:]
        if not steps:
            self.task_steps.hide()
            return
        mark = "✓" if finished and task.success else "·"
        lines = [f"{mark}  {short_title(step, 54)}" for step in steps]
        hidden = len(task.steps) - len(steps)
        if hidden > 0:
            lines.insert(0, f"… {hidden} earlier step{'s' if hidden != 1 else ''}")
        self.task_steps.setText("\n".join(lines))
        self.task_steps.show()

    @staticmethod
    def _running_summary(task: Task) -> str:
        done = task.ok_count
        failed = task.failed_count
        if failed:
            return f"Working… {done} done, {failed} failed"
        if done:
            return f"Working… {done} action{'s' if done != 1 else ''} done"
        return "Working…"

    def _tick(self) -> None:
        task = self._last_task
        if task is None:
            return
        if task.finished:
            self._timer.stop()
            return
        self.task_elapsed.setText(self._fmt_elapsed(task.elapsed))
        self.task_summary.setText(self._running_summary(task) + "." * ((int(task.elapsed * 2) % 3) + 1))
        self._show_steps(task, finished=False)

    @staticmethod
    def _fmt_elapsed(seconds: float) -> str:
        total = max(0, int(seconds))
        return f"{total // 60}:{total % 60:02d}"

    # ------------------------------------------------------------------- recent
    def set_history(self, rows: list[dict]) -> None:
        self._history = rows
        while self.recent_layout.count():
            item = self.recent_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        current_task = self._last_task.text if self._last_task is not None else None
        shown = 0
        for row in rows:
            text = str(row.get("task") or "").strip()
            if not text or (current_task is not None and text == current_task and shown == 0 and self._last_task and self._last_task.finished):
                continue
            when = self._when(row.get("at", ""))
            mark = "✓" if row.get("ok") else ("■" if row.get("stopped") else "✕")
            button = QPushButton(f"{mark}  {short_title(text, 46)}" + (f"   · {when}" if when else ""))
            button.setObjectName("RecentItem")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, value=text: self._use_recent(value))
            self.recent_layout.addWidget(button)
            shown += 1
            if shown >= 3:
                break
        self.recent_header.setVisible(shown > 0)
        self.recent_box.setVisible(shown > 0)
        self.now_header.setVisible(self._last_task is not None)
        self.task_card.setVisible(self._last_task is not None)
        self.activity.setVisible(shown > 0 or self._last_task is not None)

    def _use_recent(self, text: str) -> None:
        self.ask_input.setText(text)
        self.ask_input.setFocus(Qt.FocusReason.OtherFocusReason)
        self.ask_input.setCursorPosition(len(text))

    @staticmethod
    def _when(value: object) -> str:
        if not value:
            return ""
        try:
            moment = datetime.fromisoformat(str(value))
            now = datetime.now().astimezone()
            if moment.tzinfo is None:
                moment = moment.astimezone()
            seconds = max(0, int((now - moment).total_seconds()))
            if seconds < 60:
                return "just now"
            if seconds < 3600:
                return f"{seconds // 60}m ago"
            if seconds < 86400:
                return f"{seconds // 3600}h ago"
            return moment.strftime("%b %d")
        except (TypeError, ValueError):
            return ""
