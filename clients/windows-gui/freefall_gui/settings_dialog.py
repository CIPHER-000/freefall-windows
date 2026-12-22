"""Settings for models, voice, behaviour and privacy."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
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

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(Palette.ink2 if self.isEnabled() else Palette.ink3), 1.6))
        x = self.width() - 17
        y = self.height() / 2
        painter.drawLine(QPointF(x - 4, y - 2), QPointF(x, y + 2))
        painter.drawLine(QPointF(x, y + 2), QPointF(x + 4, y - 2))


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
        self.out_reset_consent = False
        self._remove_key = False
        self._provider_changed_by_user = False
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
        self.stack.addWidget(self._models_page())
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
        layout.addWidget(_label("Model"))
        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("For example deepseek-flash")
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
        layout.addWidget(
            _hint(
                "Keys are saved in your Windows user environment variables (for example "
                "DEEPSEEK_API_KEY) and handed only to the Freefall brain on this PC. They are "
                "never shown again or written to the app's settings file."
            )
        )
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
        self.seconds_spin = QSpinBox()
        self.seconds_spin.setRange(10, 900)
        self.seconds_spin.setSingleStep(10)
        self.seconds_spin.setSuffix(" seconds")
        body.addWidget(self.seconds_spin)
        self.unlimited_turns_check = ToggleCheckBox("No limit on planning turns")
        body.addWidget(self.unlimited_turns_check)
        body.addWidget(
            _hint(
                "Keep planning until the task finishes, you stop it, or this time limit is reached. "
                "Safety checks still apply."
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
        self.phone_port_spin = QSpinBox()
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
    def _load(self) -> None:
        settings = self.settings
        index = self.provider_combo.findData(settings.provider)
        if index >= 0:
            self.provider_combo.setCurrentIndex(index)
        self.model_edit.setText(settings.model_label)
        self._update_provider_view(initial=True)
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
        self._update_privacy_view()

    def _provider_changed(self, _index: int) -> None:
        if self._load_done:
            self._provider_changed_by_user = True
            provider = provider_for(str(self.provider_combo.currentData() or ""))
            self.model_edit.setText(provider.default_model)
            self._remove_key = False
            self.key_edit.blockSignals(True)
            self.key_edit.clear()
            self.key_edit.blockSignals(False)
            self._update_privacy_view()
        self._update_provider_view()

    def _reset_phone_pairing(self) -> None:
        self._phone_reset = True
        self.phone_code_edit.setText(new_pairing_code())

    @property
    def _load_done(self) -> bool:
        return hasattr(self, "_loaded") and self._loaded

    def _update_provider_view(self, initial: bool = False) -> None:
        provider_id = str(self.provider_combo.currentData() or "deepseek")
        provider = provider_for(provider_id)
        if not initial:
            self._loaded = True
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
        self._loaded = True

    def _key_present(self, env: str) -> bool:
        return bool(read_user_env(env))

    def _refresh_key_status(self) -> None:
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
        if self.key_edit.text().strip():
            self._remove_key = False
        self._refresh_key_status()

    def _forget_key(self) -> None:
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
        provider = provider_for(str(self.provider_combo.currentData() or "deepseek"))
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
        provider = provider_for(str(self.provider_combo.currentData() or "deepseek"))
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
        typed_key = self.key_edit.text().strip()
        if not provider.local:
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
        settings.provider = provider.id
        settings.model = model
        settings.hotkey = hotkey_text
        settings.microphone = str(self.mic_combo.currentData() or "")
        settings.speak_replies = self.speak_check.isChecked()
        settings.mode = str(self.mode_combo.currentData() or "dry-run")
        settings.task_timeout_s = int(self.seconds_spin.value())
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
        if self.out_reset_consent:
            settings.reset_consent()
        self.out_settings = settings
        if provider.local:
            self.out_key = None
            self.out_remove_key = False
        else:
            self.out_key = typed_key or None
            self.out_remove_key = bool(self._remove_key and not typed_key)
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
