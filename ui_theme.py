"""The desktop controls share two neutral surfaces and one active colour.

Game markers and the transparent HUD have their own map legend in ink.py.
"""
from string import Template

BASE = "#17191c"
CONTROL = "#292c30"
TEXT = "#f1f3f5"
MUTED = "#b4bac2"
ACCENT = "#7addb8"


STYLE = Template("""
QWidget {
    background: $base; color: $text; font-family: 'Microsoft JhengHei UI'; font-size: 14px;
    selection-background-color: $accent; selection-color: $base;
}
QLabel { background: transparent; }
QLabel#status { font-size: 16px; font-weight: 600; }
QLabel#hint { color: $muted; font-size: 13px; }
QLabel#heading { font-size: 19px; font-weight: 600; }
QLabel#section, QLabel#counter { font-weight: 600; }
QLabel#keys { font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; }
QLabel#updateInfo { font-size: 13px; font-weight: 600; }

QPushButton {
    background: $control; color: $text; border: 1px solid transparent;
    padding: 5px 12px; border-radius: 6px; font-weight: 600;
}
QPushButton:hover { border-color: $muted; }
QPushButton:focus { border-color: $accent; }
QPushButton:pressed { background: $base; border-color: $muted; }
QPushButton:disabled { background: $base; border-color: $control; color: $muted; }
QPushButton#primary { background: $accent; color: $base; }
QPushButton#primary:hover, QPushButton#primary:focus { border-color: $text; }
QPushButton#primary:pressed { background: $text; }
QPushButton#primary:disabled { background: $control; color: $muted; border-color: transparent; }
QPushButton#icon { padding: 0; background: transparent; }
QPushButton#icon:hover { background: $control; border-color: transparent; }
QPushButton#tab {
    background: transparent; color: $muted; border: none; border-radius: 0;
    border-bottom: 2px solid $control; padding: 4px 8px; font-size: 15px;
}
QPushButton#tab:hover, QPushButton#tab:focus { background: $control; color: $text; }
QPushButton#tab:checked { color: $text; border-bottom-color: $accent; }
QPushButton#layer, QPushButton#resume, QPushButton#picker { padding: 2px 5px; }
QPushButton#resetLayer { padding: 1px; margin: 5px 3px; font-size: 12px; border-radius: 4px; }
QPushButton#resetLayer:disabled { background: transparent; border-color: transparent; color: $muted; font-weight: normal; }
QPushButton#layer { color: $muted; }
QPushButton#layer:checked { color: $text; }
QPushButton#layer:focus, QPushButton#picker:focus, QPushButton#resume:focus { border-color: $accent; }

QLineEdit {
    background: $control; border-radius: 6px; padding: 7px 11px; border: 1px solid transparent;
}
QLineEdit:focus { border-color: $accent; }
QTreeWidget {
    background: $base; border: none; border-top: 1px solid $control;
    border-bottom: 1px solid $control; padding: 3px 0; outline: 0;
}
QTreeWidget::item { height: 36px; padding: 1px 5px; }
QTreeWidget::item:hover, QTreeWidget::item:selected { background: $control; }
QTreeWidget::indicator { width: 16px; height: 16px; }
QTreeWidget::indicator:unchecked { background: $base; border: 1px solid $muted; border-radius: 4px; }
QWidget#filterRows QLabel { font-size: 12px; color: $muted; }
QWidget#filterRows QPushButton { padding: 0; font-size: 12px; min-width: 0; border-radius: 5px; }
QWidget#filterRows QPushButton:checked { background: $accent; color: $base; }
QWidget#filterRows QPushButton:checked:focus { border-color: $text; }

QFrame#rule { background: $control; min-height: 1px; max-height: 1px; border: none; }
QWidget#updates { border-bottom: 1px solid $control; }
QToolTip { color: $text; background: $control; border: 1px solid $muted; padding: 6px; font-size: 13px; }
QProgressBar { background: $control; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }
QProgressBar::chunk { background: $accent; border-radius: 2px; }
QSlider::groove:horizontal { background: $control; height: 4px; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal { width: 16px; margin: -6px 0; border-radius: 8px; background: $accent; }
QSlider::handle:horizontal:focus { border: 1px solid $text; }
QMenu { padding: 5px; border: 1px solid $control; background: $base; }
QMenu::item { padding: 7px 15px; border-radius: 4px; }
QMenu::item:selected { background: $control; }
QScrollArea { border: none; }
QScrollBar:vertical { width: 7px; background: $base; }
QScrollBar::handle:vertical { min-height: 26px; border-radius: 3px; background: $muted; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
""").substitute(base=BASE, control=CONTROL, text=TEXT, muted=MUTED, accent=ACCENT)
