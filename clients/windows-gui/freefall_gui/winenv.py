"""Small Windows-only helpers: user environment, windows, and safe desktop calls."""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from typing import Any

try:  # Windows only, but importing this module on CI is still nice.
    import winreg
except ImportError:  # pragma: no cover - non-Windows
    winreg = None  # type: ignore[assignment]

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


ENVIRONMENT_KEY = r"Environment"
HWND_BROADCAST = 0xFFFF
WM_SETTINGCHANGE = 0x001A
SMTO_ABORTIFHUNG = 0x0002
WDA_EXCLUDEFROMCAPTURE = 0x00000011


# --------------------------------------------------------------------------- env
def _expand(value: str) -> str:
    return os.path.expandvars(value) if value else value


def user_env_values() -> dict[str, str]:
    """Every value in HKCU\\Environment, with %VAR% references expanded."""
    values: dict[str, str] = {}
    if winreg is None:
        return values
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENVIRONMENT_KEY) as key:
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                values[name] = _expand(str(value))
                index += 1
    except OSError:
        pass
    return values


def read_user_env(name: str, default: str | None = None) -> str | None:
    """Read a saved user environment variable, falling back to this process."""
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENVIRONMENT_KEY) as key:
                value, _kind = winreg.QueryValueEx(key, name)
                if value not in (None, ""):
                    return _expand(str(value))
        except OSError:
            pass
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _broadcast_environment_change() -> None:
    try:
        user32 = ctypes.windll.user32
        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        text = ctypes.c_wchar_p("Environment")
        user32.SendMessageTimeoutW(
            HWND_BROADCAST,
            WM_SETTINGCHANGE,
            0,
            ctypes.cast(text, ctypes.c_void_p).value,
            SMTO_ABORTIFHUNG,
            5000,
            ctypes.byref(ctypes.c_size_t()),
        )
    except Exception:
        pass


def write_user_env(name: str, value: str) -> None:
    """Persist a user environment variable, without blocking the UI.

    A synchronous WM_SETTINGCHANGE broadcast can wait many seconds for an
    unrelated hung window, so it runs on a daemon thread. This app reads the
    registry itself when it starts a brain or a client, so its own next launch
    sees the value immediately either way.
    """
    if winreg is None:
        raise RuntimeError("Windows user environment is not available")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, ENVIRONMENT_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    threading.Thread(target=_broadcast_environment_change, name="freefall-env-broadcast", daemon=True).start()


def delete_user_env(name: str) -> None:
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENVIRONMENT_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        return
    threading.Thread(target=_broadcast_environment_change, name="freefall-env-broadcast", daemon=True).start()


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """This process's environment with saved user variables layered in.

    The app is often started by Explorer, which may have an older environment
    than a key saved a minute ago with setx or by Settings. PATH and the
    temporary variables stay as this process has them (they contain the
    machine parts, too).
    """
    env = dict(os.environ)
    keep = {"PATH", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "HOME"}
    for name, value in user_env_values().items():
        if name.upper() not in keep:
            env[name] = value
    if extra:
        env.update(extra)
    return env


# ------------------------------------------------------------------------- windows
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def set_app_user_model_id(app_id: str) -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


_EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)


def _window_text(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buffer, length + 1)
    return buffer.value


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _enum_windows() -> list[tuple[int, int, str]]:
    user32 = ctypes.windll.user32
    found: list[tuple[int, int, str]] = []

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return True
        title = _window_text(hwnd)
        if not title.strip():
            return True
        ex_style = user32.GetWindowLongW(wintypes.HWND(hwnd), -20)
        if ex_style & 0x00000080:  # WS_EX_TOOLWINDOW
            return True
        found.append((int(hwnd), _window_pid(hwnd), title))
        return True

    user32.EnumWindows(_EnumWindowsProc(callback), 0)
    return found


def _process_name(pid: int) -> str:
    if psutil is None:
        return ""
    try:
        return psutil.Process(pid).name()
    except Exception:
        return ""


def visible_windows(exclude_pids: set[int] | None = None) -> list[dict[str, Any]]:
    """Named, visible top-level windows: pid, hwnd, title, exe, name."""
    exclude = set(exclude_pids or ())
    rows: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for hwnd, pid, title in _enum_windows():
        if pid in exclude or pid == 0:
            continue
        exe = _process_name(pid)
        if not exe:
            continue
        name = exe[:-4] if exe.lower().endswith(".exe") else exe
        key = (pid, title)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"pid": pid, "hwnd": hwnd, "title": title, "exe": exe, "name": name})
    return rows


def foreground_window() -> dict[str, Any] | None:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    title = _window_text(hwnd)
    pid = _window_pid(hwnd)
    if not pid:
        return None
    exe = _process_name(pid)
    name = exe[:-4] if exe.lower().endswith(".exe") else exe
    return {"hwnd": int(hwnd), "pid": pid, "title": title, "exe": exe, "name": name}


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


_EnumMonitorsProc = ctypes.WINFUNCTYPE(
    wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM
)


def displays() -> list[dict[str, Any]]:
    """Monitors, numbered like the Rust client: primary first, then left/top.

    Rects are physical pixels; the client's session.create uses the same
    numbering, so id 2 here is display 2 there.
    """
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return []
    found: list[dict[str, Any]] = []

    def callback(handle, _hdc, _rect, _lparam) -> bool:
        info = _MonitorInfoEx()
        info.cbSize = ctypes.sizeof(_MonitorInfoEx)
        if not user32.GetMonitorInfoW(ctypes.c_void_p(handle), ctypes.byref(info)):
            return True
        rect = info.rcMonitor
        found.append(
            {
                "handle": int(handle),
                "primary": bool(info.dwFlags & 1),
                "left": int(rect.left),
                "top": int(rect.top),
                "right": int(rect.right),
                "bottom": int(rect.bottom),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
                "device": str(info.szDevice),
            }
        )
        return True

    try:
        user32.EnumDisplayMonitors(None, None, _EnumMonitorsProc(callback), 0)
    except Exception:
        return []
    found.sort(key=lambda row: (not row["primary"], row["left"], row["top"]))
    for index, row in enumerate(found, start=1):
        row["id"] = index
        row["label"] = f"Display {index} ({row['width']}x{row['height']})" + (
            " - primary" if row["primary"] else ""
        )
    return found


def display_for_point(x: int, y: int) -> int | None:
    """The display id containing a physical screen point, or None."""
    rows = displays()
    for row in rows:
        if row["left"] <= x < row["right"] and row["top"] <= y < row["bottom"]:
            return int(row["id"])
    return int(rows[0]["id"]) if rows else None


def display_for_window(hwnd: int | None) -> int | None:
    """The display id that a window is on, or None."""
    if not hwnd:
        return None
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        monitor = user32.MonitorFromWindow(wintypes.HWND(int(hwnd)), 2)
    except Exception:
        return None
    for row in displays():
        if row["handle"] == int(monitor):
            return int(row["id"])
    return None


def display_for_cursor() -> int | None:
    """The display id under the real pointer (physical pixels)."""
    try:
        user32 = ctypes.windll.user32
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        monitor = user32.MonitorFromPoint(point, 2)
    except Exception:
        return None
    for row in displays():
        if row["handle"] == int(monitor):
            return int(row["id"])
    return None


def hide_from_capture(hwnd: int) -> bool:
    """Exclude one of our own windows from Windows screen capture, if allowed."""
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


def _send_escape() -> None:
    user32 = ctypes.windll.user32
    vk_escape = 0x1B
    scan = user32.MapVirtualKeyW(vk_escape, 0)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class INPUT(ctypes.Structure):
        class _I(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_byte * 32)]

        _anonymous_ = ("i",)
        _fields_ = [("type", wintypes.DWORD), ("i", _I)]

    def send(flags: int) -> None:
        event = INPUT(type=1)
        event.ki = KEYBDINPUT(wVk=vk_escape, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))

    send(0x0000)
    send(0x0002)


def send_escape_twice() -> None:
    """Trigger Freefall's Esc-twice stop for the running client.

    The client's low-level monitor sees these as user input (they are not
    tagged with its own input tag). A short gap keeps them inside its
    one-second window.
    """
    import time

    _send_escape()
    time.sleep(0.08)
    _send_escape()


def single_instance_mutex(name: str) -> int | None:
    """Return a held mutex handle, or None when another instance already owns it."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ERROR_ALREADY_EXISTS = 183
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


# ---------------------------------------------------------------------- job
_JOB_HANDLE: int | None = None
_JOB_ATTEMPTED = False


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _app_job() -> int | None:
    """One kill-on-close job for every child the tray app starts."""
    global _JOB_HANDLE, _JOB_ATTEMPTED
    if _JOB_ATTEMPTED:
        return _JOB_HANDLE
    _JOB_ATTEMPTED = True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return None
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(handle)
            return None
        _JOB_HANDLE = int(handle)
    except Exception:
        _JOB_HANDLE = None
    return _JOB_HANDLE


def adopt_process(process: Any) -> bool:
    """Put a Popen child in the app job so it dies if this app is killed."""
    job = _app_job()
    raw = getattr(process, "_handle", None)
    if not job or raw is None:
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        return bool(kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(raw))))
    except Exception:
        return False
