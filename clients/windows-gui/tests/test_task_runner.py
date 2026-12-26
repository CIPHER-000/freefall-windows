from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from freefall_gui import backend  # noqa: E402
from freefall_gui.settings import Settings  # noqa: E402


class _AliveProcess:
    pid = 4242

    def poll(self):
        return None


def test_old_stop_force_does_not_kill_a_new_run(monkeypatch):
    runner = backend.TaskRunner(SimpleNamespace(client="client.exe"))
    kills: list[int] = []
    monkeypatch.setattr(backend.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(backend, "_kill_tree", lambda pid: kills.append(pid))
    runner.proc = _AliveProcess()
    runner._run_id = 2
    runner._force_stop(1)
    assert kills == []


def test_force_stop_kills_its_own_run(monkeypatch):
    runner = backend.TaskRunner(SimpleNamespace(client="client.exe"))
    kills: list[int] = []
    monkeypatch.setattr(backend.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(backend, "_kill_tree", lambda pid: kills.append(pid))
    runner.proc = _AliveProcess()
    runner._run_id = 2
    runner._force_stop(2)
    assert kills == [4242]


def test_starting_a_task_advances_the_run_id(monkeypatch):
    class DummyThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(backend.threading, "Thread", DummyThread)
    runner = backend.TaskRunner(SimpleNamespace(client="client.exe"))
    assert runner.run(
        brain_url="ws://127.0.0.1:1",
        token="test-token",
        settings=Settings(),
        text="first task",
        mode="dry-run",
        target=None,
        display=None,
        timeout_s=10,
    )
    assert runner._run_id == 1


def test_failure_includes_the_failed_result_error():
    task = backend.Task(text="open something", mode="drive", target=None)
    task.error = "stopped: Task stopped: command failed or denied"
    task.results.append({"id": "c_0012", "ok": False, "error": "bad_command: no point for the click"})
    backend._decorate_task_error(task)
    assert "c_0012: bad_command: no point for the click" in task.error


def test_loop_failure_asks_the_user_for_guidance():
    task = backend.Task(text="refresh once", mode="drive", target=None)
    task.error = "stuck: Stopped: the same actions kept repeating without progress"
    backend._decorate_task_error(task)
    assert task.error.endswith("Please tell me what you'd like me to do next.")


def test_background_off_target_failure_explains_drive_mode():
    task = backend.Task(text="open Edge", mode="background", target="Edge")
    task.error = "stopped: Task stopped: command failed or denied: c_001: off_target_window"
    task.results.append({"id": "c_001", "ok": False, "error": "off_target_window: the target app is not in front"})
    backend._decorate_task_error(task)
    assert "Background mode only controls the shared app" in task.error
    assert "switch the PC to Drive mode" in task.error
