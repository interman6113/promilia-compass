"""Select the independent exploration layers in the companion window."""
from __future__ import annotations

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPalette
from PyQt5.QtWidgets import (QAbstractItemView, QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
                             QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from atlas import ELEMENT_LAYERS, FACE_LAYERS, REGIONS, TENT_LAYERS
from ink import layer_icon, portrait_pixmap
from ui_theme import TEXT, MUTED, ACCENT
from layers import ELEMENTS, GROUPS, JOBS, REPEATABLE

TENT_TERMS = ("帳篷", "帳棚", "遊樂園", "綠勾")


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
        if item and (not item.flags() & Qt.ItemIsUserCheckable or
                     (self.columnAt(event.x())==2 and self.itemWidget(item,2))):
            event.accept()
            return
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
    resetDone = pyqtSignal(str,str)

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
        self.search.setPlaceholderText("搜尋名稱，或輸入「帳篷」找可辨認綠勾的點")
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
        row.addSpacing(70)
        v.addLayout(row)
        tree = self.tree = LayerTree()
        tree.setColumnCount(3)
        tree.setHeaderHidden(True)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, tree.header().Stretch)
        tree.setColumnWidth(1,102)
        tree.setColumnWidth(2,66)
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
        self.sections = {}
        self.reset_buttons = {}
        self.sizes = {}
        self.busy = True
        for kind in (*REPEATABLE, *(k for k in GROUPS if k not in REPEATABLE)):
            codes = self.index.groups.get(kind,())
            if not codes:
                continue
            once = kind not in REPEATABLE
            if once not in self.sections:
                heading = "一次性探索　·　圖示判定或手動確認" if once else "可重複探索　·　經過自動打勾"
                section = QTreeWidgetItem(tree, [heading])
                section.setFirstColumnSpanned(True)
                section.setFlags(Qt.ItemIsEnabled)
                section.setForeground(0,QColor(ACCENT))
                self.sections[once] = section
            parent = QTreeWidgetItem(tree, [GROUPS[kind]])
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
                elif key in TENT_LAYERS:
                    item.setIcon(0,layer_icon("tent"))
                    item.setToolTip(0,title+"\n經過時看清帳篷綠勾就會記錄。重疊的挑戰和獎勵寶箱會一起記錄。")
                elif key in FACE_LAYERS:
                    item.setIcon(0,layer_icon("umi" if key=="wu" else "element"))
                    face = "白色長臉" if key=="wu" else "白色圓臉"
                    item.setToolTip(0,title+f"\n靠近時連續確認沒有{face}就會記錄，即使沒選此分類。")
                if key in self.index.once:
                    reset=QPushButton("重置")
                    reset.setObjectName("resetLayer")
                    reset.setCursor(Qt.PointingHandCursor)
                    reset.setAccessibleName(f"重置本區的{name}")
                    reset.clicked.connect(lambda _checked, code=key:self.reset_one(code))
                    tree.setItemWidget(item,2,reset)
                    self.reset_buttons[key]=reset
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
        self.help = QLabel()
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
            if key in self.reset_buttons:
                button=self.reset_buttons[key]
                done=len(points)-remaining
                button.setEnabled(bool(done))
                button.setToolTip(f"重置{REGIONS[zone].name}的「{self.index.names[key]}」已完成 {done} 筆"
                                  if done else "本區沒有可重置的進度")
        self.filter(self.search.text(),expand=False)
        self.update_totals()
        self.busy = False
        self.refresh()

    def show_progress(self):
        # Jump to the first selected item with progress instead of showing
        # the entire collapsed tree behind the progress management button.
        selected=[k for k in self.chosen() if k in self.reset_buttons]
        if selected:
            key=next((k for k in selected if self.reset_buttons[k].isEnabled()),selected[0])
            item=self.items[key]
            item.parent().setExpanded(True)
            self.tree.scrollToItem(item,QAbstractItemView.PositionAtCenter)

    def reset_one(self, code):
        zone=self.zone
        keys=self.book.locked_in_layer(zone,code)
        if not keys:
            return
        name=self.index.names[code]
        box=QMessageBox(self)
        box.setWindowTitle("重置一次性探索")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"重置「{REGIONS[zone].name}」的「{name}」？")
        box.setInformativeText(f"只清除這個細項已完成的 {len(keys)} 筆記錄。其他分類和地圖會保留。重置後無法復原。")
        cancel=box.addButton("取消",QMessageBox.RejectRole)
        reset=box.addButton("確認重置",QMessageBox.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec_()
        confirmed=box.clickedButton() is reset
        box.deleteLater()
        if confirmed and self.book.reset_layer(zone,code,keys):
            self.load(self.zone,preserve=True)
            self.resetDone.emit(zone,code)
            self.note.setText(f"已重置「{REGIONS[zone].name}」的「{name}」。其餘進度已保留。")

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
            self.help.setText("按左側箭頭展開細項。一次性進度只可逐項重置，刷新會保留。")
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
        group = TENT_LAYERS if needle in TENT_TERMS else {
            "元素解謎":ELEMENT_LAYERS, "圖示消失":FACE_LAYERS, "屋咪":{"wu"}
        }.get(needle)
        element,job=self.filters.criteria()
        for kind, parent in self.parents.items():
            section=self.sections[kind not in REPEATABLE]
            matches = not needle or needle in GROUPS[kind].casefold() or needle in section.text(0)
            visible = False
            for key in self.index.groups[kind]:
                item = self.items[key]
                show = key in group if group else matches or needle in item.text(0).casefold()
                if kind=="kibo":
                    show = show and self.index.matches_kibo(key,element,job)
                item.setHidden(not show)
                visible |= show
            active=kind=="kibo" and bool(element or job) and not group
            parent.setHidden(not visible and not active)
            if expand:
                parent.setExpanded(active or bool(needle and visible))
        for once, section in self.sections.items():
            section.setHidden(not any(not parent.isHidden() for kind,parent in self.parents.items()
                                      if (kind not in REPEATABLE)==once))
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
