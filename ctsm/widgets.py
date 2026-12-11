"""Componentes Qt compartilhados."""
from html import escape

from PySide6.QtCore import QByteArray, QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

CANVAS = "#111316"
PANEL = "#191c20"
TEXT = "#eef0f3"
MUTED = "#a5acb7"
ACCENT = "#a9b8fa"

STYLE = """
QWidget {background:#111316;color:#eef0f3;font-size:13px}
QFrame#sidebar {background:#16181c;border-right:1px solid #282c33}
QFrame#surface {background:#191c20;border-radius:12px}
QFrame#surface QLabel,QFrame#sidebar QLabel {background:transparent}
QFrame#rule {background:#282c33;min-height:1px;max-height:1px}
QLabel#brand {font-size:14px;font-weight:700}
QLabel#title {font-size:27px;font-weight:700}
QLabel#section {font-size:15px;font-weight:650}
QLabel#muted {color:#a5acb7}
QLabel#metric {font-size:19px;font-weight:650}
QFrame#surface QLabel#serverState {
  background:#23272e;border-radius:6px;padding:5px 9px;font-size:12px;font-weight:650}
QPushButton,QComboBox,QLineEdit,QSpinBox,QPlainTextEdit,QTextEdit {
  background:#1d2025;border:1px solid #363b44;border-radius:6px;padding:6px 9px;
  selection-background-color:#424f83;selection-color:#ffffff}
QPushButton {padding:7px 11px;font-weight:600}
QPushButton:hover,QComboBox:hover {background:#272c35;border-color:#525b6b}
QPushButton:pressed {background:#303745}
QPushButton#primary {background:#a9b8fa;border-color:#a9b8fa;color:#171e36}
QPushButton#primary:hover {background:#c1ccff}
QPushButton:disabled,QPushButton#primary:disabled {
  color:#878e99;background:#202329;border-color:#2d3138}
QPushButton#nav {
  background:#16181c;border:1px solid #16181c;color:#b5bdc9;text-align:left;padding:7px 9px}
QPushButton#nav[compact="true"] {text-align:center}
QPushButton#nav:hover {background:#21252c;border-color:#21252c;color:#eef0f3}
QPushButton#nav:checked {background:#272d3c;border-color:#272d3c;color:#e5eaff}
QPushButton:focus,QPushButton#nav:focus,QPushButton#primary:focus,QLineEdit:focus,
QComboBox:focus,QTextEdit:focus,QPlainTextEdit:focus {border-color:#a9b8fa}
QPushButton#primary:focus {border-color:#fff}
QComboBox {padding-right:22px}
QComboBox QAbstractItemView,QMenu {background:#1d2025;border:1px solid #363b44;outline:0}
QMenu::item {padding:6px 22px}
QMenu::item:selected {background:#303a58}
QTabWidget::pane {border:0;border-top:1px solid #30343c}
QTabBar::tab {padding:8px 13px;color:#a5acb7;border-bottom:2px solid #111316}
QTabBar::tab:selected {color:#eef0f3;border-bottom-color:#a9b8fa}
QTabBar::tab:hover {color:#eef0f3;background:#1d2025}
QTableWidget {
  background:#191c20;border:1px solid #2b3038;border-radius:6px;
  alternate-background-color:#1d2025;selection-background-color:#303a58;outline:0}
QTableWidget::item {padding:4px 9px;border-bottom:1px solid #272b32}
QTableWidget::item:focus {border:1px solid #a9b8fa}
QHeaderView::section {background:#22262d;color:#bdc5d0;border:0;padding:8px 9px;text-align:left}
QScrollArea {border:0}
QScrollBar:vertical {background:#16181c;width:10px}
QScrollBar:horizontal {background:#16181c;height:10px}
QScrollBar::handle {background:#4a515e;border-radius:4px;min-height:24px;min-width:24px}
QScrollBar::handle:hover {background:#687183}
QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0}
QScrollBar::add-page,QScrollBar::sub-page {background:#16181c}
QTextEdit#console {background:#121519;padding:10px}
QTextEdit#console,QLineEdit#command,QPlainTextEdit {font-family:monospace}
QStatusBar {background:#16181c;color:#bdc5d0}
QToolTip {background:#272c35;color:#eef0f3;border:1px solid #434b58}
"""

ICONS = {
    "dot": '<circle cx="10" cy="10" r="3" fill="currentColor"/>',
    "brand": '<rect x="2.5" y="3" width="15" height="14" rx="3"/><path d="M6 8h8m-8 4h5m3 0h.1"/>',
    "overview": '<rect x="3" y="3" width="5.5" height="5.5" rx="1"/><rect x="11.5" y="3" width="5.5" height="5.5" rx="1"/><rect x="3" y="11.5" width="5.5" height="5.5" rx="1"/><rect x="11.5" y="11.5" width="5.5" height="5.5" rx="1"/>',
    "terminal": '<rect x="2.5" y="4" width="15" height="12" rx="2"/><path d="m6 8 2 2-2 2m4 0h4"/>',
    "hardware": '<rect x="5" y="5" width="10" height="10" rx="2"/><path d="M8 2.5V5m4-2.5V5M8 15v2.5m4-2.5v2.5M2.5 8H5m-2.5 4H5m10-4h2.5M15 12h2.5"/><rect x="8" y="8" width="4" height="4" rx=".5"/>',
    "players": '<circle cx="8" cy="7" r="2.5"/><path d="M3 16v-1a4 4 0 0 1 4-4h2a4 4 0 0 1 4 4v1m0-11a2.5 2.5 0 0 1 0 5m2 2a3 3 0 0 1 2 3v1"/>',
    "mods": '<path d="m10 2.5 6.5 3.7v7.6L10 17.5l-6.5-3.7V6.2L10 2.5Zm-6.5 3.7L10 10l6.5-3.8M10 10v7.5"/>',
    "worlds": '<circle cx="10" cy="10" r="7.5"/><ellipse cx="10" cy="10" rx="3" ry="7.5"/><path d="M3 10h14"/>',
    "backups": '<rect x="3" y="3.5" width="14" height="4" rx="1"/><path d="M4 7.5v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-8m-8.5 3h5"/>',
    "links": '<path d="m8 12 4-4m-6 2-2 2a3 3 0 0 0 4 4l2-2m0-8 2-2a3 3 0 0 1 4 4l-2 2"/>',
    "settings": '<path d="M3 5h14M3 10h14M3 15h14"/><path d="M7 3v4m6 1v4m-5 1v4" stroke-width="3"/>',
}


def icon(name, color=MUTED, pixels=18):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="none" '
           f'color="{color}" stroke="{color}" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round">'
           f'{ICONS[name]}</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    pixmap = QPixmap(pixels * 2, pixels * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def apply_theme(app):
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in {
        "Window": CANVAS, "WindowText": TEXT, "Base": PANEL, "Text": TEXT,
        "Button": PANEL, "ButtonText": TEXT, "Highlight": "#424f83",
        "HighlightedText": TEXT, "PlaceholderText": MUTED,
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def rule():
    frame = QFrame()
    frame.setObjectName("rule")
    return frame


class Result(QObject):
    finished = Signal(object, object)


class Work(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.result = Result()

    def run(self):
        try:
            value = self.fn()
        except Exception as exc:
            self.result.finished.emit(None, exc)
        else:
            self.result.finished.emit(value, None)


def label(text="", style=None, wrap=False):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(wrap)
    if style:
        item.setObjectName(style)
    return item


def button(text, handler, primary=False):
    item = QPushButton(text)
    if primary:
        item.setObjectName("primary")
    item.clicked.connect(lambda: handler())
    return item


def page(title):
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(26, 20, 26, 18)
    layout.setSpacing(12)
    layout.addWidget(label(title, "title"))
    layout.addWidget(rule())
    return widget, layout


def surface():
    frame = QFrame()
    frame.setObjectName("surface")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 11, 14, 11)
    layout.setSpacing(6)
    return frame, layout


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    widget.horizontalHeader().setStretchLastSection(True)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(32)
    widget.setShowGrid(False)
    widget.setAlternatingRowColors(True)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    return widget


def fill(widget, rows):
    current = widget.currentRow()
    widget.setUpdatesEnabled(False)
    try:
        widget.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                widget.setItem(row, col, item)
        if 0 <= current < len(rows):
            widget.selectRow(current)
    finally:
        widget.setUpdatesEnabled(True)


def formatted(line):
    color = "#f2a5ad" if any(mark in line for mark in ("ERROR]", "Exception", "\tat ")) else (
        "#eac187" if "WARN]" in line else "#b8c5ff" if "]: <" in line else "#d5dae2")
    return f'<span style="color:{color};font-family:monospace;white-space:pre">{escape(line)}</span>'


def size(number):
    if number is None:
        return "Indisponível"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if number < 1024 or unit == "TiB":
            return f"{number:.1f} {unit}"
        number /= 1024
