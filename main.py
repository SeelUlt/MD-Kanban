"""MD Kanban desktop app."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from PySide6.QtCore import QByteArray, QMimeData, QPoint, QPointF, QRectF, QSettings, QSize, Qt, QStandardPaths, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QDrag, QFont, QIcon, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QStyledItemDelegate, QStyle, QTabWidget, QTextBrowser, QToolButton,
    QVBoxLayout, QWidget, QToolTip,
)

from adapter_registry import DEFAULT, select_adapter
from vault_adapter import ChangeSet, STATUSES, timeline_label
from vault_transaction import execute
from vault_fs import digest
from tag_values import RESERVED, color_key, default_tag_color, first_color_tag, split_tags, tag_key, unique_tags, valid_tag
from tag_widgets import TagPicker
import base_setup
import materials
from git_sync import GitError, dirty_paths, run_sync, git, git_author, validate_git_author, configure_git_author
from glass import Canvas, GlassComboBox, GlassDialog, NeonFrame, install_theme, neon_ring, set_neon

TITLES = {"todo": "К выполнению", "doing": "В работе", "done": "Готово"}
COLORS = {"todo": "#8672ca", "doing": "#c18a32", "done": "#418e70"}
ROLE = Qt.ItemDataRole.UserRole
CARD_MIME = "application/x-md-kanban-card"
ZOOM_LEVELS = tuple(range(70, 161, 10))
DEFAULT_SECTION_COLOR = "#7da6c9"


def caption(text, name=""):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def glyph(name):
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#285779"), 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "disk":
        painter.drawRoundedRect(QRectF(4, 4, 16, 16), 2.4, 2.4)
        painter.drawRect(QRectF(8, 4, 8, 5))
        painter.drawRoundedRect(QRectF(7, 13, 10, 7), 1.0, 1.0)
    elif name == "cloud":
        path = QPainterPath()
        path.moveTo(6, 18)
        path.cubicTo(0, 18, 2, 9.5, 7, 11)
        path.cubicTo(7, 4, 17, 3.5, 18, 11)
        path.cubicTo(24, 10, 24, 18, 18, 18)
        painter.drawPath(path)
        painter.drawLine(12, 20, 12, 12)
        painter.drawLine(9, 15, 12, 12)
        painter.drawLine(12, 12, 15, 15)
    elif name == "archive":
        painter.drawRoundedRect(QRectF(5.5, 7.5, 13, 12.5), 2, 2)
        painter.drawRoundedRect(QRectF(3.5, 4, 17, 4), 1.4, 1.4)
        painter.drawLine(10, 12, 14, 12)
    else:
        for index, position in enumerate((8, 16, 10)):
            y = 6 + 6 * index
            painter.drawLine(4, y, position - 2, y)
            painter.drawLine(position + 2, y, 20, y)
            painter.drawEllipse(QRectF(position - 2, y - 2, 4, 4))
    painter.end()
    return QIcon(pixmap)


class CardDelegate(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view

    def scaled(self, value):
        return max(1, round(value * self.view.zoom / 100))

    def sizeHint(self, option, index):
        card = index.data(ROLE)
        height = 100 if card and (self.view.card_tags(card) or card.deadline) else 78
        return QSize(self.scaled(200), self.scaled(height))

    def paint(self, painter, option, index):
        card = index.data(ROLE)
        scale = self.scaled
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(3, 3, -3, -6)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        tags = self.view.card_tags(card)
        rim = QColor(self.view.tag_color(first_color_tag(tags), card))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(48, 83, 117, 18))
        painter.drawRoundedRect(rect.translated(0, 2), scale(15), scale(15))
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0, QColor(255, 255, 255, 250))
        fill.setColorAt(1, QColor("#eaf5fe" if selected or hovered else "#f2f8ff"))
        painter.setBrush(fill)
        thickness = (3.0 if selected else 1.25) * self.view.zoom / 100
        painter.setPen(QPen(rim, thickness))
        painter.drawRoundedRect(rect, scale(15), scale(15))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 206), 1))
        painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), scale(13), scale(13))

        text_x = int(rect.left()) + scale(13)
        usable = max(10, int(rect.width()) - scale(27))
        painter.setPen(QColor("#14314b"))
        font = QFont(option.font)
        font.setPixelSize(scale(14))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        available = max(10, usable - scale(49))
        first = metrics.elidedText(card.title, Qt.TextElideMode.ElideRight, available)
        rows = [first]
        if first != card.title and " " in card.title:
            words = card.title.split()
            first_row = words.pop(0)
            while words and metrics.horizontalAdvance(first_row + " " + words[0]) <= available:
                first_row += " " + words.pop(0)
            rows = [metrics.elidedText(first_row, Qt.TextElideMode.ElideRight, available),
                    metrics.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, available)]
        baseline = int(rect.top()) + scale(24)
        for line in rows:
            painter.drawText(text_x, baseline, line)
            baseline += scale(18)
        painter.setPen(QColor("#476784"))
        arrow = self.view.arrow_rect(option.rect)
        painter.setBrush(QColor("#e2f0fc") if hovered else QColor("#edf5fb"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(arrow, scale(8), scale(8))
        painter.setPen(QPen(QColor("#345b7a"), 1.6))
        center = arrow.center()
        painter.drawLine(center + QPointF(-scale(2), -scale(4)), center + QPointF(scale(2), 0))
        painter.drawLine(center + QPointF(scale(2), 0), center + QPointF(-scale(2), scale(4)))
        menu = self.view.menu_rect(option.rect)
        painter.setBrush(QColor("#e2f0fc") if hovered else QColor("#edf5fb"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(menu, scale(8), scale(8))
        painter.setBrush(QColor("#345b7a"))
        for offset in (-4, 0, 4):
            painter.drawEllipse(menu.center() + QPointF(offset * self.view.zoom / 100, 0),
                                self.view.zoom / 100, self.view.zoom / 100)
        font.setPixelSize(scale(12))
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        tag_y = int(rect.bottom()) - scale(43 if card.deadline else 29)
        offset = 0
        for position, name in enumerate(tags):
            room = usable - offset
            if room < scale(28):
                break
            cap = min(room, scale(125)) if position < len(tags)-1 else room
            label = metrics.elidedText(name, Qt.TextElideMode.ElideRight, max(1, cap-scale(14)))
            width = metrics.horizontalAdvance(label) + scale(14)
            bubble = QRectF(text_x+offset, tag_y, width, scale(20))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self.view.tag_color(name, card)).lighter(158))
            painter.drawRoundedRect(bubble, scale(8), scale(8))
            painter.setPen(QColor("#172f49"))
            painter.drawText(text_x + offset + scale(7), tag_y + scale(14), label)
            offset += width + scale(5)
        if card.deadline:
            painter.setPen(QColor("#34536c"))
            date = metrics.elidedText("Срок · " + card.deadline, Qt.TextElideMode.ElideRight, usable)
            painter.drawText(text_x, int(rect.bottom()) - scale(9), date)
        if self.view.tutorial_path == card.path:
            if self.view.tutorial_menu:
                neon_ring(painter, menu.adjusted(-1, -1, 1, 1), scale(8))
            else:
                neon_ring(painter, rect.adjusted(1, 1, -1, -1), scale(15))
        painter.restore()


class TutorialMenu(QMenu):
    def __init__(self, parent):
        super().__init__(parent)
        self.highlighted_action = None

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.highlighted_action:
            painter = QPainter(self)
            rect = QRectF(self.actionGeometry(self.highlighted_action)).adjusted(4, 3, -4, -3)
            neon_ring(painter, rect, 7)


class ColumnList(QListWidget):
    dropped = Signal(str, str, int)
    opened = Signal(object)
    menuRequested = Signal(QPoint)
    zoomRequested = Signal(int)

    def __init__(self, status):
        super().__init__()
        self.status = status
        self.zoom = 100
        self.section_colors = {}
        self.card_tags = lambda card: split_tags(card.tag)
        self.tag_color = lambda tag,card: default_tag_color(tag)
        self.tutorial_path = None
        self.tutorial_menu = False
        self.pressed_action = None
        self.drop_pointer = None
        self.insertion_row = None
        self.scroll_timer = QTimer(self)
        self.scroll_timer.setInterval(45)
        self.scroll_timer.timeout.connect(self.scroll_during_drag)
        self.setItemDelegate(CardDelegate(self))
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setAccessibleName(TITLES[status])

    def arrow_rect(self, rect):
        zoom = self.zoom / 100
        size = round(23 * zoom)
        margin = round(10 * zoom)
        return QRectF(rect.right() - size - margin, rect.top() + margin, size, size)

    def menu_rect(self, rect):
        arrow = self.arrow_rect(rect)
        return arrow.translated(-arrow.width() - 3, 0)

    def action_at(self, position):
        item = self.itemAt(position)
        if item:
            rect = self.visualItemRect(item)
            if self.arrow_rect(rect).contains(QPointF(position)):
                return "open", item.data(ROLE).path
            if self.menu_rect(rect).contains(QPointF(position)):
                return "menu", item.data(ROLE).path
        return None

    def mousePressEvent(self, event):
        position = event.position().toPoint()
        self.pressed_action = self.action_at(position) if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        position = event.position().toPoint()
        cursor = Qt.CursorShape.PointingHandCursor if self.action_at(position) else Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(cursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pressed, self.pressed_action = self.pressed_action, None
        position = event.position().toPoint()
        super().mouseReleaseEvent(event)
        if pressed and self.action_at(position) == pressed and event.button() == Qt.MouseButton.LeftButton:
            if pressed[0] == "open":
                self.opened.emit(self.itemAt(position).data(ROLE))
            else:
                self.menuRequested.emit(position)

    def mouseDoubleClickEvent(self, event):
        position = event.position().toPoint()
        item = self.itemAt(position)
        if item and event.button() == Qt.MouseButton.LeftButton and not self.action_at(position):
            self.pressed_action = None
            self.opened.emit(item.data(ROLE))
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self.currentItem():
            self.opened.emit(self.currentItem().data(ROLE))
            event.accept()
        else:
            super().keyPressEvent(event)

    def startDrag(self, supported_actions):
        self.pressed_action = None
        item = self.currentItem()
        if not item:
            return
        card = item.data(ROLE)
        mime = QMimeData()
        mime.setData(CARD_MIME, QByteArray(str(card.path).encode("utf-8")))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        drag.setHotSpot(self.visualItemRect(item).center() - self.visualItemRect(item).topLeft())
        drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(CARD_MIME) and isinstance(event.source(), ColumnList):
            self.drop_pointer = event.position().toPoint()
            self.insertion_row = self.drop_row(self.drop_pointer)
            if not self.scroll_timer.isActive():
                self.scroll_timer.start()
            self.viewport().update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.clear_insertion()
        event.accept()

    def drop_row(self, point):
        item = self.itemAt(point)
        if item:
            return self.row(item) + int(point.y() > self.visualItemRect(item).center().y())
        if self.count() and point.y() < self.visualItemRect(self.item(0)).top():
            return 0
        return self.count()

    def scroll_during_drag(self):
        if self.drop_pointer is None:
            return
        y = self.drop_pointer.y()
        gutter = 30
        delta = -18 if y < gutter else 18 if y > self.viewport().height() - gutter else 0
        if delta:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + delta)
            self.insertion_row = self.drop_row(self.drop_pointer)
            self.viewport().update()

    def clear_insertion(self):
        self.drop_pointer = None
        self.insertion_row = None
        self.scroll_timer.stop()
        self.viewport().update()

    def dropEvent(self, event):
        self.clear_insertion()
        if event.mimeData().hasFormat(CARD_MIME) and isinstance(event.source(), ColumnList):
            key = bytes(event.mimeData().data(CARD_MIME)).decode("utf-8")
            self.dropped.emit(key, self.status, self.drop_row(event.position().toPoint()))
            event.acceptProposedAction()
        else:
            event.ignore()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.angleDelta().y():
            self.zoomRequested.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            super().wheelEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() and self.insertion_row is None:
            return
        painter = QPainter(self.viewport())
        if not self.count():
            painter.setPen(QColor("#3a5369"))
            font = painter.font()
            font.setPixelSize(max(10, round(13 * self.zoom / 100)))
            painter.setFont(font)
            rect = self.viewport().rect().adjusted(8, 17, -8, 0)
            painter.drawText(rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "Пока нет задач")
        if self.insertion_row is not None:
            if self.insertion_row < self.count():
                y = self.visualItemRect(self.item(self.insertion_row)).top() + 1
            elif self.count():
                y = self.visualItemRect(self.item(self.count() - 1)).bottom() - 2
            else:
                y = 8
            insertion_pen = QPen(QColor("#225f98"), 3)
            insertion_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(insertion_pen)
            painter.drawLine(9, y, self.viewport().width() - 9, y)


class MarkdownView(QTextBrowser):
    def loadResource(self, resource_type, name):
        return None


class MaterialsField(QFrame):
    def __init__(self, base, card=None, readonly=False, link_base=None):
        super().__init__(objectName="materials")
        self.base = base
        self.link_base = link_base if card else None
        self.original = card.sources if card else ""
        self.existing_changed = False
        self.setAcceptDrops(not readonly)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self.items = QListWidget()
        self.items.setAccessibleName("Материалы")
        self.items.setFixedHeight(34)
        self.items.setAcceptDrops(False)
        self.items.viewport().setAcceptDrops(False)
        self.items.itemDoubleClicked.connect(lambda _: self.open_selected())
        layout.addWidget(self.items)
        self.items.model().rowsInserted.connect(self.resize_list)
        self.items.model().rowsRemoved.connect(self.resize_list)

        controls = QHBoxLayout()
        if not readonly:
            choose = QPushButton("Выбрать файлы…")
            choose.clicked.connect(self.choose_files)
            controls.addWidget(choose)
            add = QPushButton("Добавить ссылку…")
            add.clicked.connect(self.add_link)
            controls.addWidget(add)
        controls.addStretch()
        self.open_file = QPushButton("Открыть")
        self.open_file.clicked.connect(self.open_selected)
        controls.addWidget(self.open_file)
        self.detach = QPushButton("Убрать")
        self.detach.clicked.connect(self.remove_selected)
        self.detach.setToolTip("Убрать из карточки")
        if not readonly:
            controls.addWidget(self.detach)
        layout.addLayout(controls)
        self.hint = caption("Можно перетащить файлы сюда" if not readonly else "", "muted")
        if not readonly:
            layout.addWidget(self.hint)
        for line in self.original.splitlines():
            if line.strip():
                self.add_line(line)
        self.items.itemSelectionChanged.connect(self.update_buttons)
        self.update_buttons()

    def resize_list(self):
        self.items.setFixedHeight(max(34, min(self.items.count(), 3) * 28 + 4))

    def add_line(self, line, file_path=None):
        label, target = materials.display_line(line)
        item = QListWidgetItem(file_path.name if file_path else label)
        item.setData(ROLE, (line, file_path, target))
        item.setToolTip(str(file_path) if file_path else (target or label))
        self.items.addItem(item)
        return item

    def choose_files(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Выбрать материалы", str(Path.home()))
        self.add_files(Path(name) for name in names)

    def add_files(self, paths):
        known = set(self.files())
        for path in paths:
            if path not in known and path.is_file():
                self.items.setCurrentItem(self.add_line("", path))
                known.add(path)

    def add_link(self):
        value, accepted = QInputDialog.getText(self, "Добавить материал", "Ссылка")
        if accepted and value.strip():
            line = value.strip()
            url = QUrl(line)
            if url.scheme() in {"http", "https"} and url.isValid():
                target = url.toString(QUrl.ComponentFormattingOption.FullyEncoded).replace("(", "%28").replace(")", "%29")
                line = materials.markdown_link(line, target)
            self.existing_changed = True
            self.items.setCurrentItem(self.add_line(line))

    def remove_selected(self):
        item = self.items.currentItem()
        if item:
            if item.data(ROLE)[1] is None:
                self.existing_changed = True
            self.items.takeItem(self.items.row(item))

    def open_selected(self):
        if not (item := self.items.currentItem()):
            return
        _, path, target = item.data(ROLE)
        url = QUrl(target)
        if path is not None:
            url = QUrl.fromLocalFile(str(path))
        elif not target:
            return
        elif not url.scheme() and self.link_base:
            path = (self.link_base / url.path()).resolve()
            if not path.is_relative_to(self.base) or not path.is_file():
                QMessageBox.information(self, "Материалы", "Файл по ссылке недоступен.")
                return
            url = QUrl.fromLocalFile(str(path))
        elif url.scheme() not in {"http", "https"}:
            return
        if not QDesktopServices.openUrl(url):
            QMessageBox.information(self, "Материалы", "Не удалось открыть выбранный материал.")

    def update_buttons(self):
        item = self.items.currentItem()
        self.detach.setEnabled(item is not None)
        self.open_file.setEnabled(bool(item and any(item.data(ROLE)[1:])))

    def files(self):
        return [path for position in range(self.items.count())
                if (path := self.items.item(position).data(ROLE)[1]) is not None]

    def text(self):
        if not self.existing_changed:
            return self.original
        return "\n".join(line for position in range(self.items.count())
                         if (line := self.items.item(position).data(ROLE)[0]))

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        candidates = [Path(url.toLocalFile()) for url in urls if url.isLocalFile()]
        if candidates:
            self.add_files(candidates)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()


class DetailDialog(GlassDialog):
    def __init__(self, parent, board, card, status_log):
        super().__init__(parent)
        self.board = board
        self.card = card
        self.setWindowTitle("Карточка")
        self.resize(690, 650)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 21, 23, 19)
        self.title = QLineEdit(card.title, objectName="cardTitle")
        self.title.setAccessibleName("Название")
        self.title.setReadOnly(card.archived or not board.adapter.can_rename(card))
        layout.addWidget(self.title)
        layout.addWidget(caption(card.section.label, "muted"))
        metadata = QHBoxLayout()
        self.status = GlassComboBox()
        self.status.setAccessibleName("Статус")
        for key in STATUSES:
            self.status.addItem(TITLES[key], key)
        self.status.setCurrentIndex(STATUSES.index(card.status))
        self.tag = TagPicker(self, board, card.tag, card.section)
        self.deadline = QLineEdit(card.deadline)
        self.deadline.setAccessibleName("Дедлайн")
        self.deadline.setPlaceholderText("Дедлайн")
        metadata.addWidget(self.status)
        metadata.addWidget(self.tag, 1)
        metadata.addWidget(self.deadline, 1)
        layout.addLayout(metadata)

        scroll = QScrollArea(objectName="formScroll")
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        panel = QWidget(objectName="formContent")
        body = QVBoxLayout(panel)
        body.setContentsMargins(0, 5, 6, 5)
        body.setSpacing(8)
        description_label = caption("Описание", "fieldTitle")
        self.description = QPlainTextEdit(card.description)
        self.description.setAccessibleName("Описание")
        self.description.setPlaceholderText("Описание задачи")
        self.description.setMinimumHeight(102)
        body.addWidget(description_label)
        body.addWidget(self.description)
        body.addWidget(caption("Материалы", "fieldTitle"))
        self.materials = MaterialsField(board.root, card, readonly=card.archived,
                                        link_base=board.adapter.link_base(card))
        body.addWidget(self.materials)
        body.addWidget(caption("Журнал", "fieldTitle"))
        journal = "\n\n".join(filter(None, (card.log, "\n".join(status_log))))
        self.journal = MarkdownView()
        self.journal.setMarkdown(journal or "Записей пока нет.")
        self.journal.setOpenLinks(False)
        self.journal.setMaximumHeight(84)
        body.addWidget(self.journal)
        self.note = QLineEdit()
        self.note.setAccessibleName("Запись в журнал")
        self.note.setPlaceholderText("Добавить запись в журнал")
        if not card.archived:
            journal_row = QHBoxLayout()
            journal_row.addWidget(self.note, 1)
            self.send_note = QPushButton("Отправить")
            self.send_note.setEnabled(False)
            self.send_note.setDefault(False)
            self.send_note.setAutoDefault(False)
            self.note.textChanged.connect(lambda text: self.send_note.setEnabled(bool(text.strip())))
            self.send_note.clicked.connect(self.submit_note)
            self.note.returnPressed.connect(self.submit_note)
            journal_row.addWidget(self.send_note)
            body.addLayout(journal_row)
        body.addStretch()
        scroll.setWidget(panel)
        panel.setAutoFillBackground(False)
        layout.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        close = QPushButton("Закрыть")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        if not card.archived:
            save = QPushButton("Сохранить", objectName="primary")
            save.setAutoDefault(False)
            save.clicked.connect(self.save)
            footer.addWidget(save)
            if board.tutorial_action("edit", card.path):
                def highlight_edit():
                    changed = self.description.toPlainText().strip() != card.description
                    set_neon(self.description, not changed)
                    set_neon(save, changed)
                self.description.textChanged.connect(highlight_edit)
                highlight_edit()
        layout.addLayout(footer)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)
        if card.archived:
            for field in (self.title, self.tag, self.deadline, self.description):
                field.setReadOnly(True)
            self.status.setEnabled(False)

    def submit_note(self):
        note = self.note.text().strip()
        if not note:
            return
        fresh = self.board.append_note(self, self.card, note)
        if fresh is not None:
            self.card = fresh
            relative = str(fresh.path.relative_to(self.board.root))
            journal = "\n\n".join(filter(None, (fresh.log, "\n".join(self.board.move_log.get(relative, [])))))
            self.journal.setMarkdown(journal)
            self.journal.verticalScrollBar().setValue(self.journal.verticalScrollBar().maximum())
            self.note.clear()

    def save(self):
        fields = {"title": self.title.text().strip(), "tag": self.tag.text().strip(),
                  "deadline": self.deadline.text().strip(), "description": self.description.toPlainText().strip(),
                  "sources": self.materials.text()}
        if not fields["title"]:
            QMessageBox.warning(self, "Карточка", "Введите название задачи.")
            return
        if self.board.save_card(self, fields, self.card.section, self.note.text().strip(),
                                self.materials.files(), self.card, self.status.currentData()):
            self.accept()

class ArchiveDialog(GlassDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.board = parent
        self.setWindowTitle("Архив")
        self.resize(620, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 18, 23, 19)
        layout.addWidget(caption("Архив", "pageTitle"))
        self.info = caption("", "muted")
        layout.addWidget(self.info)
        self.items = QListWidget()
        self.items.setAccessibleName("Архивные задачи")
        self.items.setStyleSheet(
            "QListWidget { background: #f5faff; border: 1px solid #aac3d9; border-radius: 12px; }"
            "QListWidget::item { padding: 8px; border-bottom: 1px solid #dfeaf4; }"
            "QListWidget::item:selected { background: #d3ecff; color: #172f49; }"
        )
        self.items.itemSelectionChanged.connect(self.update_buttons)
        layout.addWidget(self.items, 1)
        footer = QHBoxLayout()
        self.details = QPushButton("Открыть")
        self.restore = QPushButton("Вернуть на доску", objectName="primary")
        self.details.clicked.connect(self.open_card)
        self.restore.clicked.connect(self.restore_card)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.reject)
        footer.addWidget(self.details)
        footer.addStretch()
        footer.addWidget(close)
        footer.addWidget(self.restore)
        layout.addLayout(footer)
        self.reload()

    def reload(self):
        self.items.clear()
        for card in self.board.known_cards.values():
            if card.archived:
                item = QListWidgetItem(card.title + "  ·  " + card.section.name)
                item.setData(ROLE, card)
                self.items.addItem(item)
        self.info.setText(f"Карточек в архиве: {self.items.count()}" if self.items.count() else "Архив пока пуст")
        self.update_buttons()

    def update_buttons(self):
        selected = bool(self.items.selectedItems())
        self.details.setEnabled(selected)
        self.restore.setEnabled(selected)

    def open_card(self):
        if item := self.items.currentItem():
            self.board.show_card(item.data(ROLE), parent=self)

    def restore_card(self):
        if item := self.items.currentItem():
            if self.board.archive_card(item.data(ROLE), False):
                self.reload()
            else:
                QMessageBox.warning(self, "Архив", self.board.status_details)


class SectionDialog(GlassDialog):
    def __init__(self, parent, board):
        super().__init__(parent)
        self.board = board
        self.setWindowTitle("Новый раздел")
        self.resize(450, 185)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 18, 23, 19)
        layout.addWidget(caption("Новый раздел", "pageTitle"))
        form = QFormLayout()
        self.kind = GlassComboBox()
        self.fill_types()
        self.name = QLineEdit()
        type_row = QHBoxLayout()
        type_row.addWidget(self.kind, 1)
        add_type = QPushButton("+ Тип")
        add_type.setToolTip("Добавить тип раздела")
        add_type.clicked.connect(self.add_type)
        type_row.addWidget(add_type)
        form.addRow("Тип", type_row)
        form.addRow("Название", self.name)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Добавить")
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.name.setFocus()


    def fill_types(self, selected=None):
        self.kind.clear()
        for kind in self.board.adapter.section_types(self.board.root):
            self.kind.addItem(kind.name, kind)
            if kind == selected:
                self.kind.setCurrentIndex(self.kind.count() - 1)

    def add_type(self):
        if kind := self.board.add_section_type(self):
            self.fill_types(selected=kind)


class CardEditor(GlassDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Новая задача")
        self.resize(740, 655)
        self.fields = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 18, 23, 19)
        layout.setSpacing(12)
        layout.addWidget(caption(self.windowTitle(), "pageTitle"))
        scroll = QScrollArea(objectName="formScroll")
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        inner = QWidget(objectName="formContent")
        form = QFormLayout(inner)
        form.setContentsMargins(3, 5, 6, 5)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.kind = GlassComboBox()
        self.fill_sections()
        select_row = QHBoxLayout()
        select_row.addWidget(self.kind, 1)
        new_section = QPushButton("+ Раздел", toolTip="Добавить раздел")
        new_section.clicked.connect(self.add_section)
        new_section.setEnabled(bool(parent.adapter.section_types(parent.root)))
        select_row.addWidget(new_section)
        form.addRow("Раздел", select_row)
        for key, label in {"title": "Название", "tag": "Теги", "deadline": "Дедлайн"}.items():
            field = TagPicker(self,parent) if key == "tag" else QLineEdit()
            if key == "deadline":
                field.setPlaceholderText("Например, 2026-12-23")
            self.fields[key] = field
            form.addRow(label, field)
        self.description = QPlainTextEdit()
        self.description.setFixedHeight(94)
        form.addRow("Описание", self.description)
        self.materials = MaterialsField(parent.root)
        form.addRow("Материалы", self.materials)
        self.suggested_tag = ""
        self.kind.currentIndexChanged.connect(self.suggest_tag)
        self.suggest_tag()
        self.note_field = QPlainTextEdit()
        self.note_field.setPlaceholderText("Что изменилось или что нужно помнить")
        self.note_field.setFixedHeight(74)
        form.addRow("Запись в журнал", self.note_field)
        scroll.setWidget(inner)
        inner.setAutoFillBackground(False)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.fields["title"].setFocus()
        if parent.tutorial_action("create"):
            save = buttons.button(QDialogButtonBox.StandardButton.Save)
            def highlight_create():
                has_title = bool(self.fields["title"].text().strip())
                set_neon(self.fields["title"], not has_title)
                set_neon(save, has_title)
            self.fields["title"].textChanged.connect(highlight_create)
            highlight_create()

    def fill_sections(self, selected=None):
        board = self.parent()
        self.kind.blockSignals(True)
        self.kind.clear()
        for section in board.sections:
            if board.adapter.can_create(board.root, section):
                self.kind.addItem(section.label, section)
                if selected == section:
                    self.kind.setCurrentIndex(self.kind.count() - 1)
        self.kind.blockSignals(False)

    def add_section(self):
        if section := self.parent().add_section(editor=self):
            self.fill_sections(section)
            self.suggest_tag()

    def suggest_tag(self):
        section = self.kind.currentData()
        tag = self.fields["tag"]
        if section and tag.text() == self.suggested_tag:
            board = self.parent()
            self.suggested_tag = board.adapter.suggested_tag(section) or ("Обучение" if board.tutorial else "")
            tag.setText(self.suggested_tag)

    def validate(self):
        fields = {key: field.text().strip() for key, field in self.fields.items()}
        fields["description"] = self.description.toPlainText().strip()
        fields["sources"] = self.materials.text()
        section = self.kind.currentData()
        if not fields["title"] or section is None:
            QMessageBox.warning(self, "Карточка", "Введите название и выберите раздел.")
            return
        if self.parent().save_card(self, fields, section, self.note_field.toPlainText().strip(), self.materials.files()):
            self.accept()


def config_directory():
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation))


def token_file():
    return config_directory() / "github-token"


def read_token():
    try:
        with os.fdopen(os.open(token_file(), os.O_RDONLY | os.O_NOFOLLOW), "r", encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise OSError("Файл токена должен принадлежать пользователю и иметь права 600.")
            return file.read().strip()
    except FileNotFoundError:
        return ""


def store_token(token):
    path = token_file()
    if not token:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(token)
            file.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class SettingsDialog(GlassDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.resize(720, 710)
        self.setup_worker = None
        self.setup_error = ""
        self.generated = {}
        self.mode = "existing"
        self.section_colors = parent.section_colors.copy()
        self.color_root = parent.root
        self.color_original = parent.section_colors.copy()
        self.color_original_raw = parent.color_raw
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 18, 23, 19)
        layout.addWidget(caption("Настройки", "pageTitle"))
        tabs = QTabWidget()
        connection = QWidget()
        form = QFormLayout(connection)
        form.setContentsMargins(15, 15, 15, 15)
        form.setVerticalSpacing(7)
        directory_row = QHBoxLayout()
        self.directory = QLineEdit(str(parent.root) if parent.root else "")
        self.directory.setPlaceholderText("Путь к локальной базе знаний")
        choose = QPushButton("Обзор…")
        choose.clicked.connect(self.choose)
        directory_row.addWidget(self.directory, 1)
        directory_row.addWidget(choose)
        form.addRow("Папка базы", directory_row)
        self.create_base = QPushButton("Создать новую базу…")
        self.create_base.clicked.connect(self.choose_new)
        form.addRow(self.create_base)
        self.mode_hint = caption("Выберите существующую папку или пустую папку для клонирования.", "muted")
        self.mode_hint.setWordWrap(True)
        form.addRow(self.mode_hint)
        self.auto_remote = base_setup.configured_remote(parent.root) if not parent.tutorial else ""
        self.repository_url = QLineEdit(self.auto_remote)
        self.directory.textEdited.connect(self.directory_edited)
        self.directory.editingFinished.connect(self.detect_directory_remote)
        self.repository_url.setPlaceholderText("https://github.com/имя/репозиторий.git (необязательно)")
        form.addRow("Репозиторий Git", self.repository_url)
        self.local_mode = QCheckBox("Работать только локально")
        self.local_mode.setToolTip("Отключает облачную синхронизацию, сохраняя настройки Git-репозитория.")
        self.local_mode.setChecked(parent.local_only)
        form.addRow(self.local_mode)
        form.addRow(caption("Доступ к GitHub", "fieldTitle"))
        self.login = QLineEdit(parent.login)
        form.addRow("Логин GitHub", self.login)
        self.token = QLineEdit(parent.token)
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Токен GitHub", self.token)
        self.local_mode.toggled.connect(self.update_cloud_fields)
        self.update_cloud_fields(self.local_mode.isChecked())
        note = caption("Логин и токен GitHub нужны для отправки коммитов в удалённый репозиторий по HTTPS. Токен хранится локально с правами 0600.", "muted")
        note.setWordWrap(True)
        form.addRow(note)
        self.author_root = parent.root
        self.auto_author = ("", "") if parent.tutorial else git_author(parent.root)
        form.addRow(caption("Автор Git-коммитов", "fieldTitle"))
        self.author_name = QLineEdit(self.auto_author[0])
        self.author_name.setPlaceholderText("Имя, отображаемое в истории Git")
        form.addRow("Имя автора", self.author_name)
        self.author_email = QLineEdit(self.auto_author[1])
        self.author_email.setPlaceholderText("name@example.com")
        form.addRow("Email автора", self.author_email)
        author_hint = caption("Имя и email автора нужны для создания коммита в локальном и облачном режимах. При отсутствии автора в локальном режиме используются технические данные MD Kanban.", "muted")
        author_hint.setWordWrap(True)
        form.addRow(author_hint)
        skill = Path(__file__).resolve().parent / "skills/md-kanban-adapter/SKILL.md"
        self.skill_link = QLabel('Для адаптации существующей базы передайте ИИ-агенту <a href="' + QUrl.fromLocalFile(str(skill)).toString() + '">скилл MD Kanban</a>.')
        self.skill_link.setWordWrap(True)
        self.skill_link.setOpenExternalLinks(True)
        self.skill_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        form.addRow(self.skill_link)
        self.setup_status = caption("", "muted")
        self.setup_status.setWordWrap(True)
        form.addRow(self.setup_status)
        tabs.addTab(connection, "База и Git")

        appearance = QWidget()
        appearance_form = QFormLayout(appearance)
        appearance_form.setContentsMargins(15, 15, 15, 15)
        appearance_form.setVerticalSpacing(9)
        self.color_section = GlassComboBox()
        for name in sorted(parent.available_tags(),key=tag_key):
            self.color_section.addItem(name,color_key(name))
        appearance_form.addRow("Тег", self.color_section)
        color_row = QHBoxLayout()
        self.color_sample = QFrame()
        self.color_sample.setFixedSize(38, 29)
        self.color_button = QPushButton("Выбрать цвет…")
        self.default_button = QPushButton("Сбросить")
        color_row.addWidget(self.color_sample)
        color_row.addWidget(self.color_button)
        color_row.addWidget(self.default_button)
        color_row.addStretch()
        appearance_form.addRow("Цвет рамки", color_row)
        self.color_section.currentIndexChanged.connect(self.update_color_sample)
        self.color_button.clicked.connect(self.choose_color)
        self.default_button.clicked.connect(self.reset_color)
        self.update_color_sample()
        tabs.addTab(appearance, "Цвета тегов")
        if parent.tutorial:
            tabs.setTabEnabled(0, False)
            tabs.setCurrentIndex(1)
        self.tabs = tabs
        if not parent.tutorial:
            self.directory.textChanged.connect(self.update_appearance_tab)
            self.update_appearance_tab()
        layout.addWidget(tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.buttons = buttons
        if parent.tutorial_action("color"):
            card = parent.known_cards.get(str(parent.tutorial["card"]))
            if card:
                index = self.color_section.findData(color_key(parent.primary_tag(card)))
                if index >= 0:
                    self.color_section.setCurrentIndex(index)
            self.highlight_color_step()

    def highlight_color_step(self):
        if not self.parent().tutorial_action("color") or not hasattr(self, "buttons"):
            return
        card = self.parent().known_cards.get(str(self.parent().tutorial["card"]))
        key = color_key(self.parent().primary_tag(card)) if card else None
        target_selected = bool(card and self.color_section.currentData() == key)
        changed = bool(card and self.section_colors.get(key) != self.color_original.get(key))
        set_neon(self.color_section, not target_selected and not changed)
        set_neon(self.color_button, target_selected and not changed)
        set_neon(self.buttons.button(QDialogButtonBox.StandardButton.Save), changed)

    def update_cloud_fields(self, local):
        for field in (self.repository_url, self.login, self.token):
            field.setEnabled(not local)

    def update_appearance_tab(self):
        value = self.directory.text().strip()
        same_root = bool(value and self.color_root and Path(value).expanduser().resolve() == self.color_root)
        self.tabs.setTabEnabled(1, same_root)

    def update_color_sample(self):
        key = self.color_section.currentData()
        color = self.section_colors.get(key, default_tag_color(self.color_section.currentText()))
        self.color_sample.setStyleSheet(f"background: #f5faff; border: 3px solid {color}; border-radius: 8px;")
        self.color_button.setEnabled(key is not None)
        self.default_button.setEnabled(key in self.section_colors)
        self.highlight_color_step()

    def choose_color(self):
        key = self.color_section.currentData()
        chosen = QColorDialog.getColor(QColor(self.section_colors.get(key, default_tag_color(self.color_section.currentText()))), self, "Цвет тега")
        if chosen.isValid():
            self.section_colors[key] = chosen.name()
            self.update_color_sample()

    def reset_color(self):
        self.section_colors.pop(self.color_section.currentData(), None)
        self.update_color_sample()

    def choose(self):
        chosen = QFileDialog.getExistingDirectory(self, "Папка базы знаний", self.directory.text())
        if chosen:
            self.set_directory(chosen, "existing")

    def choose_new(self):
        chosen = QFileDialog.getExistingDirectory(self, "Пустая папка для новой базы", self.directory.text())
        if chosen:
            self.set_directory(chosen, "new")

    def directory_edited(self, _text):
        # An address filled from the previous folder must not follow a manually typed path.
        if self.repository_url.text() == self.auto_remote:
            self.repository_url.clear()
        self.auto_remote = ""

    def detect_directory_remote(self):
        if self.directory.text().strip():
            root = Path(self.directory.text().strip()).expanduser().resolve()
            if not self.repository_url.text().strip():
                self.auto_remote = base_setup.configured_remote(root)
                self.repository_url.setText(self.auto_remote)
            self.refresh_author(root)

    def refresh_author(self, root):
        if self.author_root == root:
            return
        previous = self.auto_author
        self.auto_author = git_author(root)
        self.author_root = root
        for field, old, new in zip((self.author_name, self.author_email), previous, self.auto_author):
            if field.text().strip() == old:
                field.setText(new)

    def set_directory(self, chosen, mode):
        previous = base_setup.configured_remote(Path(self.directory.text()).expanduser()) if self.directory.text() else ""
        self.directory.setText(chosen)
        self.mode = mode
        if not self.repository_url.text() or self.repository_url.text() == previous:
            self.auto_remote = base_setup.configured_remote(Path(chosen))
            self.repository_url.setText(self.auto_remote)
        self.mode_hint.setText("Создадим стандартную структуру в пустой папке." if mode == "new" else
                               "Выберите существующую папку или пустую папку для клонирования.")
        self.skill_link.setVisible(mode == "existing")
        self.refresh_author(Path(chosen).expanduser().resolve())

    def validate(self):
        if self.parent().tutorial:
            self.accept()
            return
        if self.setup_worker:
            return
        selected = self.directory.text().strip()
        if not selected or not Path(selected).expanduser().is_dir():
            QMessageBox.warning(self, "Настройки", "Выберите существующую папку базы.")
            return
        root = Path(selected).expanduser().resolve()
        self.refresh_author(root)
        author = self.author_name.text().strip(), self.author_email.text().strip()
        try:
            validate_git_author(*author)
        except ValueError as exc:
            QMessageBox.warning(self, "Автор Git-коммитов", str(exc))
            return
        url = "" if self.local_mode.isChecked() else self.repository_url.text().strip()
        self.setup_worker = SetupWorker(root, self.mode, url,
                                        self.login.text().strip(), self.token.text().strip(), self, author=author)
        self.tabs.setEnabled(False)
        self.buttons.setEnabled(False)
        self.setup_status.setText("Проверяем папку и настройки…")
        self.setup_worker.progress.connect(self.setup_progress, Qt.ConnectionType.QueuedConnection)
        self.setup_worker.result.connect(self.setup_result, Qt.ConnectionType.QueuedConnection)
        self.setup_worker.finished.connect(self.setup_finished, Qt.ConnectionType.QueuedConnection)
        self.setup_worker.start()

    @Slot(str, int)
    def setup_progress(self, message, _value):
        self.setup_status.setText(message)

    @Slot(object, str)
    def setup_result(self, generated, error):
        self.generated = generated
        self.setup_error = error

    @Slot()
    def setup_finished(self):
        worker = self.setup_worker
        if worker is None:
            return
        worker.wait()
        self.setup_worker = None
        worker.deleteLater()
        self.tabs.setEnabled(True)
        self.buttons.setEnabled(True)
        if self.setup_error:
            self.setup_status.setText(self.setup_error)
            QMessageBox.warning(self, "Настройки", self.setup_error)
            return
        if not self.local_mode.isChecked():
            try:
                store_token(self.token.text().strip())
            except OSError as exc:
                QMessageBox.warning(self, "Настройки", f"База настроена, но токен не сохранён: {exc}")
        self.accept()

    def reject(self):
        if not self.setup_worker:
            super().reject()

    def closeEvent(self, event):
        if self.setup_worker:
            event.ignore()
        else:
            super().closeEvent(event)


class SetupWorker(QThread):
    progress = Signal(str, int)
    result = Signal(object, str)

    def __init__(self, root, mode, url, login, token, parent, author=("", "")):
        super().__init__(parent)
        self.request = root, mode, url, login, token
        self.author = author

    def run(self):
        try:
            generated = base_setup.prepare_base(*self.request, report=self.progress.emit)
            configure_git_author(self.request[0], *self.author)
            self.result.emit(generated, "")
        except (GitError, OSError, ValueError) as exc:
            self.result.emit({}, str(exc))


class GitWorker(QThread):
    progress = Signal(str, int)
    committed = Signal(list, bool)
    result = Signal(bool, str)

    def __init__(self, root, action, pending, login, token, parent, allow_local_default=False):
        super().__init__(parent)
        self.request = root, action, pending, login, token
        self.allow_local_default = allow_local_default

    def run(self):
        try:
            message = run_sync(*self.request, self.progress.emit, self.committed.emit,
                               allow_local_default=self.allow_local_default)
            self.result.emit(True, message)
        except (GitError, OSError, ValueError) as exc:
            self.result.emit(False, str(exc))


class Board(QMainWindow):
    def __init__(self, directory=None, pull_on_open=True, transfer_welcome=False):
        super().__init__()
        self.setWindowTitle("MD Kanban")
        self.resize(1140, 760)
        self.settings = QSettings()
        root = directory or self.settings.value("root", "")
        self.root = Path(root).expanduser().resolve() if root else None
        self.tutorial = None
        self.transfer_welcome = transfer_welcome
        self.welcome_dialog = None
        self.tutorial_finish_dialog = None
        self.tutorial_highlights = []
        self.color_raw = None
        self.color_error = ""
        self.login = self.settings.value("github/login", "", str)
        token_problem = ""
        try:
            self.token = read_token()
        except OSError as exc:
            self.token = ""
            token_problem = str(exc)
        self.pending = {}
        self.move_log = {}
        self.to_push = False
        self.local_only = False
        self.worker = None
        self.settings_dialog = None
        self.outcome = None
        self.close_after = False
        self.force_close = False
        self.adapter = DEFAULT
        self.adapter_error = ""
        self.known_cards = {}
        self.columns = {}
        self.counts = {}
        self.manual_order = {}
        self.headings = {}
        self.column_frames = {}
        self.sections = []
        self.section_colors = {}
        zoom = self.settings.value("board/zoom", 100, int)
        self.zoom = zoom if zoom in ZOOM_LEVELS else 100
        self.load_pending()
        self.build()
        self.load_cards()
        if token_problem:
            self.set_status(token_problem, error=True)
        if self.transfer_welcome and not self.settings.value("tutorial/transfer-welcome-v1", False, bool):
            QTimer.singleShot(0, self.offer_tutorial)
        elif pull_on_open and self.root and self.root.is_dir():
            QTimer.singleShot(0, lambda: self.start_git("pull"))
        elif pull_on_open and not self.root:
            QTimer.singleShot(0, self.offer_tutorial)

    TUTORIAL_STEPS = (
        ("create", "Создайте карточку", "Нажмите «Новая задача», введите название и сохраните карточку.", "new"),
        ("move", "Перетащите карточку", "Перетащите созданную карточку в колонку «Готово».", "board_content"),
        ("edit", "Отредактируйте карточку", "Откройте её двойным кликом, измените описание и сохраните.", "board_content"),
        ("commit", "Локальное сохранение", "Нажмите значок диска. В обучении это имитация коммита.", "local"),
        ("push", "Облачное сохранение", "Нажмите значок облака. Учебная отправка не обращается к сети.", "cloud"),
        ("color", "Цвет тега", "Откройте меню карточки ⋯ → «Цвет тега» или настройки цветов. Выберите новый цвет.", "configure"),
        ("archive", "Архив", "Откройте меню созданной карточки в «Готово» и выберите «В архив».", "board_content"),
    )

    def offer_tutorial(self):
        if self.welcome_dialog is not None or self.tutorial:
            return
        answer = QMessageBox(self)
        self.welcome_dialog = answer
        answer.setTextFormat(Qt.TextFormat.PlainText)
        answer.setWindowTitle("Добро пожаловать в MD Kanban")
        answer.setText("Пройти короткое обучение на отдельной тренировочной базе?")
        if self.transfer_welcome:
            answer.setInformativeText("Рабочая база не изменится. Обучение можно пропустить и открыть снова кнопкой «?».")
        start = answer.addButton("Начать обучение", QMessageBox.ButtonRole.AcceptRole)
        skip = answer.addButton("Пропустить", QMessageBox.ButtonRole.RejectRole)
        answer.setDefaultButton(start)
        answer.setEscapeButton(skip)

        def continue_startup(_result):
            self.welcome_dialog = None
            if self.transfer_welcome:
                self.settings.setValue("tutorial/transfer-welcome-v1", True)
                self.settings.sync()
            if answer.clickedButton() is start:
                self.begin_tutorial()
            elif not self.transfer_welcome:
                self.open_settings()
            answer.deleteLater()

        answer.finished.connect(continue_startup)
        answer.open()

    def begin_tutorial(self):
        if self.worker or self.tutorial:
            return
        directory = TemporaryDirectory(prefix="md-kanban-training-")
        root = Path(directory.name).resolve()
        try:
            base_setup.training_base(root)
        except (OSError, ValueError) as exc:
            directory.cleanup()
            self.set_status(str(exc), error=True)
            return
        self.tutorial = {"directory": directory, "previous_root": self.root, "step": 0, "card": None}
        self.root = root
        self.load_pending()
        self.load_cards()
        self.tutorial_panel.show()
        self.show_tutorial_step()

    def tutorial_action(self, action, path=None):
        if not self.tutorial or self.tutorial.get("finishing"):
            return False
        current = self.TUTORIAL_STEPS[self.tutorial["step"]][0]
        return current == action and (path is None or self.tutorial["card"] == path)

    def clear_tutorial_highlights(self):
        for widget in self.tutorial_highlights:
            set_neon(widget, False)
        self.tutorial_highlights.clear()
        for view in self.columns.values():
            view.tutorial_path = None
            view.tutorial_menu = False
            view.viewport().update()

    def highlight_tutorial_widget(self, widget):
        set_neon(widget, True)
        self.tutorial_highlights.append(widget)

    def show_tutorial_step(self):
        if not self.tutorial or self.tutorial.get("finishing"):
            return
        self.clear_tutorial_highlights()
        index = self.tutorial["step"]
        action, title, instruction, target = self.TUTORIAL_STEPS[index]
        card = self.known_cards.get(str(self.tutorial["card"]))
        target_card = f"\nВаша карточка: {card.title}" if card and index in (1, 2, 5, 6) else ""
        self.tutorial_label.setText(f"Обучение {index + 1}/{len(self.TUTORIAL_STEPS)} · {title}\n{instruction}{target_card}")
        widget = getattr(self, target)
        if action in {"create", "commit", "push", "color"}:
            self.highlight_tutorial_widget(widget)
        if card and action in {"move", "edit", "color", "archive"}:
            view = self.columns[card.status]
            view.tutorial_path = card.path
            view.tutorial_menu = action in {"color", "archive"}
            for row in range(view.count()):
                item = view.item(row)
                if item.data(ROLE).path == card.path:
                    view.scrollToItem(item)
                    break
            view.viewport().update()
            if action != "color":
                widget = view
        if action == "move":
            self.highlight_tutorial_widget(self.column_frames["done"])
        QToolTip.showText(widget.mapToGlobal(widget.rect().bottomLeft() + QPoint(0, 6)),
                          instruction, widget, widget.rect(), 8000)

    def tutorial_event(self, action, path=None, section=None, tag=None):
        if not self.tutorial or self.tutorial.get("finishing"):
            return
        index = self.tutorial["step"]
        if action != self.TUTORIAL_STEPS[index][0]:
            return
        if action == "create":
            self.tutorial["card"] = path
        if action in {"move", "edit", "archive"} and path != self.tutorial["card"]:
            return
        if action == "color" and section is not None:
            card = self.known_cards.get(str(self.tutorial["card"]))
            if card and card.section != section:
                return
        if action == "color" and tag is not None:
            card = self.known_cards.get(str(self.tutorial["card"]))
            if card and tag_key(self.primary_tag(card)) != tag_key(tag):
                return
        if index + 1 == len(self.TUTORIAL_STEPS):
            self.tutorial["finishing"] = True
            self.tutorial_label.setText("Обучение завершено.")
            QTimer.singleShot(0, self.finish_tutorial)
        else:
            self.tutorial["step"] += 1
            QTimer.singleShot(0, self.show_tutorial_step)

    def finish_tutorial(self):
        if not self.tutorial:
            return
        training = self.tutorial
        completed = bool(training.get("finishing"))
        self.clear_tutorial_highlights()
        self.tutorial = None
        self.root = training["previous_root"]
        training["directory"].cleanup()
        QToolTip.hideText()
        self.tutorial_panel.hide()
        self.load_pending()
        self.load_cards()
        if completed:
            message = QMessageBox(self)
            self.tutorial_finish_dialog = message
            message.setWindowTitle("Окончание обучения")
            message.setTextFormat(Qt.TextFormat.PlainText)
            message.setText("Обучение пройдено.")
            message.setInformativeText("Открыта рабочая база." if self.transfer_welcome else "Далее можно настроить рабочую базу.")
            button = message.addButton("Ок", QMessageBox.ButtonRole.AcceptRole)
            message.setDefaultButton(button)
            message.setEscapeButton(button)

            def acknowledge(_result):
                self.tutorial_finish_dialog = None
                if not self.transfer_welcome:
                    self.open_settings()
                message.deleteLater()

            message.finished.connect(acknowledge)
            message.open()
        elif not self.transfer_welcome:
            self.open_settings()

    def tool_button(self, icon, label, action):
        button = QToolButton()
        button.setIcon(glyph(icon))
        button.setIconSize(QSize(22, 22))
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.clicked.connect(action)
        return button

    def build(self):
        central = Canvas()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(15)
        layout.setContentsMargins(23, 16, 23, 14)
        top = QFrame(objectName="top")
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(15, 7, 9, 7)
        top_layout.setSpacing(9)
        top_layout.addWidget(caption("MD Kanban", "brand"))
        top_layout.addStretch()
        self.local = self.tool_button("disk", "Локальное сохранение · Git commit", lambda: self.start_git("commit"))
        self.cloud = self.tool_button("cloud", "Облачное сохранение · Git commit и push", lambda: self.start_git("push"))
        self.archive = self.tool_button("archive", "Архив завершённых задач", self.open_archive)
        self.archive.setText("Архив")
        self.archive.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.configure = self.tool_button("settings", "Настройки", self.open_settings)
        self.help_button = QToolButton(text="?", toolTip="Обучение", accessibleName="Обучение")
        self.help_button.clicked.connect(self.begin_tutorial)
        for button in (self.local, self.cloud, self.archive, self.configure, self.help_button):
            top_layout.addWidget(button)
        layout.addWidget(top)
        self.tutorial_panel = QFrame(objectName="top")
        tutorial_row = QHBoxLayout(self.tutorial_panel)
        self.tutorial_label = caption("")
        self.tutorial_label.setWordWrap(True)
        self.tutorial_label.setMinimumHeight(60)
        tutorial_row.addWidget(self.tutorial_label, 1)
        self.skip_tutorial = QPushButton("Пропустить обучение")
        self.skip_tutorial.clicked.connect(self.finish_tutorial)
        tutorial_row.addWidget(self.skip_tutorial)
        self.tutorial_panel.hide()
        layout.addWidget(self.tutorial_panel)

        header = QHBoxLayout()
        labels = QVBoxLayout()
        labels.setSpacing(3)
        labels.addWidget(caption("Задачи", "pageTitle"))
        self.location = caption("", "muted")
        labels.addWidget(self.location)
        header.addLayout(labels)
        header.addStretch()
        header.addWidget(self.build_zoom())
        self.new = QPushButton("+  Новая задача", objectName="primary")
        self.new.clicked.connect(self.new_card)
        header.addWidget(self.new)
        layout.addLayout(header)

        self.board_content = QWidget(objectName="boardContent")
        board = QHBoxLayout(self.board_content)
        board.setContentsMargins(0, 0, 0, 0)
        self.board_scroll = QScrollArea(objectName="boardScroll")
        self.board_scroll.setWidgetResizable(True)
        self.board_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.board_scroll.viewport().setAutoFillBackground(False)
        self.board_scroll.setWidget(self.board_content)
        self.board_content.setAutoFillBackground(False)
        board.setSpacing(15)
        for status in STATUSES:
            column = NeonFrame(objectName="column")
            self.column_frames[status] = column
            column_layout = QVBoxLayout(column)
            column_layout.setContentsMargins(9, 10, 9, 8)
            column_layout.setSpacing(5)
            heading = QHBoxLayout()
            heading.setContentsMargins(5, 0, 4, 4)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {COLORS[status]}; font-size: 12px")
            heading.addWidget(dot)
            self.headings[status] = caption(TITLES[status], "columnTitle")
            heading.addWidget(self.headings[status])
            heading.addStretch()
            self.counts[status] = caption("0", "count")
            heading.addWidget(self.counts[status])
            column_layout.addLayout(heading)
            tasks = ColumnList(status)
            tasks.opened.connect(self.show_card)
            tasks.itemClicked.connect(lambda _, widget=tasks: self.select_column(widget))
            tasks.menuRequested.connect(lambda point, widget=tasks: self.card_menu(widget, point))
            tasks.dropped.connect(self.drop_card)
            tasks.zoomRequested.connect(self.step_zoom)
            tasks.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            tasks.customContextMenuRequested.connect(lambda point, widget=tasks: self.card_menu(widget, point))
            self.columns[status] = tasks
            column_layout.addWidget(tasks, 1)
            board.addWidget(column, 1)
        layout.addWidget(self.board_scroll, 1)
        self.apply_zoom(self.zoom, save=False)

        status = QFrame(objectName="status")
        status_layout = QHBoxLayout(status)
        status_layout.setContentsMargins(14, 3, 14, 3)
        self.state = caption("", "state")
        self.transfer = QProgressBar()
        self.transfer.setTextVisible(False)
        self.transfer.setFixedWidth(112)
        self.transfer.hide()
        self.percent = caption("", "muted")
        self.percent.hide()
        self.more = QPushButton("Подробности")
        self.more.hide()
        self.more.clicked.connect(lambda: QMessageBox.information(self, "Подробности", self.status_details))
        status_layout.addWidget(self.state, 1)
        status_layout.addWidget(self.more)
        status_layout.addWidget(self.percent)
        status_layout.addWidget(self.transfer)
        layout.addWidget(status)

    def build_zoom(self):
        panel = QFrame(objectName="zoom")
        row = QHBoxLayout(panel)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(5)
        self.zoom_out = QToolButton(objectName="zoomButton", text="−")
        self.zoom_in = QToolButton(objectName="zoomButton", text="+")
        for button, delta, label in ((self.zoom_out, -1, "Уменьшить масштаб"),
                                     (self.zoom_in, 1, "Увеличить масштаб")):
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda _, step=delta: self.step_zoom(step))
        self.zoom_label = caption("", "zoomValue")
        self.zoom_label.setFixedWidth(43)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setToolTip("Масштаб доски · Ctrl и колесо мыши · Ctrl+0 для сброса")
        row.addWidget(self.zoom_out)
        row.addWidget(self.zoom_label)
        row.addWidget(self.zoom_in)
        for key, action in (("Ctrl++", lambda: self.step_zoom(1)),
                            ("Ctrl+=", lambda: self.step_zoom(1)),
                            ("Ctrl+-", lambda: self.step_zoom(-1)),
                            ("Ctrl+0", lambda: self.apply_zoom(100))):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(action)
        return panel

    def step_zoom(self, step):
        level = ZOOM_LEVELS.index(self.zoom) + step
        level = max(0, min(level, len(ZOOM_LEVELS) - 1))
        self.apply_zoom(ZOOM_LEVELS[level])

    def apply_zoom(self, percent, save=True):
        self.zoom = percent
        self.zoom_label.setText(f"{percent}%")
        self.zoom_out.setEnabled(percent > ZOOM_LEVELS[0])
        self.zoom_in.setEnabled(percent < ZOOM_LEVELS[-1])
        for status, view in self.columns.items():
            view.zoom = percent
            view.doItemsLayout()
            view.viewport().update()
            self.column_frames[status].setMinimumWidth(round(222 * percent / 100))
            self.headings[status].setStyleSheet(f"font-size: {max(11, round(15 * percent / 100))}px")
            self.counts[status].setStyleSheet(f"font-size: {max(10, round(13 * percent / 100))}px")
        if save:
            self.settings.setValue("board/zoom", percent)
            self.settings.sync()

    def pending_key(self):
        return "repository/" + hashlib.sha256(os.fsencode(self.root)).hexdigest()

    def load_pending(self):
        self.pending, self.move_log, self.manual_order, self.section_colors = {}, {}, {}, {}
        self.to_push = False
        self.local_only = False
        self.color_raw = None
        self.color_error = ""
        if not self.root or self.tutorial:
            return
        key = self.pending_key()
        self.pending = json.loads(self.settings.value(key + "/paths", "{}", str))
        self.to_push = self.settings.value(key + "/push", False, bool)
        self.local_only = self.settings.value(key + "/local-only", False, bool)
        self.move_log = json.loads(self.settings.value(key + "/moves", "{}", str))
        self.manual_order = json.loads(self.settings.value(key + "/manual-order", "{}", str))

    def load_section_colors(self):
        self.color_raw = None
        self.color_error = ""
        self.section_colors = {}
        if not self.root or not self.root.is_dir():
            return
        try:
            self.color_raw, self.section_colors = base_setup.read_colors(self.root)
            if self.color_raw is None and not self.tutorial:
                legacy = json.loads(self.settings.value(self.pending_key() + "/colors", "{}", str))
                self.section_colors = {key: value for key, value in legacy.items()
                                       if isinstance(value, str) and base_setup.COLOR.fullmatch(value)}
        except (OSError, ValueError) as exc:
            self.color_error = str(exc)

    def persist_section_colors(self, values):
        if self.color_error:
            raise ValueError(self.color_error)
        path = self.root / base_setup.COLORS_FILE
        raw = base_setup.color_bytes(values)
        if raw == self.color_raw:
            return
        self.write_section_files({path: (self.color_raw, raw)})
        if not self.tutorial:
            self.settings.remove(self.pending_key() + "/colors")
            self.settings.sync()

    def save_pending(self):
        if self.tutorial:
            return
        key = self.pending_key()
        self.settings.setValue(key + "/paths", json.dumps(self.pending))
        self.settings.setValue(key + "/push", self.to_push)
        self.settings.sync()

    def set_status(self, message, error=False, details=""):
        self.state.setText(message.splitlines()[0] if message else "")
        self.state.setToolTip(details or message)
        self.status_details = details or (message if error else "")
        self.more.setVisible(bool(self.status_details))
        self.state.setStyleSheet("color: #a13856;" if error else "")

    def open_settings(self):
        if self.worker or self.settings_dialog:
            return
        self.settings_dialog = SettingsDialog(self)
        self.settings_dialog.finished.connect(self.apply_settings)
        self.settings_dialog.open()

    @Slot(int)
    def apply_settings(self, result):
        dialog = self.settings_dialog
        self.settings_dialog = None
        if dialog is None:
            return
        try:
            if result != QDialog.DialogCode.Accepted:
                return
            if not self.tutorial:
                self.root = Path(dialog.directory.text().strip()).expanduser().resolve()
                if not dialog.local_mode.isChecked():
                    self.login = dialog.login.text().strip()
                    self.token = dialog.token.text().strip()
                    self.settings.setValue("github/login", self.login)
                self.settings.setValue("root", str(self.root))
                self.load_pending()
                self.local_only = dialog.local_mode.isChecked()
                self.settings.setValue(self.pending_key() + "/local-only", self.local_only)
                self.settings.sync()
                if dialog.generated:
                    self.remember(dialog.generated, {str(path.relative_to(self.root)): False for path in dialog.generated})
            self.load_cards()
            if dialog.color_root == self.root and dialog.section_colors != dialog.color_original:
                try:
                    if self.color_raw != dialog.color_original_raw:
                        raise ValueError("Цвета изменились на диске. Откройте настройки ещё раз.")
                    self.persist_section_colors(dialog.section_colors)
                    if self.tutorial_action("color"):
                        card = self.known_cards.get(str(self.tutorial["card"]))
                        tag = self.primary_tag(card) if card else ""
                        key = color_key(tag)
                        if tag and dialog.color_original.get(key) != dialog.section_colors.get(key):
                            self.tutorial_event("color", tag=tag)
                except (OSError, ValueError, GitError) as exc:
                    self.set_status(str(exc), error=True)
                    return
            if not self.tutorial and self.cloud_available():
                self.start_git("pull")
            elif not self.tutorial:
                self.set_status("База настроена · локальный режим")
        finally:
            dialog.deleteLater()
            if result == QDialog.DialogCode.Accepted:
                self.show()
                self.raise_()
                self.activateWindow()

    def card_tags(self, card):
        explicit = self.adapter.explicit_tags(card)
        inherited = self.adapter.suggested_tag(card.section)
        return explicit or ([inherited] if inherited else [])

    def primary_tag(self, card):
        return first_color_tag(self.card_tags(card))

    def custom_tags(self):
        if self.tutorial:
            return self.tutorial.get("custom_tags", [])
        if not self.root:
            return []
        try:
            values = json.loads(self.settings.value(self.pending_key() + "/custom-tags", "[]", str))
            return unique_tags(x for x in values if isinstance(x,str)) if isinstance(values,list) else []
        except (ValueError,TypeError):
            return []

    def register_tag(self, name):
        if not valid_tag(name) or not self.adapter.accepts_tag(name):
            raise ValueError("Такое имя тега не поддерживается.")
        names = unique_tags([*self.custom_tags(),name])
        if self.tutorial:
            self.tutorial["custom_tags"] = names
        elif self.root:
            self.settings.setValue(self.pending_key() + "/custom-tags", json.dumps(names,ensure_ascii=False))
            self.settings.sync()

    def available_tags(self):
        visible = [tag for c in self.known_cards.values() for tag in self.card_tags(c)
                   if tag_key(tag) not in RESERVED]
        inherited = [self.adapter.suggested_tag(section) for section in self.sections]
        return unique_tags([*visible,*inherited,*self.custom_tags()])

    def tag_color(self, tag, card=None):
        if not tag:
            return DEFAULT_SECTION_COLOR
        # A legacy per-section color is a fallback for the inherited tag only.
        default = default_tag_color(tag)
        if card and tag_key(tag)==tag_key(self.adapter.suggested_tag(card.section)):
            default = self.section_colors.get(card.section.key, default)
        return self.section_colors.get(color_key(tag),default)

    def set_tag_color(self, tag, color):
        if not tag or not base_setup.COLOR.fullmatch(color):
            raise ValueError("Требуются имя тега и цвет.")
        if self.section_colors.get(color_key(tag))==color:
            return
        self.persist_section_colors({**self.section_colors,color_key(tag):color})
        self.set_status("Цвет тега сохранён в базе")
        self.tutorial_event("color",tag=tag)

    def change_tag_color(self, tag, parent=None, card=None):
        chosen = QColorDialog.getColor(QColor(self.tag_color(tag,card)),parent or self,f"Цвет тега «{tag}»")
        if chosen.isValid():
            try:
                self.set_tag_color(tag,chosen.name())
            except (OSError,ValueError,GitError) as exc:
                self.set_status(str(exc),error=True)

    def load_cards(self):
        self.load_section_colors()
        scroll_positions = {key: view.verticalScrollBar().value() for key, view in self.columns.items()}
        selected_paths = {str(item.data(ROLE).path)
                          for view in self.columns.values() for item in view.selectedItems()}
        for view in self.columns.values():
            view.clear()
        if self.root and self.root.is_dir():
            self.location.setText("Тренировочная база" if self.tutorial else self.root.name)
            self.location.setToolTip("Временная папка обучения" if self.tutorial else str(self.root))
            try:
                self.adapter = select_adapter(self.root)
                items, warnings = self.adapter.discover(self.root)
                self.sections = self.adapter.sections(self.root, {card.section for card in items})
                self.adapter_error = ""
            except (OSError, ValueError) as error:
                self.adapter_error = str(error)
                items, warnings, self.sections = [], [self.adapter_error], []
        else:
            self.location.setText("Выберите папку базы в настройках")
            self.adapter, self.adapter_error = DEFAULT, ""
            items, warnings = [], []
            self.sections = []
        self.known_cards = {str(card.path): card for card in items}
        active = [card for card in items if not card.archived]
        for status, view in self.columns.items():
            priorities = {path: position for position, path in enumerate(self.manual_order.get(status, []))}
            column = [card for card in active if card.status == status]
            if priorities:
                column.sort(key=lambda card: priorities.get(str(card.path.relative_to(self.root)), len(priorities)))
            for card in column:
                item = QListWidgetItem(card.title)
                item.setData(ROLE, card)
                item.setToolTip("  ·  ".join(filter(None, (card.title, card.section.label, card.tag, card.deadline))))
                view.addItem(item)
                if str(card.path) in selected_paths:
                    view.setCurrentItem(item)
            view.section_colors = self.section_colors
            view.card_tags = self.card_tags
            view.tag_color = self.tag_color
            self.counts[status].setText(str(view.count()))
            view.verticalScrollBar().setValue(scroll_positions[status])
        self.archive.setToolTip(f"Архив завершённых задач · {len(items) - len(active)}")
        mode = " · локальный режим" if self.root and not self.tutorial and not self.cloud_available() else ""
        self.set_status(f"Карточек на доске: {len(active)}{mode}", details="\n".join(filter(None, (self.color_error, *warnings))))
        self.update_controls()

    def cloud_available(self):
        return bool(self.tutorial or (self.root and not self.local_only and base_setup.has_remote(self.root)))

    def update_controls(self):
        free = self.worker is None
        writable = free and not self.adapter_error and bool(self.root and self.root.is_dir())
        for widget in (self.local, self.archive, self.new, *self.columns.values()):
            widget.setEnabled(writable)
        cloud_available = self.cloud_available()
        self.cloud.setEnabled(writable and cloud_available)
        self.cloud.setToolTip("Облачное сохранение · Git commit и push" if cloud_available else
                              "Локальный режим. Облачную синхронизацию можно включить в настройках.")
        self.configure.setEnabled(free)
        self.help_button.setEnabled(free and not self.tutorial)

    def select_column(self, chosen):
        for column in self.columns.values():
            if column is not chosen:
                column.clearSelection()

    def show_card(self, card, parent=None):
        if self.worker:
            return
        relative = str(card.path.relative_to(self.root))
        DetailDialog(parent or self, self, card, self.move_log.get(relative, [])).exec()

    def card_menu(self, widget, point):
        item = widget.itemAt(point)
        if not item:
            return
        card = item.data(ROLE)
        menu = TutorialMenu(self)
        menu.addAction("Развернуть", lambda: self.show_card(card))
        menu.addSeparator()
        primary = self.primary_tag(card)
        if primary:
            color_action = menu.addAction(f"Цвет тега «{primary}»…", lambda: self.change_tag_color(primary,card=card))
            if self.tutorial_action("color", card.path):
                menu.highlighted_action = color_action
        others = [name for name in self.card_tags(card) if name != primary and tag_key(name) not in RESERVED]
        if others:
            submenu = menu.addMenu("Другие теги…")
            for name in others:
                submenu.addAction(name, lambda t=name: self.change_tag_color(t,card=card))
        if self.adapter.section_types(self.root):
            menu.addAction("Добавить раздел…", lambda: self.add_section())
            menu.addAction("Добавить тип раздела…", lambda: self.add_section_type())
        menu.addSeparator()
        for key in STATUSES:
            if key != card.status:
                menu.addAction("Переместить → " + TITLES[key], lambda status=key: self.drop_card(str(card.path), status))
        if card.status == "done":
            archive_action = menu.addAction("В архив", lambda: self.archive_card(card, True))
            if self.tutorial_action("archive", card.path):
                menu.highlighted_action = archive_action
        if self.manual_order.get(card.status):
            menu.addAction("Сбросить порядок колонки", lambda: self.reset_order(card.status))
        menu.exec(widget.viewport().mapToGlobal(point))

    def change_section_color(self, section):
        chosen = QColorDialog.getColor(QColor(self.section_colors.get(section.key, DEFAULT_SECTION_COLOR)),
                                       self, "Цвет раздела «" + section.name + "»")
        if chosen.isValid():
            self.set_section_color(section, chosen.name())

    def set_section_color(self, section, color):
        try:
            if color == self.section_colors.get(section.key, DEFAULT_SECTION_COLOR):
                return
            self.persist_section_colors({**self.section_colors, section.key: color})
            self.set_status("Цвет раздела сохранён в базе")
            self.tutorial_event("color", section=section)
        except (OSError, ValueError, GitError) as exc:
            self.set_status(str(exc), error=True)

    def add_section(self, editor=None):
        if self.adapter_error or not self.adapter.section_types(self.root):
            self.set_status("Этот адаптер не поддерживает создание разделов.", error=True)
            return None
        dialog = SectionDialog(editor or self, self)
        if not dialog.exec():
            return None
        try:
            section, plan = self.adapter.plan_section(self.root, dialog.name.text().strip(), dialog.kind.currentData())
            self.apply_plan(plan)
            self.load_cards()
            self.set_status("Раздел создан · " + section.label)
            return section
        except (ValueError, OSError, GitError) as exc:
            QMessageBox.warning(editor or self, "Новый раздел", str(exc))
            return None

    def add_section_type(self, parent=None):
        if self.adapter_error or not self.adapter.section_types(self.root):
            self.set_status("Этот адаптер не поддерживает создание типов разделов.", error=True)
            return None
        name, accepted = QInputDialog.getText(parent or self, "Новый тип раздела", "Название")
        if not accepted:
            return None
        try:
            kind, plan = self.adapter.plan_section_type(self.root, name.strip())
            self.apply_plan(plan)
            self.load_cards()
            self.set_status("Тип раздела создан · " + kind.name)
            return kind
        except (ValueError, OSError, GitError) as exc:
            QMessageBox.warning(parent or self, "Новый тип раздела", str(exc))
            return None

    def apply_plan(self, plan):
        if self.adapter_error:
            raise ValueError(self.adapter_error)
        hashes, blocked = execute(self.root, plan, self.capture)
        if hashes:
            self.remember({}, blocked, hashes)

    def write_section_files(self, edits):
        self.apply_plan(ChangeSet(edits))
        self.load_cards()

    def open_archive(self):
        if not self.worker:
            ArchiveDialog(self).exec()

    def archive_card(self, card, archived):
        try:
            self.apply_plan(self.adapter.plan_archive(card, archived))
            self.load_cards()
            self.set_status("Карточка в архиве" if archived else "Карточка возвращена на доску")
            if archived:
                self.tutorial_event("archive", card.path)
            return True
        except (ValueError, OSError, GitError) as exc:
            self.load_cards()
            self.set_status(str(exc), error=True)
            return False

    def save_order(self):
        if self.tutorial:
            return
        self.settings.setValue(self.pending_key() + "/manual-order", json.dumps(self.manual_order))
        self.settings.sync()

    def reset_order(self, status):
        self.manual_order.pop(status, None)
        self.save_order()
        self.load_cards()

    def apply_drop_order(self, card, status, row):
        if row is None:
            return
        column = self.columns[status]
        ordered_paths = [column.item(i).data(ROLE).path for i in range(column.count())]
        if card.path in ordered_paths:
            old_row = ordered_paths.index(card.path)
            ordered_paths.remove(card.path)
            row -= int(old_row < row)
            if row == old_row:
                return
        ordered_paths.insert(max(0, min(len(ordered_paths), row)), card.path)
        self.manual_order[status] = [str(path.relative_to(self.root)) for path in ordered_paths]
        self.save_order()

    def capture(self, inputs):
        relatives = {str(path.relative_to(self.root)): before for path, before in inputs.items()}
        dirty = dirty_paths(self.root, list(relatives)) if (self.root / ".git").exists() else set()
        blocked = {}
        for path, before in relatives.items():
            previous = self.pending.get(path)
            same = previous and before is not None and digest(before) == previous["digest"]
            blocked[path] = previous["blocked"] if same else path in dirty
        return blocked

    def remember(self, changes, blocked, material_hashes=None):
        hashes = {path: digest(raw) for path, raw in changes.items()}
        hashes.update(material_hashes or {})
        for path, sha in hashes.items():
            relative = str(path.relative_to(self.root))
            self.pending[relative] = {"digest": sha, "blocked": blocked[relative]}
        self.save_pending()

    def drop_card(self, path, status, row=None):
        card = self.known_cards.get(path)
        if self.worker or not card or card.archived:
            return
        try:
            if card.status == status:
                self.apply_drop_order(card, status, row)
                self.load_cards()
                return
            self.apply_plan(self.adapter.plan_move(card, status))
            self.apply_drop_order(card, status, row)
            self.log_move(card, status)
            self.load_cards()
            self.set_status("Статус записан в Markdown")
            if row is not None and status == "done":
                self.tutorial_event("move", card.path)
        except (OSError, ValueError, GitError) as exc:
            self.load_cards()
            self.set_status(str(exc), error=True)

    def new_card(self):
        if not self.worker and self.root:
            CardEditor(self).exec()

    def save_card(self, dialog, fields, section, note, chosen, card=None, status=None):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            path = card.path if card else self.adapter.new_card_path(self.root, fields["title"], section)
            imports = self.adapter.plan_materials(self.root, path, section, chosen, (self.root / ".git").exists())
            fields = fields.copy()
            links = [line for line in imports.links if line not in fields["sources"].splitlines()]
            fields["sources"] = "\n".join(filter(None, (fields["sources"], *links)))
            plan = (self.adapter.plan_edit(card, fields, note, status) if card else
                    self.adapter.plan_create(self.root, fields, section, note, path))
            plan = plan.add_materials(imports)
            if plan.empty:
                return True
            self.apply_plan(plan)
            if card and status and status != card.status:
                self.log_move(card, status)
            self.load_cards()
            self.set_status("Карточка сохранена в Markdown")
            self.tutorial_event("edit" if card else "create", path)
            return True
        except (OSError, ValueError, GitError) as exc:
            self.set_status(str(exc), error=True)
            QMessageBox.warning(dialog, "Сохранение карточки", str(exc))
            return False
        finally:
            QApplication.restoreOverrideCursor()

    def append_note(self, dialog, card, note):
        try:
            self.apply_plan(self.adapter.plan_note(card, note))
            self.load_cards()
            self.set_status("Запись добавлена в журнал")
            return self.known_cards[str(card.path)]
        except (OSError, ValueError, GitError) as exc:
            self.set_status(str(exc), error=True)
            QMessageBox.warning(dialog, "Журнал", str(exc))
            return None

    def log_move(self, card, status):
        relative = str(card.path.relative_to(self.root))
        moves = self.move_log.setdefault(relative, [])
        moves.append(timeline_label(f"Статус изменён: {TITLES[card.status]} → {TITLES[status]}."))
        self.move_log[relative] = moves[-50:]
        if self.tutorial:
            return
        self.settings.setValue(self.pending_key() + "/moves", json.dumps(self.move_log))
        self.settings.sync()

    def start_git(self, action):
        if self.worker or not self.root:
            return
        if self.tutorial:
            if action in {"commit", "push"}:
                self.set_status("Учебное сохранение выполнено" if action == "commit" else "Учебная отправка выполнена")
                self.tutorial_event(action)
            return
        try:
            if action == "pull" and not self.cloud_available():
                return
            if action == "push" and not self.cloud_available():
                raise ValueError("Включите облачную синхронизацию и укажите репозиторий в настройках.")
            if action in {"commit", "push"}:
                if not (self.root / ".git").exists():
                    git(self.root, "init", "-b", "main")
                if self.color_raw is None and self.section_colors:
                    self.persist_section_colors(self.section_colors)
        except (OSError, ValueError, GitError) as exc:
            self.set_status(str(exc), error=True)
            return
        self.worker = GitWorker(self.root, action, self.pending.copy(), self.login, self.token, self,
                                allow_local_default=action == "commit" and not self.cloud_available())
        self.update_controls()
        self.outcome = None
        self.transfer.show()
        self.git_progress({"pull": "Получаем изменения…", "commit": "Готовим коммит…", "push": "Сохраняем в облако…"}[action], -1)
        self.worker.progress.connect(self.git_progress, Qt.ConnectionType.QueuedConnection)
        self.worker.committed.connect(self.on_commit, Qt.ConnectionType.QueuedConnection)
        self.worker.result.connect(self.git_result, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self.end_git, Qt.ConnectionType.QueuedConnection)
        self.worker.start()

    @Slot(list, bool)
    def on_commit(self, paths, has_commit):
        for path in paths:
            self.pending.pop(path, None)
        self.to_push = self.to_push or has_commit
        self.save_pending()

    @Slot(str, int)
    def git_progress(self, message, value):
        self.set_status(message)
        self.transfer.setRange(0, 100 if value >= 0 else 0)
        if value >= 0:
            self.transfer.setValue(value)
        self.percent.setText(f"{value}%")
        self.percent.setVisible(value >= 0)

    @Slot(bool, str)
    def git_result(self, success, message):
        self.outcome = success, message

    @Slot()
    def end_git(self):
        worker = self.worker
        if worker is None:
            return
        worker.wait()
        action = worker.request[1]
        self.worker = None
        worker.deleteLater()
        success, message = self.outcome or (False, "Операция Git прервана.")
        if success and action == "push":
            self.to_push = False
            self.save_pending()
        self.transfer.hide()
        self.percent.hide()
        self.load_cards()
        if success and action == "pull" and self.color_raw is None and self.section_colors:
            try:
                self.persist_section_colors(self.section_colors)
            except (OSError, ValueError, GitError) as exc:
                success, message = False, str(exc)
        warnings = self.status_details
        details = "\n\n".join(filter(None, (message if not success else "", warnings)))
        self.set_status(message, error=not success, details=details)
        if self.close_after:
            if action != "push" and self.cloud_available() and (self.pending or self.to_push):
                self.start_git("push")
                return
            self.close_after = False
            if (success or action != "push") and not self.pending:
                self.force_close = True
                self.close()
            else:
                choice = QMessageBox.question(
                    self, "Сохранение при выходе", message + "\n\nЗакрыть приложение и повторить синхронизацию позже?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
                )
                if choice == QMessageBox.StandardButton.Yes:
                    self.force_close = True
                    self.close()

    def closeEvent(self, event):
        if self.settings_dialog is not None and self.settings_dialog.setup_worker is not None:
            event.ignore()
            return
        if self.settings_dialog is not None:
            self.settings_dialog.reject()
        if self.tutorial:
            self.tutorial["directory"].cleanup()
            event.accept()
        elif self.force_close:
            event.accept()
        elif self.worker:
            event.ignore()
            self.close_after = True
        elif self.pending or (self.to_push and self.cloud_available()):
            event.ignore()
            self.close_after = True
            self.start_git("push" if self.cloud_available() else "commit")
        else:
            event.accept()

def main():
    parser = argparse.ArgumentParser(description="Доска задач для локальной Markdown-базы")
    parser.add_argument("--base", help="Корневая папка базы для этого запуска")
    parser.add_argument("--initial-base", help="Папка по умолчанию при отсутствии настроенной базы")
    parser.add_argument("--transfer-welcome", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("MD Kanban")
    app.setOrganizationName("MD Kanban")
    app.setDesktopFileName("md-kanban")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("md-kanban.png"))))
    install_theme(app)
    initial = options.initial_base if not QSettings().value("root", "") else None
    window = Board(options.base or initial, transfer_welcome=options.transfer_welcome)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
