"""Always-on listening with the DeepSeek voice pipeline.

The macOS app's Live mode talks to a realtime speech model. On Windows the
same user experience is built from the pieces already in Freefall: a
continuous microphone stream, local voice-activity detection, DeepSeek
speech-to-text, then the ordinary planner/executor. It pauses while spoken
replies are playing so the agent never transcribes its own voice.
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

import numpy as np
import sounddevice as sd
from PySide6.QtCore import QObject, Signal

from .backend import resample_int16
from .voice import VoiceError, resolve_device, transcribe_with_deepseek


FRAME_MS = 30
SILENCE_MS = 750
MIN_UTTERANCE_MS = 350
MAX_UTTERANCE_S = 20.0
MAX_QUEUE = 800


class LiveListener(QObject):
    """Continuous microphone -> local VAD -> DeepSeek ASR -> utterance signal."""

    utterance = Signal(str)
    error = Signal(str)
    speech_started = Signal()
    speech_ended = Signal()

    def __init__(self, *, muted: Callable[[], bool] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._muted = muted or (lambda: False)
        self._queue: queue.Queue[tuple[np.ndarray, int] | None] = queue.Queue(maxsize=MAX_QUEUE)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stream: sd.InputStream | None = None
        self._rate = 0
        self._channels = 1
        self._started = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------------ start
    def start(self, choice: str | int | None = None, *, open_mic: bool = True) -> None:
        if self.running:
            return
        self._stop.clear()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        if open_mic:
            self._open_mic(choice)
        self._thread = threading.Thread(target=self._run, name="freefall-live", daemon=True)
        self._thread.start()
        self._started = True

    def _open_mic(self, choice: str | int | None) -> None:
        device = resolve_device(choice)
        try:
            info = sd.query_devices(device, kind="input") if device is not None else sd.query_devices(kind="input")
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(f"No microphone is available: {exc}") from exc
        rate = int(round(float(info.get("default_samplerate") or 48000)))
        max_channels = max(1, int(info.get("max_input_channels") or 1))
        errors: list[str] = []
        for channels in (1, min(2, max_channels)):
            try:
                stream = sd.InputStream(
                    device=device,
                    samplerate=rate,
                    channels=channels,
                    dtype="int16",
                    callback=self._callback,
                    blocksize=0,
                )
                self._rate = rate
                self._channels = channels
                stream.start()
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
                continue
            self._stream = stream
            return
        detail = "; ".join(errors[-2:]) or "no input format was accepted"
        raise VoiceError(f"Could not open the microphone: {detail}")

    def _callback(self, indata: np.ndarray, _frames: int, _time: Any, _status: Any) -> None:
        try:
            self._queue.put_nowait((indata.copy(), self._rate))
        except queue.Full:
            pass

    def push(self, pcm: np.ndarray, rate: int) -> None:
        """Feed audio in tests, or add a custom source without opening a mic."""
        self._queue.put((np.asarray(pcm), int(rate)))

    def stop(self) -> None:
        self._stop.set()
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)
        self._started = False

    # ---------------------------------------------------------------- worker
    def _run(self) -> None:
        rate = 0
        pending = np.empty(0, dtype=np.float32)
        frame_len = 0
        in_speech = False
        speech: list[np.ndarray] = []
        pre_roll: list[np.ndarray] = []
        speech_s = 0.0
        silence_s = 0.0
        noise_floor = 0.0
        above = 0
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            chunk, chunk_rate = item
            if rate == 0:
                rate = chunk_rate
                frame_len = max(1, int(rate * FRAME_MS / 1000))
            if chunk_rate != rate:
                continue
            data = np.asarray(chunk, dtype=np.float32)
            if data.ndim > 1:
                data = data.mean(axis=1)
            data = data.reshape(-1) / 32768.0
            pending = np.concatenate((pending, data)) if len(pending) else data
            while len(pending) >= frame_len:
                frame = pending[:frame_len]
                pending = pending[frame_len:]
                if self._muted():
                    above = 0
                    pre_roll = []
                    if in_speech:
                        in_speech = False
                        speech = []
                        pre_roll = []
                        speech_s = 0.0
                        self.speech_ended.emit()
                    continue
                rms = float(np.sqrt(np.mean(frame * frame)))
                if not in_speech:
                    if rms < 0.025:
                        noise_floor = (0.94 * noise_floor + 0.06 * rms) if noise_floor else rms
                    threshold = max(0.015, min(0.06, noise_floor * 3.5))
                    pre_roll.append(frame)
                    if len(pre_roll) > 4:
                        pre_roll.pop(0)
                    if rms >= threshold:
                        above += 1
                    else:
                        above = 0
                    if above >= 2:
                        in_speech = True
                        speech = list(pre_roll)
                        pre_roll = []
                        speech_s = len(speech) * FRAME_MS / 1000.0
                        silence_s = 0.0
                        above = 0
                        self.speech_started.emit()
                    continue
                speech.append(frame)
                speech_s += FRAME_MS / 1000.0
                if rms >= threshold:
                    silence_s = 0.0
                else:
                    silence_s += FRAME_MS / 1000.0
                if (silence_s >= SILENCE_MS / 1000.0 and speech_s >= MIN_UTTERANCE_MS / 1000.0) or speech_s >= MAX_UTTERANCE_S:
                    self._finish(speech, rate)
                    in_speech = False
                    speech = []
                    speech_s = 0.0
                    silence_s = 0.0
        # Shutdown: drop any half-spoken phrase without sending it.
        if in_speech:
            self.speech_ended.emit()

    def _finish(self, frames: list[np.ndarray], rate: int) -> None:
        if not frames:
            return
        self.speech_ended.emit()
        if self._stop.is_set():
            return
        audio = np.concatenate(frames)
        if len(audio) == 0:
            return
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        pcm = resample_int16(pcm16, rate, 16000)
        seconds = len(pcm) / 2.0 / 16000.0
        from .winenv import read_user_env

        key = read_user_env("DEEPSEEK_API_KEY")
        if not key:
            self.error.emit("Live listening needs a DeepSeek API key. Add one in Settings > Models.")
            return
        try:
            text = transcribe_with_deepseek(pcm, seconds, key)
        except VoiceError as exc:
            text = str(exc)
            if "didn't catch" in text.lower() or "too short" in text.lower():
                return
            self.error.emit(text)
            return
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"Live listening speech-to-text failed: {exc}")
            return
        text = " ".join(str(text or "").split())
        if text:
            self.utterance.emit(text)
