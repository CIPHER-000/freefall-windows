"""The first-run welcome: what the tray app does, model status, and consent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__, paths
from .theme import Palette

if TYPE_CHECKING:
    from .app import FreefallController


class WelcomeDialog(QDialog):
    def __init__(self, controller: "FreefallController", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("Welcome to Freefall")
        self.setModal(True)
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(14)
        icon = QLabel()
        icon.setFixedSize(60, 60)
        pixmap = QPixmap(str(paths.resource("icon.png")))
        if not pixmap.isNull():
            icon.setPixmap(
                pixmap.scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        header.addWidget(icon)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Freefall for Windows")
        title.setObjectName("Title")
        titles.addWidget(title)
        subtitle = QLabel(f"Version {__version__} · a tray companion for the Freefall brain")
        subtitle.setObjectName("Subtitle")
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        layout.addLayout(header)

        intro = QLabel(
            "Freefall sits in your system tray. Click its icon to ask, hold the talk shortcut, or "
            "turn on Live listening and keep speaking."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        features = [
            "Ask from the tray, hold Ctrl+Space, or use Live for always-on listening.",
            "Dry-run and Guide show the plan; Background works inside the app you pick.",
            "Arrows, labels and an answer card show where Freefall is working.",
            "Esc twice stops a running task. Nothing is sent before you agree.",
        ]
        for line in features:
            row = QLabel(f"•  {line}")
            row.setWordWrap(True)
            row.setStyleSheet(f"color: {Palette.ink2};")
            layout.addWidget(row)

        card = QFrame()
        card.setObjectName("TaskCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(13, 11, 13, 11)
        card_layout.setSpacing(4)
        self.model_label = QLabel()
        self.model_label.setStyleSheet("font-weight: 600;")
        card_layout.addWidget(self.model_label)
        self.key_warn = QLabel()
        self.key_warn.setWordWrap(True)
        self.key_warn.setStyleSheet(f"color: {Palette.amber}; font-size: 9pt;")
        card_layout.addWidget(self.key_warn)
        layout.addWidget(card)

        disclosure = QLabel(
            "While Freefall works, your screen, the text of the app in use and your request go to "
            "the planner you choose. Voice recordings go to DeepSeek speech-to-text while you hold "
            "the talk shortcut or while Live listening is on. When a key is saved, the same provider performs the safety check; "
            "otherwise it runs on this PC. There is no telemetry."
        )
        disclosure.setWordWrap(True)
        disclosure.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        layout.addWidget(disclosure)
        self.consent = QCheckBox("I understand and want to use Freefall")
        self.consent.toggled.connect(self._refresh)
        layout.addWidget(self.consent)

        buttons = QHBoxLayout()
        settings = QPushButton("Model settings…")
        settings.clicked.connect(self._open_settings)
        buttons.addWidget(settings)
        buttons.addStretch(1)
        cancel = QPushButton("Later")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.start_button = QPushButton("Get started")
        self.start_button.setObjectName("Primary")
        self.start_button.clicked.connect(self._start)
        buttons.addWidget(self.start_button)
        layout.addLayout(buttons)
        self.refresh()

    def refresh(self) -> None:
        settings = self.controller.settings
        self.model_label.setText(f"Planner: {settings.label} · {settings.model_label}")
        has_key = settings.provider_key_present()
        if settings.info.local:
            self.key_warn.setText("Local model: make sure Ollama is running. Nothing is sent to a hosted planner.")
            self.key_warn.setStyleSheet(f"color: {Palette.ink2}; font-size: 9pt;")
        elif not has_key:
            self.key_warn.setText(f"No {settings.info.env_var} is saved yet. Open Model settings to add it.")
            self.key_warn.setStyleSheet(f"color: {Palette.amber}; font-size: 9pt;")
        else:
            self.key_warn.setText(f"API key found in {settings.info.env_var}.")
            self.key_warn.setStyleSheet(f"color: {Palette.green}; font-size: 9pt;")
        self.key_warn.setVisible(True)
        self.start_button.setEnabled(self.consent.isChecked() and (has_key or settings.info.local))

    def _refresh(self, _checked: bool = False) -> None:
        self.refresh()

    def _open_settings(self) -> None:
        self.controller.open_settings(parent=self, from_onboarding=True)
        self.refresh()

    def _start(self) -> None:
        self.controller.complete_onboarding()
        self.accept()
