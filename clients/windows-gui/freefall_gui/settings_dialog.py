"""Settings for models, voice, behaviour and privacy."""

from __future__ import annotations

import threading
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .custom_providers import (
    CUSTOM_PROVIDER_ID,
    CustomProvider,
    new_custom_provider_id,
    normalize_custom_providers,
    probe_openai_compatible,
    validate_custom_provider,
)
from .settings import (
    MODES,
    PROVIDERS,
    VOICE_ASR_ENV,
    Settings,
    new_pairing_code,
    provider_for,
)
from .theme import Palette, ui_font
from .voice import input_devices, parse_hotkey
from .winenv import displays, read_user_env

if TYPE_CHECKING:
    from .app import FreefallController


def _label(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
    return label


def _section(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Section")
    return label


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName("Hint")
    return label


def _forward_wheel_to_scroll_page(widget: QWidget, event) -> bool:
    """Let a settings page scroll even when the pointer is over a control."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            QApplication.sendEvent(parent.viewport(), event)
            event.accept()
            return True
        parent = parent.parentWidget()
    return False


class ToggleCheckBox(QCheckBox):
    """A compact label with a painted switch at the right edge."""

    def __init__(self, text: str, *, danger: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._danger = danger
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(max(hint.width(), 300), 34)

    def hitButton(self, pos) -> bool:  # noqa: N802 - Qt override
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        enabled = self.isEnabled()
        painter.setPen(QColor(Palette.ink if enabled else Palette.ink3))
        painter.setFont(self.font())
        text_width = max(0, rect.width() - 60)
        label = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, text_width)
        painter.drawText(
            QRectF(0, 0, text_width, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )
        track_w, track_h = 42, 24
        x = rect.width() - track_w
        y = (rect.height() - track_h) / 2
        if self.isChecked():
            color = Palette.red if self._danger else Palette.accent
            if not enabled:
                color = Palette.ink3
        else:
            color = "#d5d9e0"
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(x, y, track_w, track_h), track_h / 2, track_h / 2)
        knob = 18
        knob_x = x + (track_w - knob - 3 if self.isChecked() else 3)
        knob_y = y + (track_h - knob) / 2
        painter.setBrush(QColor(Palette.white))
        painter.drawEllipse(QRectF(knob_x, knob_y, knob, knob))
        if self.hasFocus():
            painter.setPen(QColor(Palette.accent))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(0.5, 0.5, rect.width() - 1, rect.height() - 1), 7, 7)


class ChevronComboBox(QComboBox):
    """A combo box with a visible chevron independent of the native theme."""

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt override
        # A wheel over a scrollable settings page should scroll the page, not
        # silently change a provider, mode, monitor or microphone.
        if not _forward_wheel_to_scroll_page(self, event):
            event.ignore()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(Palette.ink2 if self.isEnabled() else Palette.ink3), 1.6))
        x = self.width() - 17
        y = self.height() / 2
        painter.drawLine(QPointF(x - 4, y - 2), QPointF(x, y + 2))
        painter.drawLine(QPointF(x, y + 2), QPointF(x + 4, y - 2))


class NoWheelSpinBox(QSpinBox):
    """A number field that never changes from a page scroll."""

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt override
        if not _forward_wheel_to_scroll_page(self, event):
            event.ignore()


class _ProbeBridge(QObject):
    finished = Signal(bool, str)


class SettingsDialog(QDialog):
    def __init__(
        self,
        settings: Settings,
        controller: "FreefallController | None" = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.base = deepcopy(settings)
        self.settings = deepcopy(settings)
        self.out_settings = deepcopy(settings)
        self.out_key: str | None = None
        self.out_remove_key = False
        self.out_custom_keys: dict[str, str] = {}
        self.out_custom_remove_keys: set[str] = set()
        self.out_reset_consent = False
        self._remove_key = False
        self._provider_changed_by_user = False
        self._custom_drafts: list[CustomProvider] = []
        self._custom_base_ids: set[str] = set()
        self._custom_active_id = ""
        self._custom_keys: dict[str, str] = {}
        self._custom_loading = False
        self._custom_testing = False
        self._loaded = False
        self._probe_bridge = _ProbeBridge(self)
        self._probe_bridge.finished.connect(self._probe_finished)
        self.setWindowTitle("Freefall Settings")
        self.setObjectName("SettingsDialog")
        self.setModal(True)
        self.resize(880, 670)
        self.setMinimumSize(800, 600)
        self._build()
        self._load()

    # ------------------------------------------------------------------- build
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName("SettingsSidebar")
        self.sidebar.setFixedWidth(172)
        self.sidebar.setStyleSheet(
            f"QListWidget {{ background: #fbfcfd; border: none; border-right: 1px solid #e7e9ee; padding: 18px 10px; }}"
            f"QListWidget::item {{ padding: 10px 12px; border-radius: 9px; color: {Palette.ink2}; }}"
            f"QListWidget::item:selected {{ background: {Palette.white}; color: {Palette.ink}; font-weight: 600; }}"
            f"QListWidget::item:hover {{ background: #f1f3f5; }}"
        )
        self.sidebar.setFont(ui_font(10.0))
        self.sidebar.addItems(["Models", "Voice", "Behaviour", "Privacy", "About"])
        self.sidebar.currentRowChanged.connect(self._page_changed)
        body.addWidget(self.sidebar)

        right = QVBoxLayout()
        right.setContentsMargins(28, 24, 28, 16)
        right.setSpacing(12)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._scroll(self._models_page()))
        self.stack.addWidget(self._voice_page())
        self.stack.addWidget(self._scroll(self._behaviour_page()))
        self.stack.addWidget(self._privacy_page())
        self.stack.addWidget(self._about_page())
        right.addWidget(self.stack, 1)
        footer = QFrame()
        footer.setObjectName("SettingsFooter")
        buttons = QHBoxLayout(footer)
        buttons.setContentsMargins(0, 12, 0, 0)
        buttons.setSpacing(10)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("Primary")
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        save.setDefault(True)
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        right.addWidget(footer)
        body.addLayout(right, 1)
        root.addLayout(body)

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        page.setObjectName("SettingsPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        return page, layout

    def _scroll(self, page: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setObjectName("SettingsScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("SettingsCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("CardSection")
        layout.addWidget(heading)
        return card, layout

    def _page_title(self, layout: QVBoxLayout, title: str, subtitle: str) -> None:
        label = QLabel(title)
        label.setObjectName("Title")
        layout.addWidget(label)
        sub = QLabel(subtitle)
        sub.setWordWrap(True)
        sub.setObjectName("Subtitle")
        layout.addWidget(sub)

    def _models_page(self) -> QWidget:
        page, layout = self._page()
        self._page_title(layout, "Models", "Choose the model that plans and acts for you.")
        layout.addWidget(_section("PLANNER"))
        self.provider_combo = ChevronComboBox()
        for provider in PROVIDERS:
            self.provider_combo.addItem(provider.label, provider.id)
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        layout.addWidget(_label("Provider"))
        layout.addWidget(self.provider_combo)

        self.custom_box = QFrame()
        self.custom_box.setObjectName("SettingsCard")
        custom_layout = QVBoxLayout(self.custom_box)
        custom_layout.setContentsMargins(16, 14, 16, 16)
        custom_layout.setSpacing(8)
        custom_layout.addWidget(_section("CUSTOM PROVIDER"))
        self.custom_saved_combo = ChevronComboBox()
        self.custom_saved_combo.currentIndexChanged.connect(self._custom_profile_changed)
        custom_layout.addWidget(_label("Saved custom provider"))
        profile_row = QHBoxLayout()
        profile_row.setSpacing(8)
        profile_row.addWidget(self.custom_saved_combo, 1)
        self.custom_new_button = QPushButton("New")
        self.custom_new_button.setObjectName("Secondary")
        self.custom_new_button.clicked.connect(self._new_custom_provider)
        profile_row.addWidget(self.custom_new_button)
        self.custom_remove_button = QPushButton("Remove")
        self.custom_remove_button.setObjectName("Secondary")
        self.custom_remove_button.clicked.connect(self._remove_custom_provider)
        profile_row.addWidget(self.custom_remove_button)
        custom_layout.addLayout(profile_row)
        custom_layout.addWidget(_label("Provider name"))
        self.custom_name_edit = QLineEdit()
        self.custom_name_edit.setPlaceholderText("For example Cloudflare Workers AI")
        self.custom_name_edit.textChanged.connect(self._custom_field_changed)
        custom_layout.addWidget(self.custom_name_edit)
        custom_layout.addWidget(_label("API base URL"))
        self.custom_base_edit = QLineEdit()
        self.custom_base_edit.setPlaceholderText("https://api.example.com/v1")
        self.custom_base_edit.textChanged.connect(self._custom_field_changed)
        custom_layout.addWidget(self.custom_base_edit)
        custom_layout.addWidget(
            _hint(
                "Uses the OpenAI-compatible Chat Completions API. Freefall posts to this base URL "
                "followed by /chat/completions; a different API format would need its own adapter. "
                "The model must accept OpenAI image content parts because the planner sends screenshots. "
                "Remote URLs must use https://."
            )
        )
        self.custom_box.setVisible(False)
        layout.addWidget(self.custom_box)

        self.model_label = _label("Model")
        layout.addWidget(self.model_label)
        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("For example deepseek-flash")
        self.model_edit.textChanged.connect(self._model_edited)
        layout.addWidget(self.model_edit)
        layout.addWidget(_section("API KEY"))
        self.key_label = _label("Key")
        layout.addWidget(self.key_label)
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.textChanged.connect(self._key_typed)
        key_row.addWidget(self.key_edit, 1)
        self.forget_button = QPushButton("Forget")
        self.forget_button.setToolTip("Remove the saved key when you click Save.")
        self.forget_button.clicked.connect(self._forget_key)
        key_row.addWidget(self.forget_button)
        layout.addLayout(key_row)
        self.key_status = QLabel()
        self.key_status.setWordWrap(True)
        self.key_status.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        layout.addWidget(self.key_status)
        self.custom_test_row = QWidget()
        test_row = QHBoxLayout(self.custom_test_row)
        test_row.setContentsMargins(0, 0, 0, 0)
        test_row.setSpacing(8)
        self.custom_test_button = QPushButton("Test connection")
        self.custom_test_button.setObjectName("Secondary")
        self.custom_test_button.setToolTip(
            "Send one small Chat Completions request using this Model ID and API key."
        )
        self.custom_test_button.clicked.connect(self._test_custom_provider)
        test_row.addWidget(self.custom_test_button)
        self.custom_test_status = QLabel("")
        self.custom_test_status.setWordWrap(True)
        self.custom_test_status.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        test_row.addWidget(self.custom_test_status, 1)
        self.custom_test_row.setVisible(False)
        layout.addWidget(self.custom_test_row)
        self.key_hint = _hint(
            "Keys are saved in your Windows user environment variables (for example "
            "DEEPSEEK_API_KEY) and handed only to the Freefall brain on this PC. They are "
            "never shown again or written to the app's settings file."
        )
        layout.addWidget(self.key_hint)
        layout.addStretch(1)
        return page

    def _voice_page(self) -> QWidget:
        page, layout = self._page()
        self._page_title(layout, "Voice", "Hold one shortcut to talk from any app.")
        layout.addWidget(_section("PUSH TO TALK"))
        self.hotkey_edit = QLineEdit()
        self.hotkey_edit.setPlaceholderText("ctrl+space")
        layout.addWidget(_label("Talk shortcut"))
        layout.addWidget(self.hotkey_edit)
        layout.addWidget(_hint("Hold every key in the shortcut while you speak, then let go. Use ctrl+space, ctrl+shift+space, alt+space, and so on."))
        layout.addWidget(_section("MICROPHONE"))
        self.mic_combo = ChevronComboBox()
        self.mic_combo.addItem("System default", "")
        for device in input_devices():
            suffix = " · default" if device["default"] else ""
            label = f"{device['name']}{suffix}"
            self.mic_combo.addItem(label, str(device["index"]))
        layout.addWidget(self.mic_combo)
        self.speak_check = ToggleCheckBox("Speak replies aloud")
        layout.addWidget(self.speak_check)
        layout.addWidget(
            _hint(
                "Voice input is transcribed by DeepSeek's speech-to-text using DEEPSEEK_API_KEY. "
                "Audio leaves this PC while you hold the talk shortcut or while Live listening is "
                "on. Live keeps the microphone open, pauses while replies are spoken, and sends each "
                "utterance to DeepSeek. Replies are written in the popover; speaking them is optional."
            )
        )
        if not read_user_env(VOICE_ASR_ENV):
            warn = QLabel("Voice is off until a DeepSeek key is saved in Models.")
            warn.setStyleSheet(f"color: {Palette.amber}; font-size: 9pt;")
            warn.setWordWrap(True)
            layout.addWidget(warn)
        layout.addStretch(1)
        return page

    def _behaviour_page(self) -> QWidget:
        page, layout = self._page()
        self._page_title(layout, "Behaviour", "How Freefall works by default, and what it is allowed to do.")

        card, body = self._card("MODE & CAPTURE")
        body.addWidget(_label("Default mode"))
        self.mode_combo = ChevronComboBox()
        for mode, label, _help in MODES:
            self.mode_combo.addItem(label, mode)
        self.mode_combo.currentIndexChanged.connect(self._mode_hint)
        body.addWidget(self.mode_combo)
        self.mode_hint = _hint("")
        body.addWidget(self.mode_hint)
        body.addSpacing(6)
        body.addWidget(_label("Full-screen capture"))
        self.display_combo = ChevronComboBox()
        self.display_combo.addItem("Automatic - the target window, otherwise the pointer's display", 0)
        for row in displays():
            self.display_combo.addItem(str(row["label"]), int(row["id"]))
        body.addWidget(self.display_combo)
        body.addWidget(
            _hint(
                "Automatic follows the app you name, or the display where the pointer is when you "
                "invoke Freefall. Background mode captures only its target app."
            )
        )
        self.drive_check = ToggleCheckBox("Allow Drive mode")
        body.addWidget(self.drive_check)
        body.addWidget(_hint("Drive uses your real mouse and keyboard. Esc twice stops it."))
        layout.addWidget(card)

        card, body = self._card("LIMITS")
        body.addWidget(_label("Longest a task may run"))
        self.seconds_spin = NoWheelSpinBox()
        self.seconds_spin.setRange(10, 900)
        self.seconds_spin.setSingleStep(10)
        self.seconds_spin.setSuffix(" seconds")
        body.addWidget(self.seconds_spin)
        self.unlimited_runtime_check = ToggleCheckBox("No time limit")
        self.unlimited_runtime_check.toggled.connect(self._runtime_limit_toggled)
        body.addWidget(self.unlimited_runtime_check)
        self.unlimited_turns_check = ToggleCheckBox("No limit on planning turns")
        body.addWidget(self.unlimited_turns_check)
        body.addWidget(
            _hint(
                "With No time limit on, a task runs until it finishes or you stop it. Turn it off "
                "to use the seconds above. Planning-turn limits and safety checks still apply."
            )
        )
        layout.addWidget(card)

        card, body = self._card("SPEED")
        self.fast_mode_check = ToggleCheckBox("Fast mode")
        self.fast_mode_check.toggled.connect(lambda _checked: self._update_privacy_view())
        body.addWidget(self.fast_mode_check)
        body.addWidget(
            _hint(
                "Skips the extra hosted safety-model call for each action and sends smaller, "
                "fresher frames. This is faster, but relies on Freefall's local safety rules for "
                "doubtful actions. Turn it off for the strict hosted checks."
            )
        )
        layout.addWidget(card)

        card, body = self._card("ACTION CONFIRMATIONS")
        self.auto_approve_check = ToggleCheckBox("Auto-approve safety confirmations", danger=True)
        body.addWidget(self.auto_approve_check)
        auto_hint = _hint(
            "Sends, deletes, pays, closes and changes things without showing the Allow/Deny "
            "card. Esc twice still stops it, and some hard safety blocks still apply. Enable "
            "only while you can watch."
        )
        auto_hint.setStyleSheet(f"color: {Palette.amber_dark}; font-size: 9pt;")
        body.addWidget(auto_hint)
        layout.addWidget(card)

        card, body = self._card("FLOATING BUTTON")
        self.overlay_check = ToggleCheckBox("Show floating status pill")
        body.addWidget(self.overlay_check)
        body.addWidget(_hint("A small status pill appears over the desktop while Freefall works."))
        self.launcher_check = ToggleCheckBox("Show floating Freefall button")
        body.addWidget(self.launcher_check)
        body.addWidget(
            _hint(
                "Click it to reopen the popover and drag it to move it. It hides while the "
                "popover is open."
            )
        )
        layout.addWidget(card)

        card, body = self._card("PHONE ACCESS")
        self.phone_check = ToggleCheckBox("Allow phone access")
        body.addWidget(self.phone_check)
        body.addWidget(
            _hint(
                "The server listens only on 127.0.0.1. Use Tailscale for access away from home, "
                "and never port-forward this server to the internet."
            )
        )
        port_row = QHBoxLayout()
        port_row.setSpacing(12)
        port_row.addWidget(_label("Local server port"))
        self.phone_port_spin = NoWheelSpinBox()
        self.phone_port_spin.setRange(1024, 65535)
        self.phone_port_spin.setSuffix(" port")
        port_row.addWidget(self.phone_port_spin, 1)
        body.addLayout(port_row)
        body.addWidget(_label("Phone pairing code"))
        self.phone_code_edit = QLineEdit()
        self.phone_code_edit.setReadOnly(True)
        self.phone_code_edit.setMaxLength(16)
        body.addWidget(self.phone_code_edit)
        self.phone_reset_button = QPushButton("Reset pairing")
        self.phone_reset_button.setObjectName("Secondary")
        self.phone_reset_button.clicked.connect(self._reset_phone_pairing)
        reset_row = QHBoxLayout()
        reset_row.addWidget(self.phone_reset_button)
        reset_row.addStretch(1)
        body.addLayout(reset_row)
        body.addWidget(
            _hint(
                "Reset pairing invalidates every paired phone immediately. Run the setup helper or "
                "use the Tailscale Serve address printed by the Phone access helper."
            )
        )
        layout.addWidget(card)

        layout.addStretch(1)
        return page

    def _privacy_page(self) -> QWidget:
        page, layout = self._page()
        self._page_title(layout, "Privacy", "What leaves this PC, and to whom.")
        self.privacy_text = QLabel()
        self.privacy_text.setWordWrap(True)
        self.privacy_text.setStyleSheet(f"color: {Palette.ink2}; font-size: 9.5pt;")
        layout.addWidget(self.privacy_text)
        layout.addWidget(_section("ACCEPTED RECIPIENTS"))
        self.consent_list = QLabel()
        self.consent_list.setWordWrap(True)
        self.consent_list.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.consent_list)
        forget = QPushButton("Forget accepted recipients")
        forget.clicked.connect(self._forget_consent)
        layout.addWidget(forget, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(
            _hint(
                "Freefall has no telemetry. The planner you pick receives the screen and text; "
                "when its key is available it also performs the safety check, otherwise the "
                "offline checker runs on this PC. DeepSeek speech-to-text receives voice while you "
                "hold the talk shortcut or while Live listening is on."
            )
        )
        layout.addStretch(1)
        return page

    def _about_page(self) -> QWidget:
        page, layout = self._page()
        self._page_title(layout, "About Freefall", "The tray companion for Windows.")
        rows = [
            ("Tray app", f"{__version__} (Windows GUI preview)"),
        ]
        if self.controller is not None:
            rows.extend(
                [
                    ("Brain", self.controller.brain_state_label()),
                    ("Planner", self.base.spec),
                    ("Install", str(self.controller.install.root) if self.controller.install else "not found"),
                ]
            )
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(8)
        for key, value in rows:
            name = QLabel(key)
            name.setStyleSheet(f"color: {Palette.ink3}; font-size: 9pt;")
            val = QLabel(value)
            val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(name, val)
        layout.addLayout(form)
        if self.controller is not None:
            layout.addWidget(_section("BRAIN LOG"))
            log = QPlainTextEdit()
            log.setReadOnly(True)
            log.setMaximumHeight(150)
            log.setStyleSheet(f"background: {Palette.sunken}; color: {Palette.ink2}; border: none; border-radius: 9px;")
            log.setPlainText("\n".join(self.controller.brain_notes()) or "No notes from the brain yet.")
            layout.addWidget(log)
            buttons = QHBoxLayout()
            retry = QPushButton("Restart brain")
            retry.clicked.connect(self._restart_brain)
            buttons.addWidget(retry)
            buttons.addStretch(1)
            layout.addLayout(buttons)
        layout.addStretch(1)
        return page

    # -------------------------------------------------------------------- state
    def _is_custom(self) -> bool:
        return str(self.provider_combo.currentData() or "") == CUSTOM_PROVIDER_ID

    def _custom_draft_by_id(self, provider_id: str) -> CustomProvider | None:
        return next((item for item in self._custom_drafts if item.id == provider_id), None)

    def _active_custom_draft(self) -> CustomProvider | None:
        return self._custom_draft_by_id(self._custom_active_id)

    def _populate_custom_combo(self) -> None:
        was_loading = self._custom_loading
        self._custom_loading = True
        self.custom_saved_combo.blockSignals(True)
        self.custom_saved_combo.clear()
        for item in self._custom_drafts:
            self.custom_saved_combo.addItem(item.name or "Untitled custom provider", item.id)
        if self._custom_active_id:
            index = self.custom_saved_combo.findData(self._custom_active_id)
            if index >= 0:
                self.custom_saved_combo.setCurrentIndex(index)
        self.custom_saved_combo.blockSignals(False)
        self._custom_loading = was_loading
        self._update_custom_visibility()

    def _refresh_custom_combo_labels(self) -> None:
        was_loading = self._custom_loading
        self._custom_loading = True
        self.custom_saved_combo.blockSignals(True)
        for index, item in enumerate(self._custom_drafts):
            if index < self.custom_saved_combo.count():
                self.custom_saved_combo.setItemText(index, item.name or "Untitled custom provider")
        if self._custom_active_id:
            selected = self.custom_saved_combo.findData(self._custom_active_id)
            if selected >= 0:
                self.custom_saved_combo.setCurrentIndex(selected)
        self.custom_saved_combo.blockSignals(False)
        self._custom_loading = was_loading

    def _update_custom_visibility(self) -> None:
        custom = self._is_custom()
        self.custom_box.setVisible(custom)
        self.custom_test_row.setVisible(custom)
        self.model_label.setText("Model ID" if custom else "Model")
        self.model_edit.setPlaceholderText(
            "Model identifier expected by the endpoint" if custom else "For example deepseek-flash"
        )
        self.custom_new_button.setEnabled(custom)
        self.custom_remove_button.setEnabled(custom and self._active_custom_draft() is not None)
        self.custom_saved_combo.setEnabled(custom and bool(self._custom_drafts))
        self.custom_test_button.setEnabled(
            custom and self._active_custom_draft() is not None and not self._custom_testing
        )

    def _sync_active_custom(self) -> None:
        draft = self._active_custom_draft()
        if draft is None:
            return
        updated = replace(
            draft,
            name=self.custom_name_edit.text().strip(),
            base_url=self.custom_base_edit.text().strip(),
            model=self.model_edit.text().strip(),
        )
        if updated != draft:
            self._custom_drafts[self._custom_drafts.index(draft)] = updated

    def _custom_field_changed(self, _text: str = "") -> None:
        if self._custom_loading or not self._loaded or not self._is_custom():
            return
        self._sync_active_custom()
        self._refresh_custom_combo_labels()
        self._reset_custom_probe()

    def _model_edited(self, _text: str = "") -> None:
        if self._custom_loading or not self._loaded or not self._is_custom():
            return
        self._sync_active_custom()
        self._reset_custom_probe()

    def _create_custom_draft(self) -> CustomProvider:
        existing = {item.id for item in self._custom_drafts} | self._custom_base_ids
        draft = CustomProvider(new_custom_provider_id("provider", existing), "", "", "")
        self._custom_drafts.append(draft)
        return draft

    def _select_custom_draft(self, provider_id: str) -> bool:
        draft = self._custom_draft_by_id(provider_id)
        if draft is None:
            return False
        self._custom_active_id = draft.id
        was_loading = self._custom_loading
        self._custom_loading = True
        self.custom_saved_combo.blockSignals(True)
        index = self.custom_saved_combo.findData(draft.id)
        if index >= 0:
            self.custom_saved_combo.setCurrentIndex(index)
        self.custom_saved_combo.blockSignals(False)
        self.custom_name_edit.setText(draft.name)
        self.custom_base_edit.setText(draft.base_url)
        self.model_edit.setText(draft.model)
        self.key_edit.blockSignals(True)
        self.key_edit.clear()
        self.key_edit.blockSignals(False)
        self._custom_loading = was_loading
        self._update_custom_visibility()
        self._update_provider_view()
        self._update_privacy_view()
        self._reset_custom_probe()
        return True

    def _new_custom_provider(self) -> None:
        if not self._is_custom():
            return
        draft = self._create_custom_draft()
        self._custom_active_id = draft.id
        self._populate_custom_combo()
        self._select_custom_draft(draft.id)
        self.custom_name_edit.setFocus()

    def _remove_custom_provider(self) -> None:
        draft = self._active_custom_draft()
        if draft is None:
            return
        if draft.id in self._custom_base_ids:
            answer = QMessageBox.question(
                self,
                "Remove custom provider",
                f'Remove "{draft.name or "this custom provider"}"? Its saved API key will be deleted '
                "when you click Save.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        index = self._custom_drafts.index(draft)
        self._custom_keys.pop(draft.env_var, None)
        self._custom_drafts.pop(index)
        self._custom_active_id = ""
        self._populate_custom_combo()
        if self._custom_drafts:
            next_item = self._custom_drafts[min(index, len(self._custom_drafts) - 1)]
            self._select_custom_draft(next_item.id)
        elif self._is_custom():
            self.provider_combo.setCurrentIndex(self.provider_combo.findData("deepseek"))
        else:
            self._update_custom_visibility()
            self._update_provider_view()

    def _custom_profile_changed(self, index: int) -> None:
        if self._custom_loading or index < 0 or not self._is_custom():
            return
        provider_id = str(self.custom_saved_combo.itemData(index) or "")
        if not provider_id:
            return
        self._sync_active_custom()
        self._select_custom_draft(provider_id)

    def _reset_custom_probe(self) -> None:
        if self._custom_testing:
            return
        self.custom_test_status.setText("")
        self._update_custom_visibility()

    def _test_custom_provider(self) -> None:
        self._sync_active_custom()
        draft = self._active_custom_draft()
        if draft is None:
            QMessageBox.warning(self, "Custom API provider", "Add a custom provider first.")
            return
        try:
            clean = validate_custom_provider(draft.id, draft.name, draft.base_url, draft.model)
        except ValueError as exc:
            QMessageBox.warning(self, "Custom API provider", str(exc))
            return
        api_key = (
            self._custom_keys.get(clean.env_var)
            or self.key_edit.text().strip()
            or read_user_env(clean.env_var)
            or ""
        )
        if not api_key:
            QMessageBox.warning(
                self,
                "API key needed",
                f"{clean.name} needs an API key before its connection can be tested.",
            )
            return
        self._custom_testing = True
        self.custom_test_button.setEnabled(False)
        self.custom_test_status.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        self.custom_test_status.setText("Testing connection...")

        def worker() -> None:
            try:
                ok, message = probe_openai_compatible(clean.base_url, clean.model, api_key)
            except Exception as exc:  # noqa: BLE001 - the queued result must always arrive
                ok, message = False, f"The connection test failed: {type(exc).__name__}"
            try:
                self._probe_bridge.finished.emit(ok, message)
            except RuntimeError:
                pass

        threading.Thread(target=worker, name="freefall-custom-provider-test", daemon=True).start()

    def _probe_finished(self, ok: bool, message: str) -> None:
        self._custom_testing = False
        self._update_custom_visibility()
        self.custom_test_status.setStyleSheet(
            f"color: {Palette.green if ok else Palette.red}; font-size: 9pt;"
        )
        self.custom_test_status.setText(message)

    def _load(self) -> None:
        settings = self.settings
        self._custom_drafts = deepcopy(normalize_custom_providers(settings.custom_providers))
        self._custom_base_ids = {item.id for item in self._custom_drafts}
        self._custom_keys.clear()
        self._custom_active_id = (
            settings.custom_provider_id
            if any(item.id == settings.custom_provider_id for item in self._custom_drafts)
            else ""
        )
        if settings.provider == CUSTOM_PROVIDER_ID and not self._custom_active_id and self._custom_drafts:
            self._custom_active_id = self._custom_drafts[0].id
        self._custom_loading = True
        self._populate_custom_combo()
        self.provider_combo.blockSignals(True)
        index = self.provider_combo.findData(settings.provider)
        if index >= 0:
            self.provider_combo.setCurrentIndex(index)
        self.provider_combo.blockSignals(False)
        if settings.provider == CUSTOM_PROVIDER_ID and self._active_custom_draft() is not None:
            self._custom_loading = False
            self._select_custom_draft(self._custom_active_id)
        else:
            self.model_edit.setText(settings.model_label)
            self._custom_loading = False
            self.key_edit.blockSignals(True)
            self.key_edit.clear()
            self.key_edit.blockSignals(False)
            self._update_custom_visibility()
            self._update_provider_view()
            self._update_privacy_view()
        self.hotkey_edit.setText(settings.hotkey)
        mic_index = self.mic_combo.findData(str(settings.microphone or ""))
        if mic_index >= 0:
            self.mic_combo.setCurrentIndex(mic_index)
        self.speak_check.setChecked(settings.speak_replies)
        mode_index = self.mode_combo.findData(settings.mode)
        if mode_index >= 0:
            self.mode_combo.setCurrentIndex(mode_index)
        self._mode_hint()
        self.seconds_spin.setValue(int(settings.task_timeout_s))
        self.unlimited_runtime_check.setChecked(bool(getattr(settings, "unlimited_runtime", True)))
        self._runtime_limit_toggled(self.unlimited_runtime_check.isChecked())
        self.unlimited_turns_check.setChecked(bool(settings.unlimited_turns))
        self.fast_mode_check.setChecked(bool(settings.fast_mode))
        self.overlay_check.setChecked(settings.show_overlay)
        self.drive_check.setChecked(bool(settings.drive_allowed))
        self.auto_approve_check.setChecked(bool(settings.auto_approve))
        self.launcher_check.setChecked(bool(settings.show_launcher))
        self.phone_check.setChecked(bool(settings.phone_access))
        self.phone_port_spin.setValue(int(settings.phone_port))
        self._phone_reset = False
        self.phone_code_edit.setText(str(settings.phone_code))
        display_index = self.display_combo.findData(int(settings.display or 0))
        if display_index >= 0:
            self.display_combo.setCurrentIndex(display_index)
        self._loaded = True
        self._update_custom_visibility()
        self._update_provider_view()
        self._update_privacy_view()

    def _provider_changed(self, _index: int) -> None:
        if self._load_done:
            self._provider_changed_by_user = True
        provider_id = str(self.provider_combo.currentData() or "deepseek")
        if provider_id == CUSTOM_PROVIDER_ID:
            draft = self._active_custom_draft()
            if draft is None:
                draft = self._custom_draft_by_id(self.settings.custom_provider_id)
            if draft is None and self._custom_drafts:
                draft = self._custom_drafts[0]
            if draft is None:
                draft = self._create_custom_draft()
            self._populate_custom_combo()
            self._select_custom_draft(draft.id)
            return
        provider = provider_for(provider_id)
        self._custom_loading = True
        self.model_edit.setText(provider.default_model)
        self._custom_loading = False
        self._remove_key = False
        self.key_edit.blockSignals(True)
        self.key_edit.clear()
        self.key_edit.blockSignals(False)
        self._custom_testing = False
        self._update_custom_visibility()
        self._update_provider_view()
        self._update_privacy_view()

    def _reset_phone_pairing(self) -> None:
        self._phone_reset = True
        self.phone_code_edit.setText(new_pairing_code())

    @property
    def _load_done(self) -> bool:
        return hasattr(self, "_loaded") and self._loaded

    def _update_provider_view(self, initial: bool = False) -> None:
        provider_id = str(self.provider_combo.currentData() or "deepseek")
        if provider_id == CUSTOM_PROVIDER_ID:
            draft = self._active_custom_draft()
            self.forget_button.setVisible(False)
            if draft is None:
                self.key_edit.setEnabled(False)
                self.key_label.setText("API key")
                self.key_edit.setPlaceholderText("Add a custom provider first")
                self.key_status.setText("")
                return
            env = draft.env_var
            self.key_edit.setEnabled(True)
            self.key_label.setText(f"API key ({env})")
            pending = bool(self._custom_keys.get(env))
            saved = self._key_present(env)
            if pending:
                self.key_edit.setPlaceholderText("A new key will be saved when you click Save")
            elif saved:
                self.key_edit.setPlaceholderText("A key is saved — type to replace it")
            else:
                self.key_edit.setPlaceholderText("Paste your API key")
            self._refresh_key_status()
            return
        provider = provider_for(provider_id)
        if provider.local:
            self.key_label.setText("Key")
            self.key_edit.setEnabled(False)
            self.key_edit.setPlaceholderText("No key needed for a local model")
            self.forget_button.setVisible(False)
            self.key_status.setText("Local model — no API key needed. Make sure Ollama is running.")
        else:
            self.key_edit.setEnabled(True)
            self.key_label.setText(f"API key ({provider.env_var})")
            self.key_edit.setPlaceholderText(
                "A key is saved — type to replace it" if self._key_present(provider.env_var) else "Paste your API key"
            )
            self.forget_button.setVisible(self._key_present(provider.env_var) and not self._remove_key)
            self._refresh_key_status()

    def _key_present(self, env: str) -> bool:
        return bool(read_user_env(env))

    def _refresh_key_status(self) -> None:
        if self._is_custom():
            draft = self._active_custom_draft()
            if draft is None:
                self.key_status.setText("")
                return
            env = draft.env_var
            typed = self._custom_keys.get(env, "")
            if typed:
                status = "This key will be saved when you click Save."
                if self._key_present(env):
                    status += f" It replaces the saved key in {env}."
                self.key_status.setText(status)
            elif self._key_present(env):
                self.key_status.setText(f"A key is saved in {env}. You can leave this blank to keep it.")
            else:
                self.key_status.setText(
                    f"No key is saved in {env}. Enter the API key for this custom provider."
                )
            return
        provider = provider_for(str(self.provider_combo.currentData() or ""))
        if provider.local:
            return
        typed = self.key_edit.text().strip()
        if self._remove_key and not typed:
            self.key_status.setText("The saved key will be removed when you click Save.")
        elif typed:
            status = "This key will be saved when you click Save."
            if self._key_present(provider.env_var):
                status += f" It replaces the one already saved in {provider.env_var}."
            self.key_status.setText(status)
        elif self._key_present(provider.env_var):
            self.key_status.setText(f"A key is saved in {provider.env_var}. You can leave this blank to keep it.")
        else:
            self.key_status.setText(f"No key is saved in {provider.env_var}. Tasks using this model will fail until you add one.")

    def _key_typed(self, _text: str) -> None:
        if self._is_custom():
            if self._custom_loading:
                return
            draft = self._active_custom_draft()
            if draft is None:
                return
            env = draft.env_var
            typed = self.key_edit.text().strip()
            if typed:
                self._custom_keys[env] = typed
            else:
                self._custom_keys.pop(env, None)
            self._update_provider_view()
            self._reset_custom_probe()
            return
        if self.key_edit.text().strip():
            self._remove_key = False
        self._refresh_key_status()

    def _forget_key(self) -> None:
        if self._is_custom():
            return
        provider = provider_for(str(self.provider_combo.currentData() or ""))
        if provider.local:
            return
        self._remove_key = True
        self.key_edit.clear()
        self._update_provider_view()

    def _mode_hint(self, _index: int = 0) -> None:
        mode = str(self.mode_combo.currentData() or "")
        help_text = next((help_ for name, _label, help_ in MODES if name == mode), "")
        self.mode_hint.setText(help_text)

    def _runtime_limit_toggled(self, checked: bool) -> None:
        self.seconds_spin.setEnabled(not checked)

    def _forget_consent(self) -> None:
        self.out_reset_consent = True
        self.consent_list.setText("Accepted recipients will be forgotten when you click Save.")

    def _restart_brain(self) -> None:
        if self.controller is not None:
            self.controller.retry_brain()
            QMessageBox.information(self, "Freefall", "The brain is restarting. Watch its status in the tray popover.")

    def _page_changed(self, row: int) -> None:
        if row >= 0:
            self.stack.setCurrentIndex(row)
            current = self.stack.currentWidget()
            if isinstance(current, QScrollArea):
                current.verticalScrollBar().setValue(0)
                QTimer.singleShot(0, lambda area=current: area.verticalScrollBar().setValue(0))

    def _update_privacy_view(self) -> None:
        provider_id = str(self.provider_combo.currentData() or "deepseek")
        if provider_id == CUSTOM_PROVIDER_ID:
            draft = self._active_custom_draft()
            if draft is None:
                planner = "your custom OpenAI-compatible provider"
            else:
                try:
                    host = urlsplit(draft.base_url).hostname or draft.base_url
                except ValueError:
                    host = draft.base_url
                planner = f"{draft.name or 'your custom provider'} (custom OpenAI-compatible endpoint at {host})"
        else:
            provider = provider_for(provider_id)
            if provider.local:
                planner = "your local Ollama model (nothing leaves this PC for planning)"
            else:
                planner = provider.label
        voice = "DeepSeek (speech-to-text, only while you hold the talk shortcut)"
        if hasattr(self, "fast_mode_check") and self.fast_mode_check.isChecked():
            safety = (
                "With Fast mode on, safety decisions use the local checker on this PC. "
                "Turn Fast mode off for the hosted safety model."
            )
        else:
            safety = (
                "The safety check uses the same provider when its key is available, otherwise "
                "the offline checker on this PC."
            )
        self.privacy_text.setText(
            f"While a task runs, Freefall sends your screen, the text of the app in use, and your "
            f"request to {planner}. Voice recordings go to {voice} when you use them. {safety} "
            f"There is no telemetry."
        )
        accepted = [item for item in self.settings.accepted if isinstance(item, str)]
        if self.out_reset_consent:
            return
        if accepted:
            self.consent_list.setText("\n".join(f"• {item}" for item in accepted))
        else:
            self.consent_list.setText("Nothing accepted yet. Freefall asks before the first real task.")

    # --------------------------------------------------------------------- save
    def _save(self) -> None:
        provider_id = str(self.provider_combo.currentData() or "deepseek")
        custom_selected = provider_id == CUSTOM_PROVIDER_ID
        if custom_selected:
            self._sync_active_custom()
            if self._active_custom_draft() is None:
                QMessageBox.warning(self, "Custom API provider", "Add or select a custom provider first.")
                return

        # An untouched, unsaved draft can be left behind when the user looked
        # at the Custom option and then went back to a predefined provider.
        self._custom_drafts = [
            item
            for item in self._custom_drafts
            if item.id in self._custom_base_ids
            or item.id == self._custom_active_id
            or bool(item.name or item.base_url or item.model)
        ]

        validated: list[CustomProvider] = []
        seen_names: dict[str, str] = {}
        for item in self._custom_drafts:
            try:
                clean = validate_custom_provider(item.id, item.name, item.base_url, item.model)
            except ValueError as exc:
                self.sidebar.setCurrentRow(0)
                label = item.name.strip() or "This custom provider"
                QMessageBox.warning(self, "Custom API provider", f"{label}: {exc}")
                return
            folded = clean.name.casefold()
            if folded in seen_names:
                QMessageBox.warning(
                    self,
                    "Custom API provider",
                    f'Two custom providers are named "{clean.name}". Give each one a unique name.',
                )
                return
            seen_names[folded] = clean.id
            env_name = clean.env_var
            if not self._custom_keys.get(env_name) and not self._key_present(env_name):
                QMessageBox.warning(
                    self,
                    "API key needed",
                    f"{clean.name} needs an API key. Enter its key in Settings > Models before saving.",
                )
                return
            validated.append(clean)
        self._custom_drafts = validated

        if custom_selected:
            active = self._active_custom_draft()
            if active is None:
                QMessageBox.warning(self, "Custom API provider", "Add or select a custom provider first.")
                return
            model = active.model
        else:
            provider = provider_for(provider_id)
            model = self.model_edit.text().strip() or provider.default_model
            if not model:
                QMessageBox.warning(self, "Freefall", "Pick a model name first.")
                return

        hotkey_text = self.hotkey_edit.text().strip().lower()
        try:
            parse_hotkey(hotkey_text)
        except ValueError as exc:
            self.sidebar.setCurrentRow(1)
            QMessageBox.warning(self, "Freefall", f"That talk shortcut is not valid: {exc}")
            return
        typed_key = self.key_edit.text().strip() if not custom_selected else ""
        if not custom_selected and not provider.local:
            has_key = bool(read_user_env(provider.env_var))
            if not typed_key and not has_key and not self._remove_key:
                answer = QMessageBox.question(
                    self,
                    "No API key",
                    f"{provider.label} needs {provider.env_var}. Save anyway? Tasks using it will fail until you add a key.",
                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer != QMessageBox.StandardButton.Save:
                    return

        auto_approve = self.auto_approve_check.isChecked()
        if auto_approve and not self.settings.auto_approve:
            answer = QMessageBox.question(
                self,
                "Auto-approve every action?",
                "Freefall will send, delete, pay, close and change things without showing "
                "the Allow/Deny card. Esc twice still stops it, and some hard safety blocks "
                "still apply.\n\nTurn this on only while you can watch.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        settings = deepcopy(self.settings)
        settings.custom_providers = list(self._custom_drafts)
        if self._active_custom_draft() is not None:
            settings.custom_provider_id = self._custom_active_id
        else:
            settings.custom_provider_id = ""
        if custom_selected:
            settings.provider = CUSTOM_PROVIDER_ID
        else:
            settings.provider = provider.id
        settings.model = model
        settings.hotkey = hotkey_text
        settings.microphone = str(self.mic_combo.currentData() or "")
        settings.speak_replies = self.speak_check.isChecked()
        settings.mode = str(self.mode_combo.currentData() or "dry-run")
        settings.task_timeout_s = int(self.seconds_spin.value())
        settings.unlimited_runtime = self.unlimited_runtime_check.isChecked()
        settings.unlimited_turns = self.unlimited_turns_check.isChecked()
        settings.fast_mode = self.fast_mode_check.isChecked()
        settings.show_overlay = self.overlay_check.isChecked()
        settings.drive_allowed = self.drive_check.isChecked()
        settings.auto_approve = auto_approve
        settings.show_launcher = self.launcher_check.isChecked()
        settings.phone_access = self.phone_check.isChecked()
        settings.phone_port = int(self.phone_port_spin.value())
        if getattr(self, "_phone_reset", False):
            settings.rotate_phone_credentials()
            settings.phone_code = self.phone_code_edit.text().strip().upper()
        settings.display = int(self.display_combo.currentData() or 0)

        # A changed or removed custom endpoint is a different recipient: make
        # the next task ask for consent again. This includes a displayed name
        # change, so the consent card can never silently name a different host.
        old_custom = {item.id: item for item in self.settings.custom_providers}
        new_custom = {item.id: item for item in self._custom_drafts}
        changed_ids = {
            vendor
            for vendor, old in old_custom.items()
            if vendor not in new_custom or new_custom[vendor] != old
        }
        if changed_ids:
            settings.forget_custom_consents(changed_ids)
        if self.out_reset_consent:
            settings.reset_consent()
        self.out_settings = settings

        if custom_selected or provider.local:
            self.out_key = None
            self.out_remove_key = False
        else:
            self.out_key = typed_key or None
            self.out_remove_key = bool(self._remove_key and not typed_key)
        remaining_envs = {item.env_var for item in self._custom_drafts}
        self.out_custom_keys = {
            env: value for env, value in self._custom_keys.items() if env in remaining_envs
        }
        remaining_ids = {item.id for item in self._custom_drafts}
        self.out_custom_remove_keys = {
            item.env_var
            for item in self.settings.custom_providers
            if item.id not in remaining_ids
        }
        self.accept()


class ConsentDialog(QDialog):
    """The one-screen disclosure before a real task sends anything."""

    def __init__(self, services: list[str], mode_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Share with Freefall?")
        self.setModal(True)
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(12)
        title = QLabel("Share this screen with Freefall?")
        title.setObjectName("Title")
        layout.addWidget(title)
        text = QLabel(
            f"{mode_text} While this runs, Freefall sends your screen, the text of the app in use "
            f"and your request to:"
        )
        text.setWordWrap(True)
        text.setStyleSheet(f"color: {Palette.ink2};")
        layout.addWidget(text)
        for service in services:
            row = QLabel(f"•  {service}")
            row.setWordWrap(True)
            row.setStyleSheet(f"background: {Palette.sunken}; border-radius: 9px; padding: 9px 11px;")
            layout.addWidget(row)
        note = QLabel(
            "Freefall sends nothing before you accept. Esc twice stops a task, and closing the "
            "tray app stops its brain. Your answer is remembered for these recipients."
        )
        note.setWordWrap(True)
        note.setObjectName("Hint")
        layout.addWidget(note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Not now")
        cancel.clicked.connect(self.reject)
        accept = QPushButton("Share and continue")
        accept.setObjectName("Primary")
        accept.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(accept)
        layout.addLayout(buttons)
