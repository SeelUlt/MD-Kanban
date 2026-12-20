"""Searchable nonmodal list for selecting and managing a card's tags."""
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                              QPushButton, QScrollArea, QVBoxLayout, QWidget)
from tag_values import RESERVED, split_tags, tag_key, unique_tags, valid_tag

class TagPicker(QPushButton):
    textChanged = Signal(str)

    def __init__(self,parent,board,value="",section=None):
        super().__init__(parent)
        self.board=board
        self.section=section
        self.multiple=board.adapter.multiple_tags
        self.raw=""
        self.popup=None
        self.setObjectName("tagPicker")
        self.setAccessibleName("Теги")
        self.setAutoDefault(False)
        self.setDefault(False)
        self.setText(value)
        self.clicked.connect(self.open_popup)

    def text(self):
        return self.raw

    def setText(self,value):
        self.raw=value
        compact=value.strip()
        if not compact and self.section:
            fallback=self.board.adapter.suggested_tag(self.section)
            compact=f"Из раздела: {fallback}" if fallback else ""
        super().setText((compact or "Выбрать теги") + "  ▾")
        self.setToolTip(compact or "Поиск, выбор и создание тегов")
        self.textChanged.emit(value)

    def setReadOnly(self,readonly):
        self.setEnabled(not readonly)

    def select_tag(self,name,enabled=True):
        if tag_key(name) in RESERVED:
            return
        selected=split_tags(self.raw,self.multiple)
        selected=[t for t in selected if tag_key(t)!=tag_key(name)]
        if enabled:
            selected=unique_tags([*selected,name]) if self.multiple else [name]
        self.setText(", ".join(selected) if self.multiple else (selected[0] if selected else ""))
        if self.popup and self.popup.isVisible():
            self.rebuild()

    def create_tag(self):
        name=self.search.text().strip()
        if not valid_tag(name) or not self.board.adapter.accepts_tag(name):
            return
        self.board.register_tag(name)
        self.search.clear()
        self.select_tag(name)
        self.search.setFocus()

    def open_popup(self):
        if self.popup and self.popup.isVisible():
            self.popup.close()
            return
        popup=QFrame(self,Qt.WindowType.Popup)
        popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.popup=popup
        popup.destroyed.connect(lambda: setattr(self,"popup",None))
        popup.setObjectName("tagPopup")
        popup.setStyleSheet(
            "QFrame#tagPopup { background: #f9fcff; border: 1px solid #b7cde0; border-radius: 12px; }"
            "QLineEdit#tagSearch { background: #ffffff; border: 1px solid #bed3e4; border-radius: 8px; padding: 5px 8px; }")
        box=QVBoxLayout(popup)
        box.setContentsMargins(8,8,8,8)
        box.setSpacing(6)
        self.search=QLineEdit(popup,objectName="tagSearch")
        self.search.setPlaceholderText("Поиск тегов")
        self.search.setAccessibleName("Поиск тегов")
        self.search.textChanged.connect(self.rebuild)
        self.search.returnPressed.connect(self.create_tag)
        box.addWidget(self.search)
        scroll=QScrollArea(popup)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.rows=QWidget(scroll)
        self.rows_layout=QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(1,1,1,1)
        self.rows_layout.setSpacing(3)
        scroll.setWidget(self.rows)
        box.addWidget(scroll)
        self.create=QPushButton("Создать тег",popup,objectName="createTag")
        self.create.setAutoDefault(False)
        self.create.clicked.connect(self.create_tag)
        box.addWidget(self.create)
        self.rebuild()
        screen=self.screen().availableGeometry()
        width=min(max(290,self.width()),screen.width())
        height=min(325,screen.height())
        popup.resize(width,height)
        pos=self.mapToGlobal(QPoint(0,self.height()+3))
        px=max(screen.left(),min(pos.x(),screen.right()-width+1))
        py=pos.y() if pos.y()+height<=screen.bottom()+1 else max(screen.top(),self.mapToGlobal(QPoint(0,0)).y()-height-3)
        popup.move(px,py)
        popup.show()
        self.search.setFocus()

    def rebuild(self):
        if not self.popup:
            return
        while self.rows_layout.count():
            item=self.rows_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        selected=split_tags(self.raw,self.multiple)
        keys={tag_key(t) for t in selected}
        tags=unique_tags([*self.board.available_tags(),*selected])
        query=self.search.text().strip()
        found={tag_key(t) for t in tags}
        make=bool(query and tag_key(query) not in found and valid_tag(query)
                  and self.board.adapter.accepts_tag(query))
        self.create.setVisible(make)
        if make:
            self.create.setText("Создать «"+query+"»")
        elif query and tag_key(query) not in found:
            self.search.setToolTip("Такое имя тега не поддерживается выбранным форматом базы.")
        else:
            self.search.setToolTip("")
        for name in sorted(tags,key=tag_key):
            key=tag_key(name)
            if tag_key(query) not in key:
                continue
            row=QWidget(self.rows)
            line=QHBoxLayout(row)
            line.setContentsMargins(4,1,3,1)
            tick=QCheckBox(row)
            tick.setAccessibleName(name)
            tick.setChecked(key in keys)
            tick.setEnabled(key not in RESERVED)
            tick.toggled.connect(lambda checked,t=name:self.select_tag(t,checked))
            line.addWidget(tick)
            chip=QLabel(name,row)
            chip.setTextFormat(Qt.TextFormat.PlainText)
            color=QColor(self.board.tag_color(name)).lighter(153).name()
            chip.setStyleSheet(f"QLabel {{ background: {color}; color: #172f49; border-radius: 5px; padding: 3px 7px; }}")
            line.addWidget(chip)
            line.addStretch()
            more=QPushButton("⋯",row)
            more.setAutoDefault(False)
            more.setToolTip(f"Цвет тега «{name}»")
            more.clicked.connect(lambda _checked=False,t=name:self.choose_color(t))
            line.addWidget(more)
            self.rows_layout.addWidget(row)
        self.rows_layout.addStretch()

    def choose_color(self,tag):
        if self.popup:
            self.popup.close()
        self.board.change_tag_color(tag,self)
