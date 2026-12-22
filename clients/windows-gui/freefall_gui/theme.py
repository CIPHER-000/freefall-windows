"""Colours, fonts and the stylesheet shared by the popover and dialogs."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


class Palette:
    ink = "#171717"
    ink2 = "#5f6368"
    ink3 = "#9aa0a6"
    surface = "#ffffff"
    sunken = "#f4f4f5"
    field = "#f3f4f6"
    hairline = "#e6e6e8"
    accent = "#ff5a36"
    accent_dark = "#e54825"
    accent_soft = "#fff1ec"
    green = "#22a861"
    amber = "#f59e0b"
    amber_dark = "#b45309"
    red = "#e5484d"
    blue = "#3b82f6"
    white = "#ffffff"


def ui_font(size: float = 10.0, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    for family in ("Segoe UI Variable Text", "Segoe UI", "Arial"):
        font = QFont(family, -1)
        font.setPointSizeF(size)
        font.setWeight(weight)
        if font.exactMatch() or family == "Arial":
            return font
    font = QFont("Segoe UI")
    font.setPointSizeF(size)
    font.setWeight(weight)
    return font


def mono_font(size: float = 9.0) -> QFont:
    for family in ("Cascadia Mono", "Consolas", "Courier New"):
        font = QFont(family)
        font.setPointSizeF(size)
        if font.exactMatch() or family == "Courier New":
            return font
    return QFont("Consolas", int(size))


STYLESHEET = f"""
QWidget {{
    color: {Palette.ink};
    font-size: 10pt;
}}
QDialog {{
    background: {Palette.surface};
}}
QDialog#SettingsDialog {{
    background: #f6f7f9;
}}
QWidget#SettingsPage {{
    background: #f6f7f9;
}}
QScrollArea#SettingsScroll {{
    background: #f6f7f9;
    border: none;
}}
QScrollArea#SettingsScroll > QWidget > QWidget {{
    background: #f6f7f9;
}}
QFrame#SettingsCard {{
    background: {Palette.white};
    border: 1px solid #e4e7ec;
    border-radius: 14px;
}}
QDialog#SettingsDialog QLabel#Title {{
    color: #101828;
    font-size: 16pt;
    font-weight: 700;
}}
QDialog#SettingsDialog QLabel#Subtitle {{
    color: {Palette.ink2};
    font-size: 9.5pt;
}}
QLabel#CardSection {{
    color: #667085;
    font-size: 8.5pt;
    font-weight: 700;
    padding-top: 2px;
    padding-bottom: 2px;
}}
QFrame#SettingsFooter {{
    border-top: 1px solid #e4e7ec;
    padding-top: 12px;
}}
QDialog#SettingsDialog QLineEdit, QDialog#SettingsDialog QComboBox,
QDialog#SettingsDialog QSpinBox {{
    background: {Palette.white};
    border: 1px solid #dfe3e9;
    border-radius: 10px;
    padding: 7px 10px;
}}
QDialog#SettingsDialog QLineEdit:focus, QDialog#SettingsDialog QComboBox:focus,
QDialog#SettingsDialog QSpinBox:focus {{
    border: 1px solid {Palette.accent};
}}
QLabel#Title {{
    font-size: 15pt;
    font-weight: 600;
}}
QLabel#Subtitle, QLabel#Muted {{
    color: {Palette.ink2};
}}
QLabel#Hint {{
    color: {Palette.ink2};
    font-size: 8.5pt;
}}
QLabel#Section {{
    color: {Palette.ink2};
    font-size: 9pt;
    font-weight: 600;
    padding-top: 6px;
}}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {{
    background: {Palette.field};
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 7px 10px;
    selection-background-color: {Palette.accent};
    selection-color: {Palette.white};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {Palette.accent};
    background: {Palette.white};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background: {Palette.white};
    border: 1px solid {Palette.hairline};
    selection-background-color: {Palette.accent_soft};
    selection-color: {Palette.ink};
    outline: none;
}}
QPushButton {{
    background: {Palette.sunken};
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 7px 12px;
}}
QPushButton:hover {{
    background: #ececee;
}}
QPushButton:pressed {{
    background: #e2e2e5;
}}
QPushButton:disabled {{
    color: {Palette.ink3};
    background: #f7f7f8;
}}
QPushButton#Primary {{
    background: {Palette.accent};
    color: {Palette.white};
    font-weight: 600;
}}
QDialog#SettingsDialog QPushButton#Primary {{
    min-width: 84px;
    min-height: 34px;
    padding: 8px 16px;
}}
QDialog#SettingsDialog QPushButton#Secondary {{
    background: {Palette.white};
    border: 1px solid #dfe3e9;
    color: #344054;
    min-width: 84px;
    min-height: 34px;
    padding: 8px 16px;
}}
QDialog#SettingsDialog QPushButton#Secondary:hover {{
    background: #f3f4f6;
}}
QPushButton#Primary:hover {{
    background: {Palette.accent_dark};
}}
QPushButton#Primary:disabled {{
    background: #f5b7a7;
    color: {Palette.white};
}}
QPushButton#Link {{
    background: transparent;
    border: none;
    padding: 3px 4px;
    color: {Palette.accent_dark};
}}
QPushButton#Link:hover {{
    text-decoration: underline;
    background: transparent;
}}
QPushButton#Icon {{
    background: transparent;
    border: none;
    border-radius: 14px;
    padding: 0;
}}
QPushButton#Icon:hover {{
    background: {Palette.sunken};
}}
QPushButton#LiveButton {{
    background: transparent;
    border: 1px solid {Palette.hairline};
    border-radius: 12px;
    padding: 3px 9px;
    color: {Palette.ink2};
    font-size: 8.5pt;
    font-weight: 600;
}}
QPushButton#LiveButton:hover {{
    background: {Palette.sunken};
}}
QPushButton#LiveButton:checked {{
    background: {Palette.accent};
    border-color: {Palette.accent};
    color: {Palette.white};
}}
QPushButton#Stop {{
    background: {Palette.white};
    border: 1px solid {Palette.hairline};
    border-radius: 14px;
    padding: 4px 10px;
    color: {Palette.ink};
}}
QPushButton#Stop:hover {{
    border-color: {Palette.red};
    color: {Palette.red};
}}
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid #c4c4c8;
    background: {Palette.white};
}}
QCheckBox::indicator:checked {{
    background: {Palette.accent};
    border-color: {Palette.accent};
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #d6d6da;
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QListWidget {{
    background: transparent;
    border: none;
    outline: none;
}}
QListWidget::item {{
    border-radius: 9px;
    padding: 8px 9px;
    color: {Palette.ink2};
}}
QListWidget::item:selected {{
    background: {Palette.sunken};
    color: {Palette.ink};
}}
QListWidget::item:hover {{
    background: {Palette.sunken};
}}
QToolTip {{
    background: {Palette.ink};
    color: {Palette.white};
    border: none;
    padding: 4px 6px;
}}
QMenu {{
    background: {Palette.surface};
    border: 1px solid {Palette.hairline};
    border-radius: 8px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 18px 6px 12px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background: {Palette.sunken};
}}
QMenu::separator {{
    height: 1px;
    background: {Palette.hairline};
    margin: 4px 6px;
}}
QFrame#Card {{
    background: {Palette.surface};
    border: 1px solid {Palette.hairline};
    border-radius: 18px;
}}
QLabel#PopTitle {{
    font-size: 13pt;
    font-weight: 600;
}}
QFrame#AskField {{
    background: {Palette.field};
    border: 1px solid transparent;
    border-radius: 14px;
}}
QFrame#AskField[focused="true"] {{
    border: 1px solid {Palette.accent};
    background: {Palette.white};
}}
QLineEdit#AskInput {{
    background: transparent;
    border: none;
    padding: 0px;
    font-size: 10.5pt;
}}
QLineEdit#AskInput:disabled {{
    color: {Palette.ink3};
}}
QLabel#Keycap {{
    background: {Palette.white};
    border: 1px solid {Palette.hairline};
    border-radius: 7px;
    padding: 3px 7px;
    color: {Palette.ink2};
    font-size: 8.5pt;
}}
QPushButton#MicButton {{
    background: {Palette.accent_soft};
    color: {Palette.accent};
    border-radius: 15px;
    border: none;
    padding: 0;
}}
QPushButton#MicButton:hover {{
    background: #ffe6dc;
}}
QPushButton#MicButton[recording="true"] {{
    background: {Palette.accent};
    color: {Palette.white};
}}
QPushButton#MicButton[recording="true"]:hover {{
    background: {Palette.accent_dark};
}}
QFrame#Segmented {{
    background: {Palette.field};
    border-radius: 11px;
}}
QPushButton[segment="true"] {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 6px 10px;
    color: {Palette.ink2};
}}
QPushButton[segment="true"]:hover {{
    color: {Palette.ink};
    background: rgba(255, 255, 255, 0.5);
}}
QPushButton[segment="true"]:checked {{
    background: {Palette.white};
    color: {Palette.ink};
    border: 1px solid {Palette.hairline};
    font-weight: 600;
}}
QPushButton[segment="true"]:disabled {{
    color: {Palette.ink3};
    background: transparent;
}}
QFrame#Banner {{
    background: #fff8ea;
    border: 1px solid #f0d9aa;
    border-radius: 11px;
}}
QFrame#TaskCard {{
    background: {Palette.sunken};
    border-radius: 14px;
}}
QFrame#ConfirmCard {{
    background: #fff7e8;
    border: 1px solid #f0d9aa;
    border-radius: 14px;
}}
QLabel#TaskTitle {{
    font-weight: 600;
    font-size: 10.5pt;
}}
QPushButton#BannerLink {{
    background: transparent;
    border: none;
    color: {Palette.accent_dark};
    font-weight: 600;
    padding: 2px 4px;
}}
QFrame#Divider {{
    background: {Palette.hairline};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QLabel#StepDone {{
    color: {Palette.ink2};
}}
QLabel#StepFail {{
    color: {Palette.red};
}}
QPushButton#RecentItem {{
    background: transparent;
    border: none;
    text-align: left;
    padding: 4px 4px;
    color: {Palette.ink2};
}}
QPushButton#RecentItem:hover {{
    color: {Palette.ink};
    background: {Palette.sunken};
}}
QProgressBar {{
    border: none;
    background: {Palette.sunken};
    border-radius: 3px;
    height: 4px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: {Palette.accent};
    border-radius: 3px;
}}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setFont(ui_font(10))
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(Palette.surface))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(Palette.ink))
    palette.setColor(QPalette.ColorRole.Base, QColor(Palette.white))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(Palette.sunken))
    palette.setColor(QPalette.ColorRole.Text, QColor(Palette.ink))
    palette.setColor(QPalette.ColorRole.Button, QColor(Palette.surface))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(Palette.ink))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(Palette.ink))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(Palette.white))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(Palette.accent))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(Palette.white))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(Palette.ink3))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)


def color(name: str) -> QColor:
    return QColor(name)
