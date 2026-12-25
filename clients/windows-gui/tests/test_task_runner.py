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
