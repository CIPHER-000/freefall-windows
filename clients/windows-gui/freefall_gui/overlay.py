"""A tiny non-activating status pill that floats above the desktop."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .winenv import hide_from_capture


class StatusOverlay(QWidget):
    """Shows Listening / Transcribing / Working without taking focus."""

    def __init__(self) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._text = ""
        self._base_text = ""
        self._accent = QColor("#ff5a36")
        self._dots = 0
        self._timer = QTimer(self)
        self._timer.setInterval(360)
        self._timer.timeout.connect(self._tick)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self.hide()

    def show_status(self, text: str, *, accent: str = "#ff5a36", hold_ms: int = 0) -> None:
        self._base_text = text
        self._text = text
        self._dots = 0
        self._accent = QColor(accent)
        self._hide_timer.stop()
        self._timer.start()
        self._resize_for_text()
        self._move_to_cursor_screen()
        self.show()
        self.raise_()
        hide_from_capture(int(self.winId()))
        if hold_ms:
            self._hide_timer.start(hold_ms)

    def finish(self, text: str, *, success: bool = True, hold_ms: int = 2800) -> None:
        self._timer.stop()
        self._text = text
        self._accent = QColor("#22a861" if success else "#e5484d")
        self._resize_for_text()
        self._move_to_cursor_screen()
        self.show()
        self.raise_()
        hide_from_capture(int(self.winId()))
        self._hide_timer.start(hold_ms)

    def hide_status(self) -> None:
        self._timer.stop()
        self._hide_timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._dots = (self._dots + 1) % 4
        self._text = self._base_text + "." * self._dots
        self._resize_for_text()
        self.update()

    def _font(self) -> QFont:
        for family in ("Segoe UI Variable Text", "Segoe UI"):
            font = QFont(family)
            font.setPointSizeF(10.0)
            font.setWeight(QFont.Weight.DemiBold)
            if font.exactMatch() or family == "Segoe UI":
                return font
        return QFont("Segoe UI", 10)

    def _resize_for_text(self) -> None:
        font = self._font()
        width = QFontMetrics(font).horizontalAdvance(self._text)
        self.setFixedSize(max(160, width + 26 + 28 + 22), 38)

    def _move_to_cursor_screen(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = area.x() + (area.width() - self.width()) // 2
        y = area.y() + 14
        self.move(x, y)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.setBrush(QColor(24, 24, 27, 236))
        painter.drawRoundedRect(rect, 19, 19)
        # Animated dot.
        pulse = 0.55 + 0.45 * (self._dots + 1) / 4.0
        accent = QColor(self._accent)
        accent.setAlphaF(min(1.0, pulse))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(14, (self.height() - 8) // 2, 8, 8)
        # Wordmark dot.
        painter.setFont(self._font())
        painter.setPen(QColor("#ffffff"))
        painter.drawText(
            QRectF(30, 0, self.width() - 36, self.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._text,
        )
        painter.end()
