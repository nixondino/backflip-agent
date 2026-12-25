"""The colours and small parts that the new window is made of."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton

BG, SIDE, PANEL, LINE = "#15171c", "#1a1d23", "#20242c", "#2c313b"
TEXT, MUTED = "#f2f4f8", "#9aa3b2"
ACCENT, DANGER, GOOD, WARN = "#5b8cff", "#e5484d", "#3fb77f", "#e0a43a"

STYLE = f"""
* {{ font-family: "Segoe UI", "Nirmala UI", "Noto Sans"; font-size: 10pt; }}
QWidget {{ color: {TEXT}; }}
QMainWindow, #middle, #question {{ background: {BG}; }}
#side, #task {{ background: {SIDE}; }}
QLabel {{ background: transparent; }}
#title {{ font-size: 15pt; font-weight: 600; }}
#heading {{ font-size: 11pt; font-weight: 600; }}
#muted {{ color: {MUTED}; font-size: 9pt; }}
QPushButton {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 7px 13px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5d6573; }}
QPushButton::menu-indicator {{ width: 0; }}
QPushButton[look="main"] {{ background: {ACCENT}; border-color: {ACCENT}; font-weight: 600; }}
QPushButton[look="danger"] {{ background: {DANGER}; border-color: {DANGER}; font-weight: 600; }}
QPushButton[look="danger"]:disabled {{ background: {PANEL}; border-color: {LINE}; }}
QLineEdit {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 9px 12px; selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QTreeWidget {{ background: transparent; border: none; outline: none; show-decoration-selected: 0; }}
QTreeWidget::branch:selected {{ background: transparent; }}
QTreeWidget::item {{ padding: 6px 4px; border-radius: 6px; }}
QTreeWidget::item:hover {{ background: {PANEL}; }}
QTreeWidget::item:selected {{ background: {LINE}; color: {TEXT}; }}
QScrollArea, #inside {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 9px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QMenu {{ background: {PANEL}; border: 1px solid {LINE}; padding: 5px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 5px; }}
QMenu::item:selected {{ background: {LINE}; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; }}
"""


def button(text, on_click=None, look="", tip=""):
    made = QPushButton(text)
    made.setProperty("look", look)
    made.setCursor(Qt.PointingHandCursor)
    made.setToolTip(tip)
    if on_click:
        made.clicked.connect(lambda: on_click())
    return made


def set_look(made, look):
    made.setProperty("look", look)
    made.style().unpolish(made)
    made.style().polish(made)


def label(text="", name="", wrap=False):
    """Plain text only, so that nothing from a web page or a chat is shown as formatting."""
    made = QLabel(text)
    made.setTextFormat(Qt.PlainText)
    made.setObjectName(name)
    made.setWordWrap(wrap)
    return made
