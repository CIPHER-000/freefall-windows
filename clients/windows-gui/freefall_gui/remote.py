"""Local companion server for the Freefall Android remote.

The server intentionally listens on loopback only. Reaching it from a phone is
the job of an encrypted private tunnel (for example `tailscale serve` or a
Cloudflare tunnel), so opening this port to the public internet is never
required.
"""

from __future__ import annotations

import hmac
import json
import logging
import queue
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QObject, QTimer

from .voice import VoiceError, transcribe_with_deepseek
from .winenv import read_user_env

if TYPE_CHECKING:
    from .app import FreefallController

LOG = logging.getLogger("freefall.gui.remote")
MAX_BODY = 12 * 1024 * 1024
MAX_TEXT = 20000
PAIR_WINDOW_S = 300.0
PAIR_FAILURES = 8


class ResponseFeed:
    """Thread-safe, bounded stream of agent messages for the phone."""

    def __init__(self, limit: int = 120) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=limit)
        self._next = 1
        self._cond = threading.Condition()

    def publish(self, kind: str, text: str, task: str = "", label: str = "") -> dict[str, Any] | None:
        text = str(text or "").strip()
        if not text:
            return None
        text = text[:12000]
        with self._cond:
            event: dict[str, Any] = {
                "id": self._next,
                "at": time.time(),
                "kind": kind,
                "text": text,
            }
            if task:
                event["task"] = str(task)[:4000]
            if label:
                event["label"] = label
            self._next += 1
            self._events.append(event)
            self._cond.notify_all()
            return event

    def since(self, after: int) -> list[dict[str, Any]]:
        with self._cond:
            return [event for event in self._events if int(event["id"]) > after]

    def wait(self, timeout: float = 1.0) -> None:
        with self._cond:
            self._cond.wait(timeout)

    def wake(self) -> None:
        with self._cond:
            self._cond.notify_all()


class PhoneServer(QObject):
    """Loopback HTTP API used by the Android app.

    All controller work is marshalled onto the GUI thread through a small
    callable queue and a QTimer, so the HTTP threads never touch Qt widgets.
    """

    def __init__(self, controller: "FreefallController") -> None:
        super().__init__(controller)
        self.controller = controller
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._calls: "queue.Queue[tuple[Callable[..., Any], tuple[Any, ...], threading.Event, dict[str, Any]]]" = (
            queue.Queue()
        )
        self._pair_failures: list[float] = []
        self._pair_lock = threading.Lock()
        self._token = ""
        self._code = ""
        self._feed = ResponseFeed()
        self._feed_id = uuid.uuid4().hex
        self._closed = threading.Event()
        self._pump = QTimer(self)
        self._pump.setInterval(20)
        self._pump.timeout.connect(self._drain)
        self._pump.start()

    def start(self) -> None:
        self.stop()
        self._closed = threading.Event()
        settings = self.controller.settings
        if not settings.phone_access:
            return
        self._token = settings.phone_token
        self._code = settings.phone_code
        try:
            self._httpd = ThreadingHTTPServer(("127.0.0.1", int(settings.phone_port)), self._handler())
        except OSError as exc:
            LOG.warning("phone server could not listen on 127.0.0.1:%s: %s", settings.phone_port, exc)
            self._httpd = None
            return
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="freefall-phone", daemon=True)
        self._thread.start()
        LOG.info("phone server listening on 127.0.0.1:%s", settings.phone_port)

    def stop(self) -> None:
        self._closed.set()
        self._feed.wake()
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def publish_response(self, kind: str, text: str, task: str = "", label: str = "") -> None:
        self._feed.publish(kind, text, task=task, label=label)

    def _drain(self) -> None:
        while True:
            try:
                fn, args, event, box = self._calls.get_nowait()
            except queue.Empty:
                break
            try:
                box["value"] = fn(*args)
            except Exception as exc:  # noqa: BLE001 - report it to the waiting HTTP thread
                box["error"] = exc
            finally:
                event.set()

    def call_ui(self, fn: Callable[..., Any], *args: Any) -> Any:
        if threading.current_thread() is threading.main_thread():
            return fn(*args)
        event = threading.Event()
        box: dict[str, Any] = {}
        self._calls.put((fn, args, event, box))
        if not event.wait(15.0):
            raise TimeoutError("Freefall is busy and did not answer the phone request")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _pair(self, code: str) -> tuple[str | None, int]:
        with self._pair_lock:
            now = time.monotonic()
            self._pair_failures = [t for t in self._pair_failures if now - t < PAIR_WINDOW_S]
            if len(self._pair_failures) >= PAIR_FAILURES:
                return None, 429
            if hmac.compare_digest(code.strip().upper(), self._code):
                self._pair_failures.clear()
                return self._token, 200
            self._pair_failures.append(now)
            return None, 401

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "FreefallPhone/1.0"
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                # The phone polls state once a second; keep that out of the log.
                if self.command != "GET":
                    LOG.info("phone: %s %s", self.command, self.path.split("?", 1)[0])

            def log_error(self, fmt: str, *args: Any) -> None:
                LOG.warning("phone: " + fmt, *args)

            def _send(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                header = self.headers.get("Authorization") or ""
                token = header[7:].strip() if header.lower().startswith("bearer ") else ""
                return bool(token and hmac.compare_digest(token, owner._token))

            def _body(self) -> bytes:
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    length = 0
                if length <= 0 or length > MAX_BODY:
                    raise ValueError("request body is empty or too large")
                return self.rfile.read(length)

            def _stream_events(self) -> None:
                closed = owner._closed
                query = parse_qs(urlparse(self.path).query)
                try:
                    since = max(0, int((query.get("since") or ["0"])[0]))
                except (TypeError, ValueError):
                    since = 0
                if (query.get("feed") or [""])[0] != owner._feed_id:
                    since = 0
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-transform")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                last_ping = time.monotonic()
                try:
                    self.wfile.write(b"retry: 1500\n\n")
                    self.wfile.flush()
                    while not closed.is_set():
                        events = owner._feed.since(since)
                        for event in events:
                            payload = dict(event)
                            payload["feed"] = owner._feed_id
                            line = json.dumps(payload, ensure_ascii=False)
                            self.wfile.write(
                                f"id: {event['id']}\ndata: {line}\n\n".encode("utf-8")
                            )
                            since = int(event["id"])
                        if events:
                            self.wfile.flush()
                            last_ping = time.monotonic()
                        else:
                            owner._feed.wait(1.0)
                            if time.monotonic() - last_ping >= 15.0:
                                self.wfile.write(b": ping\n\n")
                                self.wfile.flush()
                                last_ping = time.monotonic()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    self.close_connection = True

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path.rstrip("/")
                if path == "/api/events":
                    if not self._authorized():
                        self._send(401, {"ok": False, "error": "pair the phone first"})
                        return
                    self._stream_events()
                    return
                if path != "/api/state":
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                if not self._authorized():
                    self._send(401, {"ok": False, "error": "pair the phone first"})
                    return
                try:
                    state = owner.call_ui(owner.controller.remote_state)
                except Exception as exc:  # noqa: BLE001
                    self._send(500, {"ok": False, "error": str(exc)})
                    return
                self._send(200, {"ok": True, **state})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0].rstrip("/")
                if path == "/api/pair":
                    try:
                        data = json.loads(self._body().decode("utf-8"))
                        code = str(data.get("code") or "")
                    except (ValueError, UnicodeDecodeError):
                        self._send(400, {"ok": False, "error": "send the pairing code as JSON"})
                        return
                    token, status = owner._pair(code)
                    if token is None:
                        message = "too many wrong pairing attempts; wait a few minutes" if status == 429 else "wrong pairing code"
                        self._send(status, {"ok": False, "error": message})
                    else:
                        self._send(200, {"ok": True, "token": token})
                    return
                if not self._authorized():
                    self._send(401, {"ok": False, "error": "pair the phone first"})
                    return
                if path == "/api/task":
                    try:
                        data = json.loads(self._body().decode("utf-8"))
                        text = " ".join(str(data.get("text") or "").split())[:MAX_TEXT]
                    except (ValueError, UnicodeDecodeError):
                        self._send(400, {"ok": False, "error": "send the task as JSON"})
                        return
                    if not text:
                        self._send(400, {"ok": False, "error": "the task is empty"})
                        return
                    try:
                        result = owner.call_ui(owner.controller.remote_submit, text)
                    except Exception as exc:  # noqa: BLE001
                        self._send(500, {"ok": False, "error": str(exc)})
                        return
                    status = 200 if result.get("ok") else 409
                    self._send(status, result)
                    return
                if path == "/api/voice":
                    try:
                        pcm = self._body()
                    except ValueError as exc:
                        self._send(413, {"ok": False, "error": str(exc)})
                        return
                    if len(pcm) < 640:
                        self._send(400, {"ok": False, "error": "that was too short to hear"})
                        return
                    seconds = len(pcm) / 32000.0
                    key = read_user_env("DEEPSEEK_API_KEY")
                    if not key:
                        self._send(503, {"ok": False, "error": "no DeepSeek speech-to-text key on the PC"})
                        return
                    try:
                        text = transcribe_with_deepseek(pcm, seconds, key)
                    except VoiceError as exc:
                        self._send(422, {"ok": False, "error": str(exc)})
                        return
                    except Exception as exc:  # noqa: BLE001
                        self._send(502, {"ok": False, "error": str(exc)})
                        return
                    try:
                        result = owner.call_ui(owner.controller.remote_submit, text)
                    except Exception as exc:  # noqa: BLE001
                        self._send(500, {"ok": False, "error": str(exc)})
                        return
                    self._send(200, {"ok": bool(result.get("ok")), "text": text, **result})
                    return
                if path == "/api/stop":
                    try:
                        result = owner.call_ui(owner.controller.remote_stop)
                    except Exception as exc:  # noqa: BLE001
                        self._send(500, {"ok": False, "error": str(exc)})
                        return
                    self._send(200, result)
                    return
                if path == "/api/fast_mode":
                    try:
                        data = json.loads(self._body().decode("utf-8"))
                        enabled = bool(data.get("enabled"))
                    except (ValueError, UnicodeDecodeError):
                        self._send(400, {"ok": False, "error": "send fast mode as JSON"})
                        return
                    try:
                        result = owner.call_ui(owner.controller.remote_set_fast_mode, enabled)
                    except Exception as exc:  # noqa: BLE001
                        self._send(500, {"ok": False, "error": str(exc)})
                        return
                    status = 200 if result.get("ok") else 409
                    self._send(status, result)
                    return
                if path == "/api/mode":
                    try:
                        data = json.loads(self._body().decode("utf-8"))
                        mode = str(data.get("mode") or "").strip().lower()
                    except (ValueError, UnicodeDecodeError, AttributeError):
                        self._send(400, {"ok": False, "error": "send a mode as JSON"})
                        return
                    try:
                        result = owner.call_ui(owner.controller.remote_set_mode, mode)
                    except Exception as exc:  # noqa: BLE001
                        self._send(500, {"ok": False, "error": str(exc)})
                        return
                    status = 200 if result.get("ok") else 409
                    self._send(status, result)
                    return
                self._send(404, {"ok": False, "error": "not found"})

        return Handler
