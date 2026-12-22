"""On-screen annotations and the action-following companion.

The Rust client sends `draw: {...}` events when it advertises the `draw`
capability. Each layer is click-through, never takes focus and is hidden from
screen capture, so the drawing and pointer never feed back into a screenshot.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTextDocument,
)
from PySide6.QtWidgets import QWidget

from .winenv import displays, hide_from_capture

ACCENT = "#ff5a36"
INK = "#4285ff"
DEFAULT_TTL_MS = 5000
ANSWER_TTL_MS = 15000

ALIASES = {
    "rect": "box",
    "rectangle": "box",
    "oval": "ellipse",
    "polyline": "stroke",
    "highlighter": "marker",
    "badge": "step",
    "eraser": "erase",
    "callout": "card",
    "text": "label",
}

_ID_RE = re.compile(r"^@([A-Za-z0-9_-]{1,24})$")
_ELEMENT_RE = re.compile(r"^#(\d+)$")


def _color(value: Any, default: str = ACCENT) -> QColor:
    color = QColor(str(value or default))
    return color if color.isValid() else QColor(default)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass
class Token:
    text: str
    quoted: bool


def tokenize(text: str) -> list[Token]:
    """Whitespace tokens with double-quoted strings and backslash escapes."""
    tokens: list[Token] = []
    i = 0
    n = len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        if text[i] == '"':
            i += 1
            chars: list[str] = []
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    chars.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
                    i += 2
                    continue
                if ch == '"':
                    i += 1
                    break
                chars.append(ch)
                i += 1
            tokens.append(Token("".join(chars), True))
        else:
            start = i
            while i < n and not text[i].isspace():
                i += 1
            tokens.append(Token(text[start:i], False))
    return tokens


@dataclass
class DrawCommand:
    shape: str
    numbers: list[float] = field(default_factory=list)
    element: int | None = None
    text: str = ""
    ident: str | None = None
    color: str | None = None
    keep: bool = False
    width: float | None = None
    straight: bool = False


def parse_draw_line(line: str) -> DrawCommand | None:
    tokens = tokenize(line.strip())
    if not tokens:
        return None
    shape = tokens[0].text.lower()
    shape = ALIASES.get(shape, shape)
    cmd = DrawCommand(shape=shape)
    positional: list[str] = []
    quoted: list[str] = []
    for tok in tokens[1:]:
        if tok.quoted:
            quoted.append(tok.text)
            continue
        s = tok.text
        if (m := _ID_RE.match(s)) is not None:
            cmd.ident = m.group(1)
        elif s == "keep":
            cmd.keep = True
        elif s.startswith("color="):
            cmd.color = s[6:]
        elif s.startswith("width="):
            cmd.width = _number(s[6:], 0.0) or None
        elif s == "straight":
            cmd.straight = True
        elif s.startswith("speed="):
            pass
        elif (m := _ELEMENT_RE.match(s)) is not None:
            cmd.element = int(m.group(1))
        else:
            positional.append(s)
    cmd.text = " ".join(quoted)
    try:
        cmd.numbers = [float(v) for v in positional if v.strip()]
    except ValueError:
        return None
    if shape == "step" and cmd.numbers and cmd.element is None:
        if len(cmd.numbers) != 3:
            return None
    if shape == "erase":
        return cmd if cmd.ident else None
    if shape == "clear":
        return cmd
    if shape in {"answer"}:
        return cmd
    if shape in {"box", "highlight", "ellipse"}:
        return cmd if (cmd.element is not None or len(cmd.numbers) == 4) else None
    if shape == "circle":
        return cmd if (cmd.element is not None or len(cmd.numbers) == 3) else None
    if shape == "arrow":
        return cmd if (cmd.element is not None or len(cmd.numbers) == 4) else None
    if shape == "line":
        return cmd if len(cmd.numbers) == 4 else None
    if shape == "stroke":
        return cmd if len(cmd.numbers) >= 4 and len(cmd.numbers) % 2 == 0 else None
    if shape == "pen":
        return cmd if len(cmd.numbers) >= 4 and len(cmd.numbers) % 2 == 0 else None
    if shape == "marker":
        return cmd if len(cmd.numbers) >= 4 and len(cmd.numbers) % 2 == 0 else None
    if shape == "step":
        return cmd if (cmd.element is not None and cmd.numbers) or len(cmd.numbers) == 3 else None
    if shape in {"label", "point"}:
        return cmd if (cmd.element is not None or len(cmd.numbers) == 2) else None
    if shape == "card":
        return cmd if (cmd.element is not None or len(cmd.numbers) == 2) else None
    return None


@dataclass
class Drawn:
    screen: str
    shape: str
    geom: dict[str, Any]
    text: str = ""
    color: str = ACCENT
    width: float = 4.0
    ident: str | None = None
    created: float = 0.0
    expires: float | None = None
    marker: bool = False
    straight: bool = False
    element_rect: tuple[float, float, float, float] | None = None


@dataclass
class Pointer:
    screen: str
    start: tuple[float, float]
    target: tuple[float, float]
    started: float
    expires: float | None
    label: str = ""


class DrawLayer(QWidget):
    """One click-through, capture-excluded window covering a monitor."""

    def __init__(self, owner: "DrawingOverlay", screen: Any) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)
        self.owner = owner
        self.qt_screen = screen
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowTitle("Freefall annotations")
        if hasattr(self, "setScreen"):
            try:
                self.setScreen(screen)
            except Exception:
                pass
        self._captured = False
        self.hide()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._captured:
            self._captured = True
            hide_from_capture(int(self.winId()))

    def paintEvent(self, event) -> None:  # noqa: N802
        self.owner.paint_layer(self)
        super().paintEvent(event)


class DrawingOverlay:
    """Parses client events and paints arrows, callouts and the companion."""

    def __init__(self) -> None:
        self.items: list[Drawn] = []
        self.pointer: Pointer | None = None
        self._layers: dict[str, DrawLayer] = {}
        self._slots: dict[int, tuple[Any, Any]] = {}
        self._timer = QTimer()
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._last_pointer_at: tuple[str, tuple[float, float]] | None = None
        self.ready = True

    # ----------------------------------------------------------------- screens
    @staticmethod
    def _qt_screens() -> list[Any]:
        try:
            return list(QGuiApplication.screens())
        except Exception:
            return []

    def _sync_screens(self) -> None:
        screens = self._qt_screens()
        by_name = {screen.name().casefold(): screen for screen in screens}
        slots: dict[int, tuple[Any, Any]] = {}
        for row in displays():
            screen = by_name.get(str(row.get("device") or "").casefold())
            if screen is None:
                continue
            slots[int(row["id"])] = (row, screen)
            name = screen.name()
            layer = self._layers.get(name)
            if layer is None:
                layer = DrawLayer(self, screen)
                self._layers[name] = layer
            try:
                layer.setGeometry(screen.geometry())
            except Exception:
                pass
        if not slots:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                slots[1] = (
                    {
                        "id": 1,
                        "left": 0,
                        "top": 0,
                        "right": int(screen.geometry().width() * screen.devicePixelRatio()),
                        "bottom": int(screen.geometry().height() * screen.devicePixelRatio()),
                        "width": int(screen.geometry().width() * screen.devicePixelRatio()),
                        "height": int(screen.geometry().height() * screen.devicePixelRatio()),
                        "device": screen.name(),
                    },
                    screen,
                )
                if screen.name() not in self._layers:
                    self._layers[screen.name()] = DrawLayer(self, screen)
        self._slots = slots

    def _slot(self, event: dict) -> tuple[int, Any, Any] | None:
        self._sync_screens()
        if not self._slots:
            return None
        display = int(event.get("display") or 0)
        if display in self._slots:
            row, screen = self._slots[display]
            return display, row, screen
        mapping = event.get("mapping") or {}
        region = mapping.get("region") or [0, 0, 0, 0]
        cx = _number(region[0]) + _number(region[2]) / 2.0
        cy = _number(region[1]) + _number(region[3]) / 2.0
        for ident, (row, screen) in self._slots.items():
            if row["left"] <= cx < row["right"] and row["top"] <= cy < row["bottom"]:
                return ident, row, screen
        ident, (row, screen) = next(iter(self._slots.items()))
        return ident, row, screen

    @staticmethod
    def _mapping(event: dict) -> tuple[list[float], list[float]] | None:
        mapping = event.get("mapping") or {}
        region = mapping.get("region")
        frame = mapping.get("frame")
        if not (isinstance(region, list) and len(region) == 4 and isinstance(frame, list) and len(frame) == 2):
            return None
        if frame[0] <= 0 or frame[1] <= 0:
            return None
        return region, frame

    @staticmethod
    def _element(event: dict, number: int) -> dict | None:
        for row in event.get("elements") or []:
            if isinstance(row, dict) and int(row.get("n") or 0) == number:
                return row
        return None

    # ------------------------------------------------------------------ events
    def handle_event(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        kind = event.get("kind")
        if kind == "pointer":
            self._handle_pointer(event)
        elif kind == "ink":
            self._handle_ink(event)
        elif kind == "line":
            self._handle_line(event)

    def _handle_pointer(self, event: dict) -> None:
        point = event.get("point")
        if not (isinstance(point, list) and len(point) == 2):
            return
        slot = self._slot(event)
        if slot is None:
            return
        _ident, row, screen = slot
        target = (float(point[0]), float(point[1]))
        now = time.monotonic()
        current = self._pointer_position(now)
        start = current[1] if current is not None else target
        label = str(event.get("label") or "")
        self.pointer = Pointer(
            screen=screen.name(),
            start=start,
            target=target,
            started=now,
            expires=now + 1.8,
            label=label,
        )
        self._last_pointer_at = (screen.name(), target)
        self._ensure_running()

    def _handle_ink(self, event: dict) -> None:
        shape = str(event.get("shape") or "").lower()
        if shape == "clear":
            self.clear()
            return
        params = event.get("params") or {}
        mapping = self._mapping(event)
        slot = self._slot(event)
        if slot is None or mapping is None:
            return
        _ident, _row, screen = slot
        region, frame = mapping
        sx = float(region[2]) / float(frame[0])
        sy = float(region[3]) / float(frame[1])
        ox, oy = float(region[0]), float(region[1])

        def px(value: Any) -> float:
            return ox + _number(value) * sx

        def py(value: Any) -> float:
            return oy + _number(value) * sy

        color = str(event.get("color") or INK)
        ttl = event.get("ttl_ms")
        expires = time.monotonic() + (float(ttl) / 1000.0 if ttl else DEFAULT_TTL_MS / 1000.0)
        if shape == "rect":
            self._add(
                Drawn(
                    screen=screen.name(),
                    shape="highlight",
                    geom={"x": px(params.get("x")), "y": py(params.get("y")), "w": _number(params.get("w")) * sx, "h": _number(params.get("h")) * sy},
                    color=color,
                    expires=expires,
                )
            )
        elif shape == "circle":
            self._add(
                Drawn(
                    screen=screen.name(),
                    shape="circle",
                    geom={"cx": px(params.get("x")), "cy": py(params.get("y")), "r": _number(params.get("r")) * (sx + sy) / 2.0},
                    color=color,
                    expires=expires,
                )
            )
        elif shape == "arrow":
            self._add(
                Drawn(
                    screen=screen.name(),
                    shape="arrow",
                    geom={
                        "x1": px(params.get("x1")),
                        "y1": py(params.get("y1")),
                        "x2": px(params.get("x2")),
                        "y2": py(params.get("y2")),
                    },
                    color=color,
                    expires=expires,
                )
            )
        elif shape == "line":
            self._add(
                Drawn(
                    screen=screen.name(),
                    shape="line",
                    geom={
                        "x1": px(params.get("x1")),
                        "y1": py(params.get("y1")),
                        "x2": px(params.get("x2")),
                        "y2": py(params.get("y2")),
                    },
                    color=color,
                    expires=expires,
                )
            )
        elif shape == "text":
            self._add(
                Drawn(
                    screen=screen.name(),
                    shape="label",
                    geom={"x": px(params.get("x")), "y": py(params.get("y"))},
                    text=str(params.get("text") or params.get("label") or ""),
                    color=color,
                    expires=expires,
                )
            )

    def _handle_line(self, event: dict) -> None:
        command = parse_draw_line(str(event.get("line") or ""))
        if command is None:
            return
        if command.shape == "clear":
            self.clear()
            return
        if command.shape == "erase":
            self.items = [item for item in self.items if item.ident != command.ident]
            self._ensure_running()
            return
        mapping = self._mapping(event)
        slot = self._slot(event)
        if slot is None:
            return
        _ident, _row, screen = slot
        now = time.monotonic()
        if command.shape == "answer":
            self._handle_answer(event, command, screen.name(), now)
            return
        if mapping is None:
            return
        region, frame = mapping
        sx = float(region[2]) / float(frame[0])
        sy = float(region[3]) / float(frame[1])
        ox, oy = float(region[0]), float(region[1])

        def fx(value: float) -> float:
            return ox + value * sx

        def fy(value: float) -> float:
            return oy + value * sy

        element_rect: tuple[float, float, float, float] | None = None
        element = None
        if command.element is not None:
            element = self._element(event, command.element)
            if element is None:
                return
            element_rect = (
                fx(_number(element.get("x"))),
                fy(_number(element.get("y"))),
                _number(element.get("w")) * sx,
                _number(element.get("h")) * sy,
            )
        color = command.color or ACCENT
        width = command.width or 4.0
        expires = None if command.keep else now + DEFAULT_TTL_MS / 1000.0
        spec_kwargs = dict(
            screen=screen.name(),
            text=command.text,
            color=color,
            width=width,
            ident=command.ident,
            created=now,
            expires=expires,
            marker=command.shape == "marker",
            straight=command.straight,
            element_rect=element_rect,
        )
        shape = command.shape
        nums = command.numbers

        if shape == "point":
            if element_rect is not None:
                target = (element_rect[0] + element_rect[2] / 2.0, element_rect[1] + element_rect[3] / 2.0)
            else:
                target = (fx(nums[0]), fy(nums[1]))
            self._set_guide_pointer(screen.name(), target, command.text, expires)
            return

        if element_rect is not None:
            ex, ey, ew, eh = element_rect
            if shape in {"box", "highlight"}:
                self._add(Drawn(shape="highlight" if shape == "highlight" else "box", geom={"x": ex, "y": ey, "w": ew, "h": eh}, **spec_kwargs))
            elif shape == "circle":
                self._add(Drawn(shape="circle", geom={"cx": ex + ew / 2, "cy": ey + eh / 2, "r": max(ew, eh) * 0.65}, **spec_kwargs))
            elif shape == "ellipse":
                self._add(Drawn(shape="ellipse", geom={"x": ex, "y": ey, "w": ew, "h": eh}, **spec_kwargs))
            elif shape == "arrow":
                row = self._row(screen)
                start, target = self._arrow_to_element((ex, ey, ew, eh), row)
                self._add(Drawn(shape="arrow", geom={"x1": start[0], "y1": start[1], "x2": target[0], "y2": target[1]}, **spec_kwargs))
                self._set_guide_pointer(screen.name(), target, "", expires)
            elif shape == "step":
                k = int(nums[0]) if nums else 1
                self._add(Drawn(shape="step", geom={"k": k, "x": ex, "y": ey + eh / 2}, **spec_kwargs))
            elif shape == "label":
                self._add(Drawn(shape="label", geom={"x": ex + ew / 2, "y": ey + eh / 2}, **spec_kwargs))
            elif shape == "card":
                self._add(Drawn(shape="card", geom={"x": ex + ew / 2, "y": ey + eh / 2}, **spec_kwargs))
            elif shape == "answer":
                self._handle_answer(event, command, screen.name(), now)
            return

        if shape in {"box", "highlight"}:
            self._add(Drawn(shape=shape, geom={"x": fx(nums[0]), "y": fy(nums[1]), "w": nums[2] * sx, "h": nums[3] * sy}, **spec_kwargs))
        elif shape == "circle":
            self._add(Drawn(shape="circle", geom={"cx": fx(nums[0]), "cy": fy(nums[1]), "r": nums[2] * (sx + sy) / 2.0}, **spec_kwargs))
        elif shape == "ellipse":
            self._add(Drawn(shape="ellipse", geom={"x": fx(nums[0]), "y": fy(nums[1]), "w": nums[2] * sx, "h": nums[3] * sy}, **spec_kwargs))
        elif shape in {"arrow", "line"}:
            self._add(Drawn(shape=shape, geom={"x1": fx(nums[0]), "y1": fy(nums[1]), "x2": fx(nums[2]), "y2": fy(nums[3])}, **spec_kwargs))
            if shape == "arrow":
                self._set_guide_pointer(screen.name(), (fx(nums[2]), fy(nums[3])), "", expires)
        elif shape in {"stroke", "pen", "marker"}:
            if shape == "pen" or shape == "marker":
                x, y = fx(nums[0]), fy(nums[1])
                points = [(x, y)]
                for i in range(2, len(nums), 2):
                    x += nums[i] * sx
                    y += nums[i + 1] * sy
                    points.append((x, y))
            else:
                points = [(fx(nums[i]), fy(nums[i + 1])) for i in range(0, len(nums), 2)]
            self._add(Drawn(shape="stroke", geom={"points": points}, **spec_kwargs))
        elif shape == "step":
            k = int(nums[0])
            self._add(Drawn(shape="step", geom={"k": k, "x": fx(nums[1]), "y": fy(nums[2])}, **spec_kwargs))
        elif shape == "label":
            self._add(Drawn(shape="label", geom={"x": fx(nums[0]), "y": fy(nums[1])}, **spec_kwargs))
        elif shape == "card":
            self._add(Drawn(shape="card", geom={"x": fx(nums[0]), "y": fy(nums[1])}, **spec_kwargs))
        elif shape == "answer":
            self._handle_answer(event, command, screen.name(), now)

    def _handle_answer(self, event: dict, command: DrawCommand, screen: str, now: float) -> None:
        mapping = self._mapping(event)
        element_rect = None
        if command.element is not None and mapping is not None:
            element = self._element(event, command.element)
            if element is not None:
                region, frame = mapping
                sx = float(region[2]) / float(frame[0])
                sy = float(region[3]) / float(frame[1])
                element_rect = (
                    float(region[0]) + _number(element.get("x")) * sx,
                    float(region[1]) + _number(element.get("y")) * sy,
                    _number(element.get("w")) * sx,
                    _number(element.get("h")) * sy,
                )
        expires = None if command.keep else now + ANSWER_TTL_MS / 1000.0
        self._add(
            Drawn(
                screen=screen,
                shape="answer",
                geom={},
                text=command.text,
                color=command.color or ACCENT,
                width=command.width or 4.0,
                ident=command.ident,
                created=now,
                expires=expires,
                element_rect=element_rect,
            )
        )

    def _row(self, screen: Any) -> dict | None:
        name = screen.name() if hasattr(screen, "name") else str(screen)
        for row, slot_screen in self._slots.values():
            if slot_screen.name() == name:
                return row
        return None

    @staticmethod
    def _arrow_to_element(rect: tuple[float, float, float, float], row: dict | None) -> tuple[tuple[float, float], tuple[float, float]]:
        x, y, w, h = rect
        target = (x + w / 2.0, y + h / 2.0)
        start = (x - 90.0, y - 90.0)
        if row is not None:
            start = (
                max(float(row["left"]) + 12.0, start[0]),
                max(float(row["top"]) + 12.0, start[1]),
            )
        return start, target

    def _add(self, item: Drawn) -> None:
        if item.ident:
            self.items = [existing for existing in self.items if existing.ident != item.ident]
        self.items.append(item)
        self._ensure_running()

    def _set_guide_pointer(self, screen: str, target: tuple[float, float], label: str, expires: float | None) -> None:
        now = time.monotonic()
        current = self._pointer_position(now)
        start = current[1] if current is not None else target
        self.pointer = Pointer(screen=screen, start=start, target=target, started=now, expires=expires, label=label)
        self._last_pointer_at = (screen, target)
        self._ensure_running()

    def clear(self) -> None:
        self.items.clear()
        self.pointer = None
        self._last_pointer_at = None
        self._tick()

    def close(self) -> None:
        self._timer.stop()
        for layer in self._layers.values():
            layer.hide()
            layer.deleteLater()
        self._layers.clear()
        self.items.clear()
        self.pointer = None

    # ---------------------------------------------------------------- painting
    def _ensure_running(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self._sync_visibility()

    def _tick(self) -> None:
        now = time.monotonic()
        self.items = [item for item in self.items if item.expires is None or item.expires > now]
        if self.pointer is not None and self.pointer.expires is not None and self.pointer.expires <= now:
            self.pointer = None
        self._sync_visibility()
        for layer in self._layers.values():
            if layer.isVisible():
                layer.update()
        if self.pointer is None and not any(item.expires is not None for item in self.items):
            self._timer.stop()

    def _sync_visibility(self) -> None:
        if not self._slots:
            self._sync_screens()
        active: set[str] = {item.screen for item in self.items}
        if self.pointer is not None:
            active.add(self.pointer.screen)
        for name, layer in self._layers.items():
            if name in active:
                if not layer.isVisible():
                    layer.show()
            elif layer.isVisible():
                layer.hide()

    def _local(self, screen_name: str, x: float, y: float) -> QPointF | None:
        for row, screen in self._slots.values():
            if screen.name() != screen_name:
                continue
            dpr = max(0.5, float(screen.devicePixelRatio()))
            return QPointF((x - float(row["left"])) / dpr, (y - float(row["top"])) / dpr)
        return None

    def paint_layer(self, layer: DrawLayer) -> None:
        painter = QPainter(layer)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        name = layer.qt_screen.name()
        now = time.monotonic()
        for item in self.items:
            if item.screen != name:
                continue
            opacity = 1.0
            if item.expires is not None:
                remaining = item.expires - now
                opacity = max(0.0, min(1.0, remaining / 0.45))
            painter.setOpacity(opacity)
            self._paint_item(painter, item, layer)
        painter.setOpacity(1.0)
        if self.pointer is not None and self.pointer.screen == name:
            self._paint_pointer(painter, layer)
        painter.end()

    def _paint_item(self, painter: QPainter, item: Drawn, layer: DrawLayer) -> None:
        local = lambda x, y: self._local(item.screen, x, y)  # noqa: E731
        color = _color(item.color)
        pen_width = max(1.5, item.width / max(0.5, float(layer.qt_screen.devicePixelRatio())))
        geom = item.geom
        shape = item.shape
        if shape in {"box", "highlight", "ellipse"}:
            p = local(geom["x"], geom["y"])
            if p is None:
                return
            dpr = max(0.5, float(layer.qt_screen.devicePixelRatio()))
            rect = QRectF(p.x(), p.y(), geom["w"] / dpr, geom["h"] / dpr)
            fill = QColor(color)
            fill.setAlpha(42 if shape != "highlight" else 95)
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 210), pen_width))
            if shape == "ellipse":
                painter.drawEllipse(rect)
            else:
                painter.drawRoundedRect(rect, 8, 8)
            if item.text:
                self._label(painter, QPointF(rect.left(), rect.top() - 6), item.text, color, layer)
        elif shape == "circle":
            p = local(geom["cx"], geom["cy"])
            if p is None:
                return
            dpr = max(0.5, float(layer.qt_screen.devicePixelRatio()))
            r = geom["r"] / dpr
            fill = QColor(color)
            fill.setAlpha(30)
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 220), pen_width))
            painter.drawEllipse(p, r, r)
            if item.text:
                self._label(painter, QPointF(p.x(), p.y() - r - 6), item.text, color, layer)
        elif shape in {"arrow", "line"}:
            a = local(geom["x1"], geom["y1"])
            b = local(geom["x2"], geom["y2"])
            if a is None or b is None:
                return
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if shape == "arrow" and not item.straight:
                mid = QPointF((a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0)
                dx, dy = b.x() - a.x(), b.y() - a.y()
                ctrl = QPointF(mid.x() - dy * 0.18, mid.y() + dx * 0.18)
                path = QPainterPath(a)
                path.quadTo(ctrl, b)
                painter.drawPath(path)
                self._arrow_head(painter, b, QPointF(b.x() - ctrl.x(), b.y() - ctrl.y()), color)
            else:
                painter.drawLine(a, b)
                if shape == "arrow":
                    self._arrow_head(painter, b, QPointF(b.x() - a.x(), b.y() - a.y()), color)
            if item.text:
                self._label(painter, a, item.text, color, layer)
        elif shape == "stroke":
            points = [local(x, y) for x, y in geom.get("points", [])]
            points = [p for p in points if p is not None]
            if len(points) < 2:
                return
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if item.marker:
                wide = QColor(color)
                wide.setAlpha(110)
                painter.setPen(QPen(wide, max(8.0, pen_width * 3.2), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            else:
                painter.setPen(QPen(color, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            path = QPainterPath(points[0])
            for point in points[1:]:
                path.lineTo(point)
            painter.drawPath(path)
        elif shape == "step":
            p = local(geom["x"], geom["y"])
            if p is None:
                return
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(p, 13, 13)
            painter.setFont(self._font(11, True))
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(p.x() - 13, p.y() - 13, 26, 26), Qt.AlignmentFlag.AlignCenter, str(geom.get("k", 1)))
            if item.text:
                self._label(painter, QPointF(p.x() + 17, p.y() - 22), item.text, color, layer)
        elif shape == "label":
            p = local(geom["x"], geom["y"])
            if p is not None:
                self._label(painter, p, item.text, color, layer)
        elif shape == "card":
            p = local(geom["x"], geom["y"])
            if p is not None:
                self._text_card(painter, p, item.text, color, layer, 280.0, 0.0)
        elif shape == "answer":
            self._answer_card(painter, item, layer)

    def _paint_pointer(self, painter: QPainter, layer: DrawLayer) -> None:
        pointer = self.pointer
        if pointer is None:
            return
        now = time.monotonic()
        t = min(1.0, max(0.0, (now - pointer.started) / 0.28))
        x = pointer.start[0] + (pointer.target[0] - pointer.start[0]) * t
        y = pointer.start[1] + (pointer.target[1] - pointer.start[1]) * t
        p = self._local(pointer.screen, x, y)
        if p is None:
            return
        if pointer.expires is not None:
            remaining = pointer.expires - now
            painter.setOpacity(max(0.0, min(1.0, remaining / 0.35)))
        glow = QColor(ACCENT)
        glow.setAlpha(60)
        painter.setPen(QPen(glow, 10))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(p, 13, 13)
        painter.setPen(QPen(QColor("#ffffff"), 2.5))
        painter.setBrush(QColor(ACCENT))
        painter.drawEllipse(p, 6.5, 6.5)
        if pointer.label:
            self._label(painter, QPointF(p.x() + 16, p.y() + 14), pointer.label, QColor(ACCENT), layer)
        painter.setOpacity(1.0)

    @staticmethod
    def _font(size: float, bold: bool = False) -> QFont:
        for family in ("Segoe UI Variable Text", "Segoe UI"):
            font = QFont(family)
            font.setPointSizeF(size)
            font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
            if font.exactMatch() or family == "Segoe UI":
                return font
        font = QFont("Segoe UI")
        font.setPointSizeF(size)
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        return font

    def _label(self, painter: QPainter, anchor: QPointF, text: str, color: QColor, layer: DrawLayer) -> None:
        text = " ".join((text or "").split())
        if not text:
            return
        text = text[:140]
        font = self._font(9.5, True)
        metrics = QFontMetrics(font)
        width = min(360.0, metrics.horizontalAdvance(text) + 27.0)
        height = 26.0
        x = anchor.x()
        y = anchor.y() - height - 6.0
        screen_w = layer.width()
        screen_h = layer.height()
        x = max(6.0, min(screen_w - width - 6.0, x))
        y = max(6.0, min(screen_h - height - 6.0, y))
        rect = QRectF(x, y, width, height)
        painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
        painter.setBrush(QColor(24, 24, 27, 235))
        painter.drawRoundedRect(rect, 13, 13)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(rect.adjusted(9, 0, -9, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(width - 18)))

    def _text_card(self, painter: QPainter, anchor: QPointF, text: str, color: QColor, layer: DrawLayer, width: float, offset_y: float) -> None:
        text = (text or "").strip()
        if not text:
            return
        font = self._font(10.0)
        metrics = QFontMetrics(font)
        rect_width = min(width, max(150.0, layer.width() - 24.0))
        bound = metrics.boundingRect(QRectF(0, 0, rect_width - 24, 4000), Qt.TextFlag.TextWordWrap, text)
        height = min(260.0, bound.height() + 22)
        x = max(10.0, min(layer.width() - rect_width - 10.0, anchor.x() - rect_width / 2.0))
        y = max(10.0, min(layer.height() - height - 10.0, anchor.y() + 18.0 + offset_y))
        rect = QRectF(x, y, rect_width, height)
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.setBrush(QColor(24, 24, 27, 238))
        painter.drawRoundedRect(rect, 14, 14)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(rect.adjusted(12, 10, -12, -10), Qt.TextFlag.TextWordWrap, text)

    def _answer_card(self, painter: QPainter, item: Drawn, layer: DrawLayer) -> None:
        text = (item.text or "").strip()
        if not text:
            return
        width = min(600.0, max(240.0, layer.width() - 80.0))
        doc = QTextDocument()
        doc.setDefaultFont(self._font(10.5))
        doc.setDefaultStyleSheet(
            "body { color: #ffffff; } code { color: #ffd7a8; } h2, h3 { color: #ffffff; }"
        )
        doc.setHtml(self._html(text))
        doc.setTextWidth(width - 36.0)
        height = min(600.0, max(80.0, doc.size().height() + 36.0))
        margin, top_inset = 16.0, 40.0
        area_x = margin
        area_y = top_inset
        area_w = max(120.0, layer.width() - 2 * margin)
        area_h = max(120.0, layer.height() - top_inset - margin)
        if item.element_rect is not None:
            p = self._local(item.screen, item.element_rect[0], item.element_rect[1])
            if p is not None:
                dpr = max(0.5, float(layer.qt_screen.devicePixelRatio()))
                ew, eh = item.element_rect[2] / dpr, item.element_rect[3] / dpr
                candidates = [
                    (p.x() + ew + 14.0, p.y()),
                    (p.x() - 14.0 - width, p.y()),
                    (p.x(), p.y() + eh + 14.0),
                ]
                x, y = candidates[0]
                for cx, cy in candidates:
                    if area_x <= cx <= area_x + area_w - width and area_y <= cy <= area_y + area_h - height:
                        x, y = cx, cy
                        break
            else:
                x, y = area_x + area_w - width, area_y
        else:
            x, y = area_x + area_w - width, area_y
        x = min(max(x, area_x), area_x + area_w - width)
        y = min(max(y, area_y), area_y + area_h - height)
        rect = QRectF(x, y, width, height)
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1))
        painter.setBrush(QColor(20, 20, 23, 246))
        painter.drawRoundedRect(rect, 18, 18)
        painter.setPen(QPen(QColor(item.color), 3))
        painter.drawLine(QPointF(rect.left() + 18, rect.top()), QPointF(rect.left() + 78, rect.top()))
        painter.save()
        painter.translate(rect.left() + 18, rect.top() + 16)
        painter.setClipRect(QRectF(0, 0, rect.width() - 36, rect.height() - 32))
        doc.drawContents(painter)
        painter.restore()

    @staticmethod
    def _html(text: str) -> str:
        lines = []
        in_list = False
        list_kind = "ul"
        for raw in text.replace("\r\n", "\n").split("\n"):
            line = raw.rstrip()
            if line.startswith("## "):
                if in_list:
                    lines.append(f"</{list_kind}>")
                    in_list = False
                lines.append(f"<h3>{_escape(line[3:])}</h3>")
            elif line.startswith("# "):
                if in_list:
                    lines.append(f"</{list_kind}>")
                    in_list = False
                lines.append(f"<h2>{_escape(line[2:])}</h2>")
            elif line.startswith("- ") or line.startswith("* "):
                if not in_list or list_kind != "ul":
                    if in_list:
                        lines.append(f"</{list_kind}>")
                    lines.append("<ul>")
                    in_list = True
                    list_kind = "ul"
                lines.append(f"<li>{_inline(line[2:])}</li>")
            elif re.match(r"^\d+[.)]\s+", line):
                match = re.match(r"^\d+[.)]\s+(.*)$", line)
                if match:
                    if not in_list or list_kind != "ol":
                        if in_list:
                            lines.append(f"</{list_kind}>")
                        lines.append("<ol>")
                        in_list = True
                        list_kind = "ol"
                    lines.append(f"<li>{_inline(match.group(1))}</li>")
            else:
                if in_list:
                    lines.append(f"</{list_kind}>")
                    in_list = False
                lines.append(f"<p>{_inline(line)}</p>")
        if in_list:
            lines.append(f"</{list_kind}>")
        return f"<html><body>{''.join(lines)}</body></html>"

    @staticmethod
    def _arrow_head(painter: QPainter, tip: QPointF, direction: QPointF, color: QColor) -> None:
        length = math.hypot(direction.x(), direction.y())
        if length < 0.1:
            return
        ux, uy = direction.x() / length, direction.y() / length
        size = 14.0
        left = QPointF(tip.x() - ux * size - uy * size * 0.55, tip.y() - uy * size + ux * size * 0.55)
        right = QPointF(tip.x() - ux * size + uy * size * 0.55, tip.y() - uy * size - ux * size * 0.55)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([tip, left, right]))

    def _pointer_position(self, now: float) -> tuple[str, tuple[float, float]] | None:
        if self._last_pointer_at is not None:
            return self._last_pointer_at
        if self.pointer is not None:
            return self.pointer.screen, self.pointer.target
        return None


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _inline(text: str) -> str:
    escaped = _escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
    return escaped
