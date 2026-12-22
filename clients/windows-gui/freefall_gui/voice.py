"""Push-to-talk, DeepSeek speech-to-text, and Windows spoken replies."""

from __future__ import annotations

import base64
import subprocess
import threading
import time
from typing import Any

import httpx
import numpy as np
import sounddevice as sd
from PySide6.QtCore import QObject, Signal

from .backend import pcm_to_wav, resample_int16
from .winenv import read_user_env


CREATE_NO_WINDOW = 0x08000000
ASR_URL = "https://api.deepseek.com/v1/tools/asr"
ASR_MAX_SECONDS = 120.0


class VoiceError(RuntimeError):
    pass


def input_devices() -> list[dict[str, Any]]:
    """Microphone devices with the system default marked."""
    try:
        devices = sd.query_devices()
    except Exception:
        return []
    try:
        default_in = sd.default.device[0]
    except Exception:
        default_in = None
    rows: list[dict[str, Any]] = []
    for index, device in enumerate(devices):
        if int(device.get("max_input_channels", 0)) <= 0:
            continue
        host = ""
        try:
            host = sd.query_hostapis(device.get("hostapi", 0)).get("name", "")
        except Exception:
            pass
        rows.append(
            {
                "index": index,
                "name": str(device.get("name", f"Input {index}")),
                "hostapi": host,
                "channels": int(device.get("max_input_channels", 1)),
                "default": index == default_in,
            }
        )
    return rows


def resolve_device(choice: str | int | None) -> int | None:
    """A saved device index or name -> sounddevice index, or None for default."""
    text = str(choice or "").strip()
    if not text:
        return None
    devices = input_devices()
    if text.isdigit():
        index = int(text)
        if any(row["index"] == index for row in devices):
            return index
    for row in devices:
        if row["name"].casefold() == text.casefold():
            return int(row["index"])
    for row in devices:
        if text.casefold() in row["name"].casefold():
            return int(row["index"])
    return None


class Recorder:
    """Hold-to-talk microphone recorder. Produces 16 kHz mono PCM16."""

    def __init__(self) -> None:
        self._stream: sd.InputStream | None = None
        self._frames: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._rate = 0
        self._channels = 1
        self.started_at = 0.0

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self, choice: str | int | None = None) -> None:
        if self._stream is not None:
            self.stop()
        device = resolve_device(choice)
        try:
            info = sd.query_devices(device, kind="input") if device is not None else sd.query_devices(kind="input")
        except Exception as exc:
            raise VoiceError(f"No microphone is available: {exc}") from exc
        rate = int(round(float(info.get("default_samplerate") or 48000)))
        max_channels = max(1, int(info.get("max_input_channels") or 1))
        errors: list[str] = []
        for channels in (1, min(2, max_channels)):
            chunks: list[np.ndarray] = []

            def make_callback(target: list[np.ndarray]):
                def callback(indata: np.ndarray, _frames: int, _time: Any, _status: Any) -> None:
                    try:
                        target.append(indata.copy())
                    except Exception:
                        pass

                return callback

            try:
                stream = sd.InputStream(
                    device=device,
                    samplerate=rate,
                    channels=channels,
                    dtype="int16",
                    callback=make_callback(chunks),
                    blocksize=0,
                )
                stream.start()
            except Exception as exc:
                errors.append(str(exc))
                continue
            self._frames = chunks
            self._channels = channels
            self._rate = rate
            self._stream = stream
            self.started_at = time.monotonic()
            return
        detail = "; ".join(errors[-2:]) or "no input format was accepted"
        raise VoiceError(f"Could not open the microphone: {detail}")

    def stop(self) -> tuple[bytes, float]:
        """Stop and return (pcm16 at 16 kHz, duration in seconds)."""
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        with self._lock:
            chunks, self._frames = self._frames, []
        rate = self._rate or 48000
        if not chunks:
            return b"", 0.0
        try:
            data = np.concatenate(chunks, axis=0)
        except ValueError:
            return b"", 0.0
        if data.ndim > 1 and data.shape[1] > 1:
            data = data.mean(axis=1)
        seconds = len(data) / rate if rate else 0.0
        pcm = resample_int16(data.reshape(-1), rate, 16000)
        return pcm, seconds

    def cancel(self) -> None:
        self._stream = None
        with self._lock:
            self._frames = []


def deepseek_base_url() -> str:
    return (read_user_env("FREEFALL_DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")


def transcribe_with_deepseek(pcm: bytes, seconds: float, api_key: str) -> str:
    """Turn held-to-talk audio into text through DeepSeek's /v1/tools/asr."""
    if not api_key:
        raise VoiceError("Voice needs a DeepSeek API key. Add one in Settings > Models.")
    if seconds <= 0.15 or not pcm:
        raise VoiceError("That was too short to hear. Hold the keys while you speak.")
    if seconds > ASR_MAX_SECONDS:
        raise VoiceError(f"Voice holds up to {ASR_MAX_SECONDS:.0f} seconds at a time.")
    wav = pcm_to_wav(pcm, 16000)
    try:
        response = httpx.post(
            f"{deepseek_base_url()}/v1/tools/asr",
            headers={"authorization": f"Bearer {api_key}"},
            files={"file": ("audio.wav", wav, "audio/wav")},
            timeout=httpx.Timeout(45.0, connect=10.0),
        )
    except httpx.HTTPError as exc:
        raise VoiceError(f"Could not reach DeepSeek speech-to-text: {exc}") from exc
    if response.status_code >= 400:
        message = response.text.replace(api_key, "***")
        raise VoiceError(f"DeepSeek speech-to-text returned HTTP {response.status_code}: {message[:200]}")
    try:
        data = response.json()
    except ValueError as exc:
        raise VoiceError("DeepSeek speech-to-text sent back something that was not JSON.") from exc
    text = str(data.get("text") or "").strip()
    if not text:
        raise VoiceError("I didn't catch any speech. Try again a little closer to the microphone.")
    return text


class Speaker:
    """Speaks agent replies with the built-in Windows voice (SAPI), optionally."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def speak(self, text: str) -> None:
        text = " ".join((text or "").split())
        if not text:
            return
        self.stop()
        encoded_text = base64.b64encode(text.encode("utf-8")).decode("ascii")
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 0; $s.Volume = 85; "
            f"$t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded_text}')); "
            "$s.Speak($t)"
        )
        encoded_script = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        try:
            process = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-EncodedCommand",
                    encoded_script,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError:
            return
        with self._lock:
            self._proc = process

    def stop(self) -> None:
        with self._lock:
            process, self._proc = self._proc, None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    @property
    def speaking(self) -> bool:
        with self._lock:
            process = self._proc
        return process is not None and process.poll() is None


def _normalise_key(name: str) -> str:
    normal = (name or "").strip().lower()
    for prefix in ("left ", "right "):
        if normal.startswith(prefix):
            normal = normal[len(prefix) :]
    aliases = {
        "control": "ctrl",
        "win": "windows",
        "super": "windows",
        "escape": "esc",
        "return": "enter",
    }
    return aliases.get(normal, normal)


def parse_hotkey(text: str) -> set[str]:
    parts = {_normalise_key(part) for part in str(text or "").split("+") if part.strip()}
    if not parts:
        raise ValueError("a talk shortcut needs at least one key, for example ctrl+space")
    if not any(part not in {"ctrl", "shift", "alt", "windows"} for part in parts):
        raise ValueError("a talk shortcut needs a non-modifier key, for example ctrl+space")
    return parts


class HotkeyListener(QObject):
    """Global hold-to-talk shortcut using a low-level keyboard hook.

    Holding every key in the shortcut starts; releasing any of them stops.
    This mirrors the Mac app's hold-to-talk shortcut. The hook never blocks
    keys from the app you are using.
    """

    pressed = Signal()
    released = Signal()
    error = Signal(str)

    def __init__(self, hotkey: str, parent: QObject | None = None):
        super().__init__(parent)
        self._handler: Any = None
        self._parts: set[str] = set()
        self._down: set[str] = set()
        self._active = False
        self._lock = threading.Lock()
        self.set_hotkey(hotkey)

    @property
    def hotkey(self) -> str:
        order = ["ctrl", "alt", "shift", "windows"]
        modifiers = [part for part in order if part in self._parts]
        rest = sorted(part for part in self._parts if part not in order)
        return "+".join([*modifiers, *rest])

    def set_hotkey(self, hotkey: str) -> None:
        text = str(hotkey or "").strip()
        if text.lower() in {"", "none", "off"}:
            self._parts = set()
            return
        self._parts = parse_hotkey(text)
        self._down.clear()
        self._active = False

    def start(self) -> None:
        if self._handler is not None:
            return
        try:
            import keyboard

            self._handler = keyboard.hook(self._on_event)
        except Exception as exc:  # noqa: BLE001 - the app keeps working with text
            self._handler = None
            self.error.emit(f"The global talk shortcut is unavailable: {exc}")

    def stop(self) -> None:
        if self._handler is None:
            return
        try:
            import keyboard

            keyboard.unhook(self._handler)
        except Exception:
            pass
        self._handler = None

    def _on_event(self, event: Any) -> None:
        if not self._parts:
            return
        name = _normalise_key(getattr(event, "name", "") or "")
        kind = getattr(event, "event_type", "")
        if not name:
            return
        with self._lock:
            if kind == "down":
                self._down.add(name)
            elif kind == "up":
                self._down.discard(name)
            combo = self._parts <= self._down
            if combo and not self._active:
                self._active = True
                self.pressed.emit()
            elif self._active and not combo:
                self._active = False
                self.released.emit()
