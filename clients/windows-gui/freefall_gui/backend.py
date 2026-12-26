"""Run the installed Freefall brain and talk to it through the Windows client."""

from __future__ import annotations

import json
import re
import secrets
import socket
import subprocess
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

import psutil
from PySide6.QtCore import QObject, Signal

from . import paths
from .custom_providers import CUSTOM_PROVIDER_ID
from .settings import Settings
from .winenv import adopt_process, child_env


CREATE_NO_WINDOW = 0x08000000
BRAIN_PORTS = tuple(range(8765, 8781))
BRAIN_START_TIMEOUT_S = 45.0
TASK_TIMEOUT_DEFAULT_S = 180
RESULT_RE = re.compile(r"^(c_[0-9A-Za-z_]+)\s+ok=(true|false)\s*(.*)$")


def _run_hidden(args: list[str], *, env: dict[str, str] | None = None, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def _free_port(ports: tuple[int, ...]) -> int:
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no free local port for the Freefall brain")


def _port_open(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _kill_tree(pid: int) -> None:
    """Kill a process and its children silently."""
    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        return
    try:
        children = parent.children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            child.terminate()
        except psutil.Error:
            pass
    try:
        parent.terminate()
    except psutil.Error:
        pass
    gone, alive = psutil.wait_procs([parent, *children], timeout=2.0)
    for proc in alive:
        try:
            proc.kill()
        except psutil.Error:
            pass


@dataclass
class Task:
    text: str
    mode: str
    target: str | None
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    finished: bool = False
    success: bool = False
    exit_code: int | None = None
    error: str = ""
    lines: list[str] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    results: list[dict[str, Any]] = field(default_factory=list)
    stopped: bool = False
    hosted: str = ""

    @property
    def elapsed(self) -> float:
        end = self.ended if self.ended is not None else time.monotonic()
        return max(0.0, end - self.started)

    @property
    def ok_count(self) -> int:
        return sum(1 for row in self.results if row.get("ok"))

    @property
    def failed_count(self) -> int:
        return sum(1 for row in self.results if not row.get("ok"))


def _decorate_task_error(task: Task) -> None:
    """Add the most specific client error the GUI kept, and ask for guidance
    when the brain stopped because the same actions kept repeating."""
    if task.success or task.error.startswith("reading the Freefall client failed"):
        return
    failed = [
        f"{row.get('id', 'command')}: {str(row.get('error') or '').strip()}"
        for row in task.results
        if not row.get("ok") and row.get("error")
    ]
    if failed and failed[-1] not in task.error:
        detail = failed[-1][:300]
        task.error = f"{task.error}: {detail}" if task.error else detail
    if any(
        phrase in task.error
        for phrase in ("kept repeating", "kept returning", "toggling the screen")
    ) and "Please tell me" not in task.error:
        task.error += " Please tell me what you'd like me to do next."
    if task.mode == "background" and (
        "off_target_window" in task.error or "off_target_app" in task.error
    ) and "switch the PC to Drive mode" not in task.error:
        task.error += (
            " Background mode only controls the shared app; switch the PC to Drive mode "
            "for the taskbar, browser tabs, and other windows."
        )


class Install:
    """The installed Freefall files used by the tray app."""

    def __init__(self, root: Path):
        self.root = root
        self.client = root / "bin" / "freefall-windows.exe"
        self.brain_python = root / "brain" / "python" / "python.exe"

    @classmethod
    def discover(cls) -> "Install | None":
        root = paths.find_freefall_home()
        return cls(root) if root else None

    def check(self) -> list[str]:
        problems: list[str] = []
        if not self.client.is_file():
            problems.append(f"missing client: {self.client}")
        if not self.brain_python.is_file():
            problems.append(f"missing brain: {self.brain_python}")
        return problems


def provider_launch_env(settings: Settings) -> dict[str, str]:
    """Environment both the brain and the Rust client need to know the planner."""
    env = {"FREEFALL_PROVIDER": settings.spec}
    if settings.provider == CUSTOM_PROVIDER_ID:
        custom = settings.active_custom_provider
        if custom is not None:
            # The client's disclosure reads the same override as the brain.
            env[custom.base_url_env] = custom.base_url
    return env


def brain_launch(install: Install, settings: Settings, port: int, token: str) -> tuple[list[str], dict[str, str]]:
    """Build the brain command and its non-secret launch environment.

    A named custom provider is a dynamic OpenAI-compatible vendor. Its base
    URL goes to the brain through the documented FREEFALL_<VENDOR>_BASE_URL
    override, and --key-env names the provider's unique Windows user env var.
    The key value itself is inherited by child_env, never put in the command.
    """
    url = f"ws://127.0.0.1:{port}/v1/session"
    extra_env = {
        "FREEFALL_OWNER_TOKEN": token,
        "FREEFALL_OWNER_BRAIN": url,
        **provider_launch_env(settings),
    }
    if settings.unlimited_turns:
        # The brain reads this as its per-run planning budget. A large
        # budget removes the fixed turn cap while the task time limit,
        # repetition guard, safety gate and Esc twice still stop a run.
        extra_env["FREEFALL_MAX_TURNS"] = "1000000"
    # Keep the brain's own run timeout in step with the app's
    # "Longest a task may run" setting instead of the brain's 120 s default.
    # "No time limit" uses a practical unlimited budget.
    extra_env["FREEFALL_MAX_SECONDS"] = str(max(1, int(settings.runtime_limit_s)))
    if settings.fast_mode:
        # Skydive-style fast path: no per-action hosted decision round
        # trip, and the client captures smaller, fresher frames.
        extra_env["FREEFALL_MAX_EDGE"] = "1024"
        extra_env["FREEFALL_FPS"] = "8"
        extra_env["FREEFALL_JPEG_QUALITY"] = "60"
    args = [
        str(install.brain_python),
        "-I",
        "-B",
        "-u",
        "-m",
        "freefall.cli",
        "serve",
        "--only-named-hosted",
        "--provider",
        settings.spec,
        "--decider",
        settings.decider_spec,
        "--port",
        str(port),
    ]
    if settings.provider == CUSTOM_PROVIDER_ID:
        custom = settings.active_custom_provider
        if custom is not None:
            args.extend(["--key-env", f"{custom.id}={custom.env_var}"])
    return args, extra_env


class BrainManager(QObject):
    """Owns one bundled Python brain and its owner token."""

    state_changed = Signal(str, str)
    log_line = Signal(str)
    crashed = Signal(str)
    notes_changed = Signal()

    def __init__(self, install: Install, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self.install = install
        self.settings = settings
        self.state = "stopped"
        self.detail = ""
        self.port: int | None = None
        self.url: str = ""
        self.token: str | None = None
        self.proc: subprocess.Popen[str] | None = None
        self._start_thread: threading.Thread | None = None
        self._reader_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._lines: deque[str] = deque(maxlen=600)
        self._notes: list[str] = []

    # ------------------------------------------------------------------ state
    @property
    def ready(self) -> bool:
        return self.state == "ready" and self.url != "" and self.token is not None

    def notes(self) -> list[str]:
        with self._lock:
            return list(self._notes)

    def tail(self, count: int = 80) -> list[str]:
        with self._lock:
            return list(self._lines)[-count:]

    def _emit(self, state: str, detail: str = "") -> None:
        self.state = state
        self.detail = detail
        self.state_changed.emit(state, detail)

    def _add_note(self, line: str) -> None:
        with self._lock:
            if line not in self._notes:
                self._notes.append(line)
        self.notes_changed.emit()

    def _add_line(self, line: str) -> None:
        with self._lock:
            self._lines.append(line)
        self.log_line.emit(line)
        if line.startswith("note: ") or line.startswith("brain python:") or "brain listening on" in line:
            self._add_note(line)

    # ------------------------------------------------------------------ start
    def start(self) -> None:
        if self._start_thread and self._start_thread.is_alive():
            return
        if self.proc is not None and self.proc.poll() is None:
            return
        self._stop.clear()
        self._notes.clear()
        with self._lock:
            self._lines.clear()
        self.port = None
        self.url = ""
        self.token = None
        self._emit("starting", "Starting the brain…")
        self._start_thread = threading.Thread(target=self._start_worker, name="freefall-brain-start", daemon=True)
        self._start_thread.start()

    def _start_worker(self) -> None:
        try:
            port = _free_port(BRAIN_PORTS)
            self.port = port
            token = secrets.token_hex(32)
            self.token = token
            url = f"ws://127.0.0.1:{port}/v1/session"
            self.url = url
            args, extra_env = brain_launch(self.install, self.settings, port, token)
            env = child_env(extra_env)
            process = subprocess.Popen(
                args,
                env=env,
                cwd=str(self.install.root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
            with self._lock:
                self.proc = process
            adopt_process(process)
            self._reader_thread = threading.Thread(
                target=self._reader, args=(process,), name="freefall-brain-read", daemon=True
            )
            self._reader_thread.start()

            deadline = time.monotonic() + BRAIN_START_TIMEOUT_S
            while time.monotonic() < deadline and not self._stop.is_set():
                if process.poll() is not None:
                    break
                if _port_open(port):
                    break
                time.sleep(0.2)
            if self._stop.is_set():
                return
            if not _port_open(port):
                tail = "\n".join(self.tail(20))
                self.stop()
                self._emit("error", "The Freefall brain did not start.\n" + tail)
                return

            # Prove the brain on that port is the one we started. --fake opens
            # no capture and sends no frame; without --text it only checks.
            check_env = dict(env)
            try:
                checked = _run_hidden(
                    [
                        str(self.install.client),
                        "--brain",
                        url,
                        "--fake",
                    ],
                    env=check_env,
                    timeout=25,
                )
            except subprocess.TimeoutExpired:
                checked = None
            if self._stop.is_set():
                return
            if checked is None or checked.returncode != 0:
                detail = (checked.stderr or checked.stdout) if checked is not None else "timed out"
                self.stop()
                self._emit("error", "The brain rejected the owner check.\n" + (detail or "").strip())
                return
            # Give the reader a moment to pick up the notes the brain printed
            # before the socket was open.
            time.sleep(0.25)
            self._emit("ready", f"{self.settings.label} · {self.settings.model_label}")
        except Exception as exc:  # noqa: BLE001 - surface every startup failure to the GUI
            self.stop()
            self._emit("error", f"Could not start the brain: {exc}")

    def _reader(self, process: subprocess.Popen[str]) -> None:
        try:
            assert process.stdout is not None
            for raw in process.stdout:
                self._add_line(raw.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        finally:
            code = process.poll()
            if self.proc is process:
                if code is None and self._reader_thread is not None:
                    try:
                        code = process.wait(timeout=2)
                    except Exception:
                        code = None
                if not self._stop.is_set():
                    self._emit("error", "The Freefall brain stopped.")
                    self.crashed.emit("The Freefall brain stopped.")

    # ------------------------------------------------------------------- stop
    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            process = self.proc
        if process is not None and process.poll() is None:
            _kill_tree(process.pid)
        try:
            if process is not None and process.stdout is not None:
                process.stdout.close()
        except OSError:
            pass
        with self._lock:
            self.proc = None
        if self.state != "error":
            self._emit("stopped", "")
        self.port = None
        self.url = ""
        self.token = None


class TaskRunner(QObject):
    """Runs one client process and streams its output to the popover."""

    started = Signal(object)
    line = Signal(str)
    confirm_requested = Signal(dict)
    draw_event = Signal(dict)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, install: Install, parent: QObject | None = None):
        super().__init__(parent)
        self.install = install
        self.task: Task | None = None
        self.proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._stopping = False
        self._run_id = 0
        self._lock = threading.Lock()
        self._pending_confirm: dict[str, Any] | None = None

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.finished

    def run(
        self,
        *,
        brain_url: str,
        token: str,
        settings: Settings,
        text: str,
        mode: str,
        target: str | None,
        display: int | None,
        timeout_s: int,
        fake: bool = False,
        extra_env: dict[str, str] | None = None,
    ) -> bool:
        if self.running:
            return False
        text = text.strip()
        if not text:
            self.failed.emit("Type or say something first.")
            return False
        target = (target or "").strip() or None
        if mode == "background" and not target:
            self.failed.emit("Background mode needs an app. Pick one under the mode buttons.")
            return False
        args = [
            str(self.install.client),
            "--brain",
            brain_url,
            "--text",
            text,
            "--mode",
            mode,
            "--seconds",
            str(max(10, int(timeout_s))),
            "--yes",
            "--draw",
        ]
        if display:
            args.extend(["--display", str(int(display))])
        if target:
            args.extend(["--private", target])
        if mode == "drive":
            args.append("--drive-consent")
        env = child_env(
            {
                "FREEFALL_OWNER_TOKEN": token,
                "FREEFALL_OWNER_BRAIN": brain_url,
                **provider_launch_env(settings),
            }
        )
        if extra_env:
            env.update(extra_env)
        with self._lock:
            self._run_id += 1
        self._stop.clear()
        self._stopping = False
        self.task = Task(text=text, mode=mode, target=target)
        self.started.emit(self.task)
        self._thread = threading.Thread(
            target=self._worker, args=(args, env, fake), name="freefall-task", daemon=True
        )
        self._thread.start()
        return True

    def _worker(self, args: list[str], env: dict[str, str], fake: bool) -> None:
        task = self.task
        if task is None:
            return
        if fake:
            args.insert(1, "--fake")
        else:
            args.append("--confirm-ui")
        try:
            process = subprocess.Popen(
                args,
                env=env,
                stdin=subprocess.DEVNULL if fake else subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            task.finished = True
            task.ended = time.monotonic()
            task.error = f"Could not start the Freefall client: {exc}"
            self.finished.emit(task)
            return
        with self._lock:
            self.proc = process
        adopt_process(process)
        try:
            assert process.stdout is not None
            for raw in process.stdout:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                if line.startswith("draw: "):
                    self._parse(task, line)
                    continue
                task.lines.append(line)
                self.line.emit(line)
                self._parse(task, line)
        except (OSError, ValueError) as exc:
            task.error = f"reading the Freefall client failed: {exc}"
        finally:
            try:
                code = process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _kill_tree(process.pid)
                try:
                    code = process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    code = None
            with self._lock:
                self.proc = None
            self._pending_confirm = None
            task.exit_code = code
            task.finished = True
            task.ended = time.monotonic()
            task.success = code == 0 and not task.error
            if self._stopping:
                task.stopped = True
                task.success = True
            if not task.success and not task.error:
                if any("confirm false:" in line for line in task.lines):
                    task.error = "A confirmation was declined, so the task stopped."
                else:
                    brain_errors = [
                        line[len("log: brain error "):].strip()
                        for line in task.lines
                        if line.startswith("log: brain error ")
                    ]
                    errors = [line for line in reversed(task.lines) if line.startswith("error:")]
                    if brain_errors:
                        task.error = brain_errors[-1]
                    else:
                        task.error = errors[0][7:].strip() if errors else f"the client exited with code {code}"
            _decorate_task_error(task)
            self.finished.emit(task)

    def _parse(self, task: Task, line: str) -> None:
        if line.startswith("draw: "):
            try:
                event = json.loads(line[6:])
            except ValueError:
                return
            if isinstance(event, dict):
                self.draw_event.emit(event)
            return
        match = RESULT_RE.match(line)
        if match:
            task.results.append(
                {"id": match.group(1), "ok": match.group(2) == "true", "error": match.group(3).strip()}
            )
            return
        if line.startswith("say: "):
            task.said.append(line[5:].strip())
        elif line.startswith("confirm-request "):
            try:
                data = json.loads(line[len("confirm-request ") :])
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            summary = str(data.get("summary") or "Freefall needs your OK before this step.")
            try:
                countdown = float(data.get("countdown_s") or 60.0)
            except (TypeError, ValueError):
                countdown = 60.0
            payload = {
                "confirm_id": str(data.get("confirm_id") or ""),
                "summary": summary,
                "countdown_s": max(5.0, min(countdown, 300.0)),
            }
            self._pending_confirm = payload
            self.confirm_requested.emit(payload)
        elif line.startswith("step: "):
            step = line[6:].strip()
            if step:
                task.steps.append(step)
        elif line.startswith("hosted services the brain sends"):
            task.hosted = line.split(":", 1)[1].strip() if ":" in line else line
        elif line.startswith("stopped: "):
            task.stopped = True

    def stop(self) -> None:
        """Ask the client to stop exactly as the user does: Esc twice."""
        if not self.running:
            return
        self._stopping = True
        self._stop.set()
        from .winenv import send_escape_twice
        with self._lock:
            run_id = self._run_id

        if self._pending_confirm is not None:
            self.answer_confirm(False)
        send_escape_twice()

        threading.Thread(
            target=self._force_stop,
            args=(run_id,),
            name="freefall-task-stop",
            daemon=True,
        ).start()

    def _force_stop(self, run_id: int) -> None:
        """Kill only the run that was active when stop() was called.

        A correction stops the old client and starts a replacement immediately.
        This timer must not wake up later and kill that replacement.
        """
        time.sleep(3.0)
        with self._lock:
            if self._run_id != run_id:
                return
            process = self.proc
        if process is not None and process.poll() is None:
            _kill_tree(process.pid)

    def answer_confirm(self, approved: bool) -> bool:
        """Send one yes/no answer to the client's pending confirm-request."""
        with self._lock:
            process = self.proc
        if process is None or process.poll() is not None or process.stdin is None:
            return False
        try:
            process.stdin.write("yes\n" if approved else "no\n")
            process.stdin.flush()
        except (OSError, ValueError):
            return False
        self._pending_confirm = None
        return True

    def kill(self) -> None:
        """Immediate shutdown for app exit: end the client and its children."""
        if not self.running:
            return
        self._stopping = True
        self._stop.set()
        with self._lock:
            process = self.proc
        if process is not None and process.poll() is None:
            _kill_tree(process.pid)

    def wait(self, timeout: float | None = None) -> None:
        """Test helper: wait for the current worker thread."""
        if self._thread is not None:
            self._thread.join(timeout)


def pcm_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def resample_int16(samples: "Any", source_rate: int, target_rate: int = 16000) -> bytes:
    """Linear resampling of a mono int16 numpy array to 16 kHz PCM bytes."""
    import numpy as np

    data = np.asarray(samples, dtype=np.float32)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if source_rate != target_rate and len(data) > 0:
        count = max(1, int(round(len(data) * target_rate / source_rate)))
        old = np.linspace(0.0, 1.0, num=len(data), endpoint=False)
        new = np.linspace(0.0, 1.0, num=count, endpoint=False)
        data = np.interp(new, old, data).astype(np.float32)
    return np.clip(data, -32768, 32767).astype(np.int16).tobytes()
