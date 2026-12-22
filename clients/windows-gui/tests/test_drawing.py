from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from freefall_gui import winenv  # noqa: E402
from freefall_gui.drawing import parse_draw_line  # noqa: E402


def test_draw_lines_parse_and_keep_their_options() -> None:
    arrow = parse_draw_line('arrow 633 453 445 378 "Press me button" @a1 color=blue')
    assert arrow is not None
    assert arrow.shape == "arrow"
    assert arrow.numbers == [633.0, 453.0, 445.0, 378.0]
    assert arrow.text == "Press me button"
    assert arrow.ident == "a1"
    assert arrow.color == "blue"

    box = parse_draw_line('box #3 "Name field" width=6 keep')
    assert box is not None
    assert box.shape == "box"
    assert box.element == 3
    assert box.text == "Name field"
    assert box.width == 6
    assert box.keep

    step = parse_draw_line('step 2 #9 "next"')
    assert step is not None
    assert step.shape == "step"
    assert step.numbers == [2.0]
    assert step.element == 9

    point = parse_draw_line('point 10 20 "look here"')
    assert point is not None
    assert point.shape == "point"
    assert point.numbers == [10.0, 20.0]
    assert point.text == "look here"

    answer = parse_draw_line('answer "## Steps\\n1. **Click** again"')
    assert answer is not None
    assert answer.shape == "answer"
    assert "## Steps" in answer.text

    assert parse_draw_line('point "Click the Apply button"') is None


def test_display_for_point_picks_the_containing_monitor(monkeypatch) -> None:
    rows = [
        {"id": 1, "left": 0, "top": 0, "right": 1920, "bottom": 1080},
        {"id": 2, "left": -1280, "top": 0, "right": -1, "bottom": 1024},
    ]
    monkeypatch.setattr(winenv, "displays", lambda: rows)
    assert winenv.display_for_point(100, 100) == 1
    assert winenv.display_for_point(-400, 100) == 2
    assert winenv.display_for_point(5000, 5000) == 1
