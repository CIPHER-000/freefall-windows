"""Manual real-desktop test: Drive mode against Freefall's fixture app.

Run the fixture first (freefall-fixture.exe), bring it to the foreground, then
run this script with pythonw. The fixture prints "pressed name=..." when the
model presses its button. Nothing in this test writes to a user document.
"""

from __future__ import annotations

import json
import os
import sys
import ctypes
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from freefall_gui.app import FreefallController
from freefall_gui.backend import Install
from freefall_gui.theme import apply_theme
from freefall_gui.winenv import foreground_window, visible_windows


PROMPT = os.environ.get(
    "FREEFALL_TEST_PROMPT",
    "Type the name Alice into the Name field of this window, then press the Press me button. "
    "Do not touch the Password field.",
)
CONFIRM_ANSWER = os.environ.get("FREEFALL_TEST_CONFIRM", "").strip().lower()
MODE = os.environ.get("FREEFALL_TEST_MODE", "drive").strip().lower() or "drive"
LIVE = os.environ.get("FREEFALL_TEST_LIVE", "").strip().lower() in {"1", "true", "yes"}
LIVE_WAV = os.environ.get("FREEFALL_TEST_LIVE_WAV") or str(Path(__file__).with_name("live-drive.wav"))


def focus_fixture() -> bool:
    """Bring the fixture to the foreground (our test harness can steal focus)."""
    rows = [row for row in visible_windows() if row.get("name", "").lower() == "freefall-fixture"]
    if not rows:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user32.AttachThreadInput.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool]
    hwnd = ctypes.c_void_p(rows[0]["hwnd"])
    foreground = ctypes.c_void_p(user32.GetForegroundWindow())
    foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
    current = kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(current, foreground_thread, True)
    user32.ShowWindow(hwnd, 9)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.AttachThreadInput(current, foreground_thread, False)
    return True


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    controller = FreefallController(app, Install.discover(), show_on_launch=False)
    controller.settings.mode = MODE
    controller.settings.drive_allowed = True
    controller.settings.accept_consent(voice=controller.settings.asr_key_present())
    state = {"started": False, "finished": False, "draws": []}

    def answer_confirmation() -> None:
        if CONFIRM_ANSWER not in {"allow", "deny"}:
            return
        popover = controller.popover
        if not popover.confirmation_open or not popover.confirm_card.isVisible():
            return
        label = "Allow" if CONFIRM_ANSWER == "allow" else "Deny"
        print(f"auto-answering inline confirmation: {label} ({popover.confirm_summary.text()})", flush=True)
        button = popover.confirm_allow if CONFIRM_ANSWER == "allow" else popover.confirm_deny
        button.click()

    confirm_timer = QTimer()
    confirm_timer.setInterval(150)
    confirm_timer.timeout.connect(answer_confirmation)
    confirm_timer.start()

    def print_line(line: str) -> None:
        print(f"CLIENT {line}", flush=True)

    def done(_task=None) -> None:
        if state["finished"]:
            return
        state["finished"] = True
        task = controller.tasks.task if controller.tasks else None
        if task is not None:
            print(
                json.dumps(
                    {
                        "TESTS": "drive_live",
                        "ok": task.success,
                        "stopped": task.stopped,
                        "error": task.error,
                        "results": task.results,
                        "steps": task.steps,
                        "said": task.said,
                        "progress": task.ok_count,
                        "mode": MODE,
                        "live": LIVE,
                        "draws": state["draws"],
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        print("TEST_DONE", flush=True)
        controller.quit()

    def start() -> None:
        if not controller.brain_ready:
            QTimer.singleShot(400, start)
            return
        if state["started"]:
            return
        state["started"] = True
        focused = focus_fixture()
        print(f"fixture focused: {focused}", flush=True)
        QTimer.singleShot(350, begin_task)

    def begin_task() -> None:
        fg = foreground_window()
        print(
            "foreground before task: "
            + json.dumps({k: fg.get(k) for k in ("name", "title")} if fg else None),
            flush=True,
        )
        controller.tasks.line.connect(print_line)
        controller.tasks.draw_event.connect(
            lambda event: (
                state["draws"].append(str(event.get("shape") or event.get("verb") or event.get("kind"))),
                print(
                    "DRAW "
                    + json.dumps({k: event.get(k) for k in ("kind", "verb", "shape", "line", "display", "label") if k in event}),
                    flush=True,
                ),
            )
        )
        controller.tasks.finished.connect(done)
        controller.tasks.failed.connect(lambda message: (print(f"FAILED {message}", flush=True), done()))
        if LIVE:
            started = controller.start_live(open_mic=False)
            print(f"live started={started}", flush=True)
            if not started:
                done()
                return
            feed_live()
            return
        started = controller.tasks.run(
            brain_url=controller.brain.url,
            token=controller.brain.token,
            settings=controller.settings,
            text=PROMPT,
            mode=MODE,
            target="freefall-fixture" if MODE == "background" else None,
            display=controller.resolve_display(),
            timeout_s=90,
        )
        print(f"started={started}", flush=True)
        if not started:
            done()

    def feed_live() -> None:
        try:
            with wave.open(LIVE_WAV, "rb") as handle:
                rate = handle.getframerate()
                channels = handle.getnchannels()
                pcm = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
        except Exception as exc:
            print(f"could not read {LIVE_WAV}: {exc}", flush=True)
            done()
            return
        if channels > 1:
            pcm = pcm.reshape(-1, channels).mean(axis=1).astype(np.int16)
        pcm = np.concatenate(
            [np.zeros(int(rate * 0.1), dtype=np.int16), pcm, np.zeros(int(rate * 1.0), dtype=np.int16)]
        )
        listener = controller.live_listener
        if listener is None:
            print("live listener went away", flush=True)
            done()
            return
        chunk = max(1, int(rate * 0.05))
        for i in range(0, len(pcm), chunk):
            listener.push(pcm[i : i + chunk], rate)
        print(f"fed {len(pcm)} samples at {rate} Hz from {LIVE_WAV}", flush=True)

    QTimer.singleShot(1200, start)
    QTimer.singleShot(125_000, lambda: (print("GLOBAL_TIMEOUT", flush=True), done()))
    app.exec()
    controller.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
