"""Where the app keeps its files and where the installed Freefall lives."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def user_home() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def freefall_dir() -> Path:
    """Freefall's per-user data folder (matches the Python brain)."""
    path = user_home() / ".freefall"
    path.mkdir(parents=True, exist_ok=True)
    return path


CONFIG_NAME = "windows-gui.json"
HISTORY_NAME = "windows-gui-history.json"
LOG_NAME = "windows-gui.log"


def config_path() -> Path:
    return freefall_dir() / CONFIG_NAME


def history_path() -> Path:
    return freefall_dir() / HISTORY_NAME


def log_path() -> Path:
    return freefall_dir() / LOG_NAME


def resource_dir() -> Path:
    """The bundled resources folder, both from a checkout and a PyInstaller app."""
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        candidate = Path(bundled) / "freefall_gui" / "resources"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "resources"


def resource(name: str) -> Path:
    return resource_dir() / name


def find_freefall_home() -> Path | None:
    """The installed Freefall folder that contains bin/ and brain/."""
    candidates: list[Path] = []
    env = os.environ.get("FREEFALL_HOME")
    if env:
        candidates.append(Path(env))
    # A packaged GUI installed as <Freefall>/gui/Freefall.exe sits one level down.
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent.parent)
        candidates.append(Path(sys.executable).resolve().parent)
    program_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    candidates.append(Path(program_files) / "Freefall")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Freefall")
    for candidate in candidates:
        try:
            if (candidate / "bin" / "freefall-windows.exe").is_file() and (
                candidate / "brain" / "python" / "python.exe"
            ).is_file():
                return candidate
        except OSError:
            continue
    return None
