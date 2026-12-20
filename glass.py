"""A light Qt palette and translucent surfaces drawn over the board backdrop."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPalette, QPen, QRadialGradient
from PySide6.QtWidgets import QComboBox, QDialog, QFrame, QGraphicsDropShadowEffect, QWidget

STYLE = """
QWidget { color: #172f49; font-size: 13px; }
QLabel { background: transparent; color: #172f49; }
QLabel#brand { font-size: 17px; font-weight: 750; color: #132d48; }
QLabel#pageTitle { font-size: 30px; font-weight: 750; color: #112c47; }
QLabel#columnTitle { font-size: 15px; font-weight: 700; }
QLabel#muted { color: #3a526a; }
QLabel#fieldTitle { font-size: 15px; font-weight: 700; }
QLineEdit#cardTitle { font-size: 27px; font-weight: 740; background: transparent; padding-left: 0; border: 1px solid transparent; }
QLineEdit#cardTitle:focus { background: rgba(255,255,255,166); border-color: #9cbed8; }
QFrame#materials { background: rgba(248,252,255,187); border: 1px dashed #85aecb; border-radius: 12px; }
QFrame#materials QListWidget { background: rgba(250,253,255,200); border-radius: 7px; }
QFrame#materials QListWidget::item { padding: 4px; }
QFrame#materials QListWidget::item:selected { background: #d3ecff; color: #172f49; }

QLabel#count { color: #274c66; background: rgba(224, 242, 255, 215); border: 1px solid rgba(255,255,255,205); border-radius: 10px; padding: 2px 6px; }
QLabel#state { color: #294661; padding: 4px 0; }
QLabel#zoomValue { color: #173a56; font-weight: 650; }
QFrame#top, QFrame#status, QFrame#zoom {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,218), stop:1 rgba(240,250,255,149));
    border: 1px solid rgba(255,255,255,238); border-radius: 16px;
}
QFrame#column {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(239,249,255,163), stop:1 rgba(242,248,255,191));
    border: 1px solid rgba(255,255,255,230); border-radius: 21px;
}
QListWidget { background: transparent; outline: none; border: none; }
QListWidget[draggingOver="true"] { background: rgba(170,215,253,155); border-radius: 14px; }
QPushButton, QToolButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,250), stop:1 rgba(232,246,255,205));
    border: 1px solid #aac3d9; border-top-color: #ffffff; border-radius: 11px;
    color: #16344d; padding: 7px 12px; min-height: 20px;
}
QToolButton { padding: 6px; }
QToolButton#zoomButton { border-radius: 9px; padding: 2px 8px; min-width: 13px; font-size: 15px; }
QPushButton:hover, QToolButton:hover { background: #e2f2ff; border-color: #76a3c7; }
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {
    border: 1px solid #2876b5;
}
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #276aab, stop:1 #154d85);
    color: #ffffff; border-color: #174e85; border-top-color: #4990c9; font-weight: 700;
}
QPushButton#primary:hover { background: #164b80; }
QPushButton:disabled, QToolButton:disabled { color: #51677a; background: #e9f1f8; }
QLineEdit, QComboBox, QPlainTextEdit, QTextBrowser {
    color: #122e49; background: #fbfdff; padding: 7px;
    border: 1px solid #adc7dc; border-radius: 10px;
    selection-background-color: #c3e3fb; selection-color: #112b44;
}
QComboBox { padding-right: 28px; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: top right; border: none; width: 25px; }
QComboBox QAbstractItemView, QMenu { background: #f7fbff; color: #16344d; selection-background-color: #d3ecff; selection-color: #102d45; }
QScrollArea { border: none; background: transparent; }
QScrollArea#boardScroll > QWidget > QWidget#boardContent,
QScrollArea#formScroll > QWidget > QWidget#formContent { background: transparent; }
QProgressBar { background: #d9e8f4; border: none; border-radius: 3px; min-height: 6px; max-height: 6px; }
QProgressBar::chunk { background: #24679e; border-radius: 3px; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 0; }
QScrollBar:horizontal { height: 8px; background: transparent; margin: 0; }
QScrollBar::handle { background: #9ab6cf; border-radius: 4px; min-height: 26px; min-width: 26px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QTabWidget::pane { background: rgba(252,254,255,125); border: 1px solid #bfd4e7; border-radius: 10px; }
QTabBar::tab { background: #e9f3fb; border: 1px solid #c1d5e5; border-radius: 9px; margin-right: 4px; padding: 8px 13px; }
QTabBar::tab:selected { background: #fafdff; color: #123759; border-color: #7facce; font-weight: 650; }
QPushButton[tutorialHighlight="true"], QPushButton#primary[tutorialHighlight="true"],
QToolButton[tutorialHighlight="true"], QLineEdit[tutorialHighlight="true"],
QLineEdit#cardTitle[tutorialHighlight="true"], QPlainTextEdit[tutorialHighlight="true"],
QComboBox[tutorialHighlight="true"], QFrame#column[tutorialHighlight="true"] {
    border: 2px solid #00bfff;
}
"""


def install_theme(app):
    app.setStyle("Fusion")
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in (
        (roles.Window, "#e5f0fa"),
        (roles.WindowText, "#172f49"),
        (roles.Base, "#fbfdff"),
        (roles.AlternateBase, "#eef6fd"),
        (roles.Text, "#172f49"),
        (roles.Button, "#eef7ff"),
        (roles.ButtonText, "#172f49"),
        (roles.PlaceholderText, "#526b81"),
        (roles.Highlight, "#c3e3fb"),
        (roles.HighlightedText, "#102e49"),
        (roles.ToolTipBase, "#f7fbff"),
        (roles.ToolTipText, "#172f49"),
        (roles.Link, "#15578c"),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def set_neon(widget, enabled):
    """Temporary tutorial highlight, independent of a user's appearance settings."""
    enabled = bool(enabled)
    if bool(widget.property("tutorialHighlight")) == enabled:
        return
    widget.setProperty("tutorialHighlight", enabled)
    if enabled and not isinstance(widget, NeonFrame):
        glow = QGraphicsDropShadowEffect(widget)
        glow.setColor(QColor(0, 191, 255, 205))
        glow.setBlurRadius(18)
        glow.setOffset(0, 0)
        widget.setGraphicsEffect(glow)
    elif not enabled:
        widget.setGraphicsEffect(None)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def neon_ring(painter, rect, radius):
    """Paint the same cyan border for delegate-painted cards and menu actions."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for width, alpha in ((8, 35), (5, 100), (2.5, 255)):
        painter.setPen(QPen(QColor(0, 191, 255, alpha), width))
        painter.drawRoundedRect(rect, radius, radius)
    painter.restore()


class NeonFrame(QFrame):
    """Glow on the border of a translucent frame without tinting its interior."""
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.property("tutorialHighlight"):
            painter = QPainter(self)
            neon_ring(painter, QRectF(self.rect()).adjusted(3, 3, -3, -3), 19)


def backdrop(painter, rect):
    width, height = rect.width(), rect.height()
    gradient = QLinearGradient(0, 0, width, height)
    gradient.setColorAt(0, QColor("#e6f4ff"))
    gradient.setColorAt(.46, QColor("#b4d7f0"))
    gradient.setColorAt(1, QColor("#dbddfa"))
    painter.fillRect(rect, gradient)
    radius = max(width, height)
    for x, y, size, color in ((.09, .12, .48, "#d4fff0"), (.78, .09, .43, "#f6f1ff"),
                                (.52, 1.06, .48, "#f0fbff"), (.98, .78, .36, "#c4bdee")):
        glow = QRadialGradient(QPointF(width * x, height * y), radius * size)
        hue = QColor(color)
        glow.setColorAt(0, hue)
        hue.setAlpha(0)
        glow.setColorAt(1, hue)
        painter.fillRect(rect, glow)


class Canvas(QWidget):
    def paintEvent(self, event):
        painter = QPainter(self)
        backdrop(painter, self.rect())


class GlassDialog(QDialog):
    def paintEvent(self, event):
        painter = QPainter(self)
        backdrop(painter, self.rect())


class GlassComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#3a5b74"), 1.5))
        x = self.width() - 15
        y = self.height() / 2
        painter.drawLine(QPointF(x - 4, y - 2), QPointF(x, y + 2))
        painter.drawLine(QPointF(x, y + 2), QPointF(x + 4, y - 2))
