# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Freefall Windows tray app (one-folder build)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules


HERE = Path(SPECPATH).resolve()
DATAS = [
    (str(HERE / "freefall_gui" / "resources"), "freefall_gui/resources"),
]
DATAS += collect_data_files("certifi")

a = Analysis(
    [str(HERE / "launcher.py")],
    pathex=[str(HERE)],
    binaries=[],
    datas=DATAS,
    hiddenimports=collect_submodules("keyboard") + ["_sounddevice_data"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pandas"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Freefall",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(HERE / "freefall_gui" / "resources" / "freefall.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Freefall",
)
