from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QScrollArea  # noqa: E402

from freefall_gui import settings_dialog as sd  # noqa: E402
from freefall_gui.backend import brain_launch  # noqa: E402
from freefall_gui.settings import UNLIMITED_RUNTIME_SECONDS, Settings  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_runtime_limit_defaults_to_unlimited():
    settings = Settings()
    assert settings.unlimited_runtime is True
    assert settings.runtime_limit_s == UNLIMITED_RUNTIME_SECONDS
    settings = Settings(unlimited_runtime=False, task_timeout_s=760)
    assert settings.runtime_limit_s == 760


def test_brain_launch_gets_practical_unlimited_budget():
    install = SimpleNamespace(brain_python="python.exe")
    args, env = brain_launch(install, Settings(), 8765, "token")
    assert env["FREEFALL_MAX_SECONDS"] == str(UNLIMITED_RUNTIME_SECONDS)
    args, env = brain_launch(
        install,
        Settings(unlimited_runtime=False, task_timeout_s=123),
        8765,
        "token",
    )
    assert env["FREEFALL_MAX_SECONDS"] == "123"


def test_dialog_no_time_limit_toggle_disables_seconds(qapp, monkeypatch):
    monkeypatch.setattr(
        sd,
        "read_user_env",
        lambda name, default=None: "test-key" if name == "DEEPSEEK_API_KEY" else default,
    )
    dialog = sd.SettingsDialog(Settings())
    dialog.show()
    QApplication.processEvents()
    try:
        assert dialog.unlimited_runtime_check.isChecked()
        assert not dialog.seconds_spin.isEnabled()
        dialog.unlimited_runtime_check.setChecked(False)
        assert dialog.seconds_spin.isEnabled()
        dialog.seconds_spin.setValue(600)
        dialog._save()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.out_settings.unlimited_runtime is False
        assert dialog.out_settings.task_timeout_s == 600
        assert dialog.out_settings.runtime_limit_s == 600
    finally:
        dialog.deleteLater()


def _wheel_event(widget) -> QWheelEvent:
    pos = QPointF(widget.width() / 2, widget.height() / 2)
    global_pos = widget.mapToGlobal(QPoint(int(pos.x()), int(pos.y())))
    return QWheelEvent(
        pos,
        global_pos,
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def test_wheel_over_limits_and_choices_scrolls_page(qapp, monkeypatch):
    monkeypatch.setattr(
        sd,
        "read_user_env",
        lambda name, default=None: "test-key" if name == "DEEPSEEK_API_KEY" else default,
    )
    dialog = sd.SettingsDialog(Settings())
    dialog.resize(900, 680)
    dialog.show()
    dialog.sidebar.setCurrentRow(2)
    QApplication.processEvents()
    try:
        area = dialog.stack.currentWidget()
        assert isinstance(area, QScrollArea)
        assert area.verticalScrollBar().maximum() > 0

        mode = dialog.mode_combo
        mode.setCurrentIndex(0)
        area.verticalScrollBar().setValue(0)
        QApplication.sendEvent(mode, _wheel_event(mode))
        QApplication.processEvents()
        assert mode.currentIndex() == 0
        assert area.verticalScrollBar().value() > 0

        dialog.unlimited_runtime_check.setChecked(False)
        dialog.seconds_spin.setValue(600)
        area.verticalScrollBar().setValue(0)
        QApplication.sendEvent(dialog.seconds_spin, _wheel_event(dialog.seconds_spin))
        QApplication.processEvents()
        assert dialog.seconds_spin.value() == 600
        assert area.verticalScrollBar().value() > 0
    finally:
        dialog.deleteLater()
