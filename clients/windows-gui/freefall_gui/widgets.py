"""Small painted widgets shared by the popover and dialogs."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QLinearGradient,
    QPainter,
    QPainterPath,
)
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QPushButton, QSizePolicy, QWidget

from .theme import Palette


def icon_font(size: float = 10.5) -> QFont:
    families = set(QFontDatabase.families())
    for family in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if family in families:
            font = QFont(family)
            font.setPointSizeF(size)
            return font
    font = QFont("Segoe UI Symbol")
    font.setPointSizeF(size)
    return font


class DropMark(QWidget):
    """The orange Freefall drop, painted at any size."""

    def __init__(self, size: int = 18, parent: QWidget | None = None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName("Freefall")

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = self._size / 24.0
        painter.scale(scale, scale)
        path = QPainterPath()
        path.moveTo(1.8, 1.0)
        path.cubicTo(6.6, 2.3, 14.8, 4.7, 17.8, 8.6)
        path.cubicTo(20.9, 12.6, 20.1, 18.3, 15.6, 21.2)
        path.cubicTo(12.8, 23.1, 8.2, 23.3, 5.3, 20.8)
        path.cubicTo(2.8, 18.6, 2.4, 14.8, 2.8, 11.2)
        path.cubicTo(3.2, 7.8, 2.7, 4.2, 1.8, 1.0)
        path.closeSubpath()
        gradient = QLinearGradient(4, 2, 17, 22)
        gradient.setColorAt(0.0, QColor("#ff7a4d"))
        gradient.setColorAt(1.0, QColor("#ff4b28"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawPath(path)
        painter.setBrush(QColor(255, 179, 159, 225))
        painter.save()
        painter.translate(11.0, 12.8)
        painter.rotate(-34)
        painter.drawEllipse(QRectF(-4.5, -2.4, 9.0, 4.8))
        painter.restore()
        painter.end()


class StatusDot(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(7, 7)
        self.set_color(Palette.ink3)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(f"background: {color}; border-radius: 3px; border: none;")


class IconButton(QPushButton):
    def __init__(self, glyph: str, tooltip: str, size: int = 28, parent: QWidget | None = None):
        super().__init__(glyph, parent)
        self.setObjectName("Icon")
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setFont(icon_font(10.0))
        self.setFlat(True)
        self.setStyleSheet("text-align: center; padding: 0;")


class Divider(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Divider")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class SegmentedControl(QFrame):
    """A pill-shaped exclusive mode selector, like the Mac app's mode row."""

    changed = Signal(str)

    def __init__(self, items: list[tuple[str, str]], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Segmented")
        self._buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        for mode, label in items:
            button = QPushButton(label)
            button.setProperty("segment", True)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _checked=False, name=mode: self.changed.emit(name))
            self._group.addButton(button)
            self._buttons[mode] = button
            layout.addWidget(button)

    def set_current(self, mode: str) -> None:
        button = self._buttons.get(mode)
        if button is not None:
            button.setChecked(True)

    def current(self) -> str:
        for mode, button in self._buttons.items():
            if button.isChecked():
                return mode
        return ""

    def set_enabled_mode(self, mode: str, enabled: bool) -> None:
        button = self._buttons.get(mode)
        if button is not None:
            button.setEnabled(enabled)
