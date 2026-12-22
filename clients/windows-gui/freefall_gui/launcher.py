"""A small floating Freefall button for reopening the popover after it hides."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QPainter
from PySide6.QtWidgets import QWidget

from .winenv import hide_from_capture

_ICON_SIZE = 44


class FloatingLauncher(QWidget):
    """A draggable, always-on-top app icon; click to open Freefall.

    It is shown only while the popover is hidden, so it never covers the
    popover. Showing it does not activate it; clicking it opens the popover.
    """

    clicked = Signal()
    moved = Signal(int, int)

    def __init__(self, icon: QIcon, *, position: tuple[int, int] | None = None) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)
        self.setWindowTitle("Freefall launcher")
        self.setAccessibleName("Open Freefall")
        self.setToolTip("Open Freefall — drag to move")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(_ICON_SIZE + 12, _ICON_SIZE + 12)
        self._icon = icon
        self._press_global: QPoint | None = None
        self._press_offset: QPoint | None = None
        self._dragging = False
        self._show_position(position)

    # ------------------------------------------------------------------ geometry
    def _screen_geometry(self) -> QRect:
        screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1280, 720)
        return screen.availableGeometry()

    def _default_position(self) -> QPoint:
        area = self._screen_geometry()
        x = area.right() - self.width() - 12
        y = area.top() + (area.height() - self.height()) // 2
        return QPoint(x, y)

    def _clamped(self, point: QPoint) -> QPoint:
        area = self._screen_geometry()
        x = min(max(point.x(), area.left()), max(area.left(), area.right() - self.width() + 1))
        y = min(max(point.y(), area.top()), max(area.top(), area.bottom() - self.height() + 1))
        return QPoint(x, y)

    def _show_position(self, position: tuple[int, int] | None) -> None:
        if position is not None and position[0] >= 0 and position[1] >= 0:
            screen = QGuiApplication.screenAt(QPoint(position[0], position[1]))
            if screen is not None:
                self.move(position[0], position[1])
                self.move(self._clamped(self.pos()))
                return
        self.move(self._default_position())

    def ensure_visible(self) -> None:
        """Keep the launcher on a current display after a layout change."""
        screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            self.move(self._default_position())
        else:
            self.move(self._clamped(self.pos()))

    # ------------------------------------------------------------------- drawing
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        icon_size = QSize(_ICON_SIZE, _ICON_SIZE)
        pixmap = self._icon.pixmap(icon_size, self.devicePixelRatioF())
        target = QRect(
            (self.width() - _ICON_SIZE) // 2,
            (self.height() - _ICON_SIZE) // 2,
            _ICON_SIZE,
            _ICON_SIZE,
        )
        painter.drawPixmap(target, pixmap)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        hide_from_capture(int(self.winId()))

    # -------------------------------------------------------------------- mouse
    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._press_offset = self._press_global - self.pos()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._press_global is not None and event.buttons() & Qt.MouseButton.LeftButton:
            point = event.globalPosition().toPoint()
            if not self._dragging and (point - self._press_global).manhattanLength() >= 4:
                self._dragging = True
            if self._dragging and self._press_offset is not None:
                self.move(self._clamped(point - self._press_offset))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton and self._press_global is not None:
            dragged = self._dragging
            self._press_global = None
            self._press_offset = None
            self._dragging = False
            if dragged:
                self.moved.emit(self.x(), self.y())
            else:
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
