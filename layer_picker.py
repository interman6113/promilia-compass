"""Select the independent exploration layers in the companion window."""
from __future__ import annotations

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPalette
from PyQt5.QtWidgets import (QAbstractItemView, QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
                             QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from atlas import REGIONS
from ink import layer_icon, portrait_pixmap
from ui_theme import TEXT, MUTED
from layers import ELEMENTS, GROUPS, JOBS


class KiboFilters(QWidget):
    """Two single-choice rows. Both conditions apply, with no effect on visits."""
    changed = pyqtSignal()

    def __init__(self, index):
        super().__init__()
        self.setObjectName("filterRows")
        box=QVBoxLayout(self)
        box.setContentsMargins(0,0,0,0)
        box.setSpacing(5)
        self.elements=self._row(box,"屬性",ELEMENTS,index.elements)
        self.jobs=self._row(box,"家園工種",{v:v for v in JOBS},{})

    def _row(self,box,title,options,images):
        row=QHBoxLayout()
        row.setSpacing(3)
        label=QLabel(title)
        label.setFixedWidth(51)
        row.addWidget(label)
        group=QButtonGroup(self)
        choices={}
        for key,name in ({"":"全部"}|options).items():
            button=QPushButton(name)
            button.setAccessibleName(title+" "+name)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
            button.setFixedHeight(28)
            if images.get(key):
                pic=portrait_pixmap(images[key])
                if pic is not None:
                    button.setIcon(QIcon(pic))
            button.clicked.connect(lambda checked:self.changed.emit())
            choices[key]=button
            group.addButton(button)
            row.addWidget(button,1)
        choices[""].setChecked(True)
        box.addLayout(row)
        return choices

    def resizeEvent(self,event):
        size=12 if event.size().width()<490 else 17
        for button in self.elements.values():
            button.setIconSize(QSize(size,size))
        super().resizeEvent(event)

    def criteria(self):
        return tuple(next(key for key,button in row.items() if button.isChecked())
                     for row in (self.elements,self.jobs))

    def reset(self):
        self.elements[""].setChecked(True)
        self.jobs[""].setChecked(True)


class LayerTree(QTreeWidget):
    """Make the whole row a check target. Leave the disclosure arrow to Qt."""
    def mousePressEvent(self, event):
        item = self.itemAt(event.pos())
        if (item and event.button()==Qt.LeftButton
                and event.pos().x() >= self.visualItemRect(item).left()):
            self.setCurrentItem(item)
            item.setCheckState(0, Qt.Unchecked if item.checkState(0)==Qt.Checked else Qt.Checked)
            event.accept()
            return
        super().mousePressEvent(event)


class LayerPicker(QWidget):
    applied = pyqtSignal(object)
    dismissed = pyqtSignal()

    def __init__(self, book):
        super().__init__()
        self.book = book
        self.index = book.catalog
        self.zone = book.settings["zone"]
        v = QVBoxLayout(self)
        v.setContentsMargins(17,14,17,15)
        v.setSpacing(8)
        heading = QHBoxLayout()
        back = QPushButton("取消")
        back.setToolTip("回到地圖，保留原來的選擇")
        back.clicked.connect(self.dismissed)
        heading.addWidget(back)
        title = QLabel("其他探索")
        title.setObjectName("heading")
        heading.addWidget(title)
        heading.addStretch()
        clear = QPushButton("清除選擇")
        clear.setToolTip("只取消勾選，不清除進度")
        clear.clicked.connect(self.clear)
        heading.addWidget(clear)
        v.addLayout(heading)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        self.search = QLineEdit()
        palette = self.search.palette()
        palette.setColor(QPalette.PlaceholderText, QColor(MUTED))
        self.search.setPalette(palette)
        self.search.setPlaceholderText("搜尋機關、寶箱、採集物或奇波名稱")
        self.search.setAccessibleName("搜尋圖層")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        v.addWidget(self.search)
        self.filters=KiboFilters(self.index)
        self.filters.hide()
        self.filters.changed.connect(self.filter_kibo)
        v.addWidget(self.filters)
        self._ordered_for=None
        self._filtering=False
        row = QHBoxLayout()
        self.region = QLabel()
        self.region.setObjectName("section")
        row.addWidget(self.region)
        row.addStretch()
        counts = QLabel("未訪 / 總數")
        counts.setObjectName("hint")
        row.addWidget(counts)
        v.addLayout(row)
        tree = self.tree = LayerTree()
        tree.setColumnCount(2)
        tree.setHeaderHidden(True)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, tree.header().Stretch)
        tree.setColumnWidth(1,112)
        tree.setIconSize(QSize(30,30))
        tree.setIndentation(18)
        tree.setUniformRowHeights(True)
        tree.setSelectionMode(QAbstractItemView.NoSelection)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tree.setFocusPolicy(Qt.StrongFocus)
        tree.setAccessibleName("可複選導航分類")
        tree.setMinimumHeight(106)
        v.addWidget(tree,1)
        self.items = {}
        self.parents = {}
        self.sizes = {}
        self.busy = True
        for kind, title in GROUPS.items():
            codes = self.index.groups.get(kind,())
            if not codes:
                continue
            parent = QTreeWidgetItem(tree, [title])
            parent.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            parent.setCheckState(0,Qt.Unchecked)
            parent.setIcon(0,layer_icon(kind))
            parent.setTextAlignment(1,Qt.AlignRight | Qt.AlignVCenter)
            f = parent.font(0)
            f.setWeight(QFont.DemiBold)
            parent.setFont(0,f)
            parent.setForeground(0,QColor(TEXT))
            parent.setToolTip(0,"勾選整類，或按左側箭頭展開細項")
            if kind=="kibo":
                parent.setToolTip(0,"按左側箭頭展開屬性和家園工種，點整列勾選符合條件的奇波")
            self.parents[kind] = parent
            for key in codes:
                name = self.index.names[key]
                family = self.index.families[key]
                title = f"{family} · {name}" if family else name
                item = QTreeWidgetItem(parent,[title])
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(0,Qt.Unchecked)
                item.setTextAlignment(1,Qt.AlignRight | Qt.AlignVCenter)
                item.setToolTip(0,title)
                if kind in ("kibo","boss"):
                    item.setIcon(0,layer_icon(kind,self.index.portraits.get(key,b"")))
                if key in self.index.traits:
                    elements,jobs=self.index.traits[key]
                    item.setToolTip(0,title+"　"+"／".join(ELEMENTS[k] for k in ELEMENTS if k in elements)+
                                    "\n家園工種　"+"、".join(k for k in JOBS if k in jobs))
                self.items[key] = item
        tree.itemChanged.connect(self.on_change)
        tree.itemExpanded.connect(self.on_expansion)
        tree.itemCollapsed.connect(self.on_expansion)
        if not self.parents:
            self.search.setEnabled(False)
            self.search.setPlaceholderText("未載入本機分類索引，蛋點和星彩仍可使用")
        self.summary = QLabel()
        self.summary.setObjectName("section")
        self.summary.setTextFormat(Qt.PlainText)
        v.addWidget(self.summary)
        self.help = QLabel("點整列勾選，按左側箭頭展開細項。靠近就算已訪，按 Ctrl + F7 復原。")
        self.help.setWordWrap(True)
        self.help.setObjectName("hint")
        v.addWidget(self.help)
        self.apply = QPushButton("開始探索")
        self.apply.setObjectName("primary")
        self.apply.setMinimumHeight(39)
        self.apply.clicked.connect(self.accept)
        v.addWidget(self.apply)
        self.busy = False

    def load(self, zone, preserve=False):
        self.busy = True
        self.zone = zone
        if not preserve:
            self.filters.reset()
            self.search.clear()
            self.tree.collapseAll()
            self.filters.hide()
            self.tree.scrollToTop()
        if self._ordered_for!=zone:
            self._ordered_for=zone
            for kind in ("kibo","boss"):
                parent=self.parents.get(kind)
                if parent is not None:
                    order=sorted(self.index.groups[kind],key=lambda k:not self.index.by_layer[zone].get(k))
                    parent.takeChildren()
                    parent.addChildren([self.items[k] for k in order])
        checked = set(self.book.zones[zone]["checked"])
        chosen = set(self.chosen() if preserve else self.book.settings["layers"])
        self.apply.setText("套用選擇" if self.book.has_layers else "開始探索")
        self.note.setText("調整分類會保留已訪進度。按「取消」維持目前的探索目標。"
                          if self.book.has_layers else
                          "開始探索會暫停原本的跑圖組合。隨時可切回，進度會保留。")
        for key, item in self.items.items():
            points = self.index.by_layer[zone].get(key,())
            remaining = sum(s.key not in checked for s in points)
            self.sizes[key] = (remaining,len(points))
            item.setText(1,f"{remaining} / {len(points)}" if points else "本區無")
            item.setForeground(1,QColor(TEXT if remaining else MUTED))
            item.setCheckState(0,Qt.Checked if key in chosen else Qt.Unchecked)
        self.filter(self.search.text(),expand=False)
        self.update_totals()
        self.busy = False
        self.refresh()

    def chosen(self):
        return [key for key,item in self.items.items() if item.checkState(0)==Qt.Checked]

    def update_totals(self):
        for kind,parent in self.parents.items():
            sizes = [self.sizes[key] for key in self.index.groups[kind] if not self.items[key].isHidden()]
            parent.setText(1,f"{sum(s[0] for s in sizes)} / {sum(s[1] for s in sizes)}")
            parent.setForeground(1,QColor(MUTED))
        match = any(not group.isHidden() for group in self.parents.values())
        hint = "可複選" if match or not self.search.text() else "找不到符合的名稱"
        if not self.filters.isHidden():
            visible=[k for k in self.index.groups["kibo"] if not self.items[k].isHidden()]
            local=sum(bool(self.sizes[k][1]) for k in visible)
            hint=f"本區符合 {local} 種奇波" if visible else "沒有符合的奇波"
            self.help.setText("勾選「奇波出沒」可全選符合條件的奇波。切換篩選會保留勾選。")
        else:
            self.help.setText("點整列勾選。按奇波左側箭頭，可依屬性和家園工種篩選。")
        self.region.setText(REGIONS[self.zone].name+"  ·  "+hint)

    def on_expansion(self,item):
        if self._filtering or self.busy or item is not self.parents.get("kibo") or not self.index.traits:
            return
        self.filters.setVisible(item.isExpanded())
        if item.isExpanded():
            self.tree.scrollToItem(item,QAbstractItemView.PositionAtTop)
            self.update_totals()
        else:
            self.filters.reset()
            self.filter(self.search.text(),expand=False)

    def filter_kibo(self):
        self.filter(self.search.text(),expand=False)
        self.tree.scrollToItem(self.parents["kibo"],QAbstractItemView.PositionAtTop)

    def filter(self, text, expand=True):
        self._filtering=True
        needle = text.strip().casefold()
        element,job=self.filters.criteria()
        for kind, parent in self.parents.items():
            matches = not needle or needle in GROUPS[kind].casefold()
            visible = False
            for key in self.index.groups[kind]:
                item = self.items[key]
                show = matches or needle in item.text(0).casefold()
                if kind=="kibo":
                    show = show and self.index.matches_kibo(key,element,job)
                item.setHidden(not show)
                visible |= show
            active=kind=="kibo" and bool(element or job)
            parent.setHidden(not visible and not active)
            if expand:
                parent.setExpanded(active or bool(needle and visible))
        kibo=self.parents.get("kibo")
        self.filters.setVisible(bool(self.index.traits and kibo and kibo.isExpanded() and not kibo.isHidden()))
        self._filtering=False
        if not self.busy:
            self.update_totals()
            self.refresh()

    def on_change(self,item,column):
        if self.busy or column:
            return
        if not item.parent():
            self.busy = True
            state = item.checkState(0)
            for i in range(item.childCount()):
                child = item.child(i)
                if not child.isHidden():
                    child.setCheckState(0,state)
            self.busy = False
        self.refresh()

    def refresh(self):
        if self.busy:
            return
        self.busy = True
        chosen = set(self.chosen())
        for group,parent in self.parents.items():
            visible = [k for k in self.index.groups[group] if not self.items[k].isHidden()]
            count = sum(k in chosen for k in visible)
            parent.setCheckState(0,Qt.Unchecked if not count else
                                 Qt.Checked if count==len(visible) else Qt.PartiallyChecked)
        left = sum(self.sizes[k][0] for k in chosen)
        total = sum(self.sizes[k][1] for k in chosen)
        self.apply.setEnabled(bool(chosen))
        hidden = sum(self.items[k].isHidden() or self.items[k].parent().isHidden() for k in chosen)
        extra = f"（含篩選外 {hidden} 項）" if hidden else ""
        text = f"已選 {len(chosen)} 項{extra}  ·  本區未訪 {left} / {total}"
        if not chosen:
            text = "請至少選一項。清除選擇會保留記錄。"
        elif not total:
            text = "本區沒有這些點位。切換地區後再導航。"
        self.summary.setText(text)
        self.busy = False

    def clear(self):
        self.busy = True
        for item in self.items.values():
            item.setCheckState(0, Qt.Unchecked)
        self.busy = False
        self.refresh()

    def accept(self):
        self.applied.emit(self.chosen())
