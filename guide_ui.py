"""Read-only, in-app field guide. Only the small toolbar receives clicks over the game."""
from __future__ import annotations

from collections import Counter,defaultdict
from html import escape
import time

from PyQt5.QtCore import Qt, QSize, QTimer, QRect, QRectF, QUrl
from PyQt5.QtGui import (QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen,
                         QIcon, QPixmap, QDesktopServices)
from PyQt5.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QDialog, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QStackedWidget, QStyledItemDelegate, QStyle, QTableWidget, QTableWidgetItem,
    QTextBrowser, QVBoxLayout, QWidget)

from desktop import user, client, game_window, is_visible_game, place_top
from guide_data import (Feeding, GROUPS, QUALITIES, SITE, SKILLS, TYPES, ZONES, code, effects,
                        guide, plain, search_factor, search_pet, skill_text)
from layers import ELEMENTS
from ui_theme import STYLE, BASE, CONTROL, TEXT, MUTED, ACCENT


SHEET=STYLE+"""
QDialog#guide { border: 1px solid #525960; }
QLabel#name { font-size: 22px; font-weight: bold; }
QLabel#small { font-size: 12px; color: #b4bac2; }
QPushButton#tab { padding: 6px 9px; }
QPushButton#pick { padding: 5px 7px; font-size: 13px; font-weight: 500; }
QPushButton#pick:checked { background: #7addb8; color: #17191c; font-weight: bold; }
QPushButton#text { background: transparent; color: #7addb8; padding: 2px 5px; font-size: 13px; }
QListWidget, QTableWidget, QTextBrowser { border: none; outline: none; background: #17191c; }
QTextBrowser { font-size: 15px; }
QListWidget::item { border-radius: 5px; padding: 3px 6px; }
QListWidget::item:selected { background: #292c30; color: #7addb8; }
QListWidget::item:hover { background: #292c30; }
QHeaderView::section {
  background: #292c30; color: #f1f3f5; border: none; padding: 7px 10px; font-weight: 600;
}
QFrame#divider { background: #292c30; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: #17191c; }
QTableWidget { font-size: 14px; }
QTableWidget QHeaderView { min-height: 35px; }
QScrollBar:horizontal {height: 8px; background: #17191c;}
QScrollBar::handle:horizontal {background: #b4bac2; border-radius: 3px;}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {width:0;}
"""


def row(spacing=8):
    box=QHBoxLayout()
    box.setSpacing(spacing)
    box.setContentsMargins(0,0,0,0)
    return box


def label(text, name="hint"):
    q=QLabel(text)
    q.setObjectName(name)
    q.setTextFormat(Qt.PlainText)
    return q


def action(text, callback, style="text"):
    b=QPushButton(text)
    b.setAutoDefault(False)
    b.setObjectName(style)
    b.clicked.connect(lambda checked:callback())
    b.setCursor(Qt.PointingHandCursor)
    return b


def choices(parent, entries, callback, style="pick"):
    w=QWidget(parent)
    line=row(5)
    w.setLayout(line)
    group=QButtonGroup(w)
    buttons={}
    for key,text in entries:
        b=action(text,lambda k=key:callback(k),style)
        b.setCheckable(True)
        group.addButton(b)
        line.addWidget(b,1)
        buttons[key]=b
    next(iter(buttons.values())).setChecked(True)
    w.buttons=buttons
    return w


def search_box(text):
    edit=QLineEdit()
    edit.setPlaceholderText(text)
    edit.setAccessibleName(text)
    edit.setClearButtonEnabled(True)
    return edit


class FactorCell(QStyledItemDelegate):
    """Render a two-line label and wrap Chinese effects without elision."""
    flags=Qt.TextWordWrap|Qt.AlignVCenter|Qt.AlignLeft

    def paint(self,painter,option,index):
        first=index.column()==0
        main,sub,applied=index.data(Qt.UserRole)
        painter.save()
        box=option.rect
        painter.setClipRect(box)
        if option.state & QStyle.State_MouseOver:
            painter.fillRect(box,QColor(CONTROL))
        painter.setPen(QColor(CONTROL))
        painter.drawLine(box.bottomLeft(),box.bottomRight())
        if not first:
            painter.drawLine(box.topLeft(),box.bottomLeft())
        rect=box.adjusted(11,5,-10,-5)
        f=QFont(option.font)
        f.setBold(first or applied)
        painter.setFont(f)
        painter.setPen(QColor(ACCENT if applied else TEXT))
        if first:
            info,_,extra=sub.partition("\n")
            top=rect.center().y()-(29 if extra else 20)
            painter.drawText(rect.left(),top,rect.width(),24,Qt.AlignVCenter,main)
            f.setBold(False)
            f.setPixelSize(12)
            painter.setFont(f)
            painter.setPen(QColor(MUTED))
            painter.drawText(rect.left(),top+22,rect.width(),19,Qt.AlignVCenter,info)
            if extra:
                painter.drawText(rect.left(),top+41,rect.width(),19,Qt.AlignVCenter,extra)
        elif sub:
            f.setPixelSize(12)
            fm=QFontMetrics(f)
            tw=fm.horizontalAdvance(sub)+16
            painter.setFont(f)
            painter.setPen(QColor(ACCENT if applied else MUTED))
            painter.drawText(rect.left(),rect.top(),tw,rect.height(),Qt.AlignVCenter,sub)
            rect.adjust(tw,0,0,0)
            painter.setFont(option.font)
            painter.setPen(QColor(ACCENT if applied else TEXT))
            painter.drawText(rect,self.flags,main)
        else:
            painter.drawText(rect,self.flags,main)
        painter.restore()


class FactorPage(QWidget):
    def __init__(self,data):
        super().__init__()
        self.data=data
        self.category=""
        self.active=()
        self.entries=()
        self._width=-1
        v=QVBoxLayout(self)
        v.setContentsMargins(0,0,0,0)
        v.setSpacing(11)
        counts=Counter(x["g"] for x in data.factors.values())
        entries=[("",f"全部  {len(data.factors)}")]
        entries.extend((key,f"{title}  {counts[key]}") for key,title in GROUPS.items())
        self.groups=choices(self,entries,self.filter_group)
        v.addWidget(self.groups)
        bar=row(12)
        self.query=search_box("搜尋因子、效果、因子果或範例奇波")
        self.query.textChanged.connect(self.populate)
        bar.addWidget(self.query,1)
        self.count=label("")
        bar.addWidget(self.count)
        v.addLayout(bar)
        self.table=t=QTableWidget(0,4)
        t.setAccessibleName("因子品質效果對照")
        t.setHorizontalHeaderLabels(["因子",*QUALITIES])
        t.verticalHeader().hide()
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        t.horizontalHeader().setSectionsClickable(False)
        t.setItemDelegate(FactorCell(t))
        t.setShowGrid(False)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.setMouseTracking(True)
        self.empty=label("找不到符合的因子，請換個關鍵字或切換分類。")
        self.empty.setAlignment(Qt.AlignCenter)
        v.addWidget(t,1)
        v.addWidget(self.empty,1)
        self.legend=label("", "small")
        v.addWidget(self.legend)
        self.populate()

    def filter_group(self,key):
        self.category=key
        self.groups.buttons[key].setChecked(True)
        self.populate()

    def open_all(self):
        self.category=""
        self.groups.buttons[""].setChecked(True)
        if self.query.text():
            self.query.clear()
        else:
            self.populate()

    def observe(self,feeding):
        if feeding.slots!=self.active:
            self.active=feeding.slots
            self.populate(preserve=True)

    def populate(self,*_,preserve=False):
        t=self.table
        top=t.verticalScrollBar().value() if preserve else 0
        held=defaultdict(set)
        for slot in self.active:
            held[slot.name].add(slot.grade)
        q=self.query.text()
        self.entries=sorted((x for x in self.data.factors.values()
                             if (not self.category or self.category==x["g"]) and search_factor(x,q)),
                            key=lambda f:tuple(GROUPS).index(f["g"]))
        self.count.setText(f"{len(self.entries)} 種")
        self.legend.setText("✓ 目前持有的因子與品質（依畫面辨識）　·　單一效果橫跨三欄"
                            if held else "單一效果橫跨三欄　·　先天因子的奇波僅為範例")
        t.setUpdatesEnabled(False)
        t.clearSpans()
        t.clearContents()
        t.setRowCount(len(self.entries))
        for r,item in enumerate(self.entries):
            kind=GROUPS[item["g"]]
            name=item["n"]
            info=kind+" · "+TYPES.get(item["t"],"")
            extra=item.get("fruit","")
            if item.get("pet") and item["pet"][1]:
                extra="例  "+item["pet"][1]
            if extra:
                info+="\n"+extra
            details=effects(item)
            def cell(col,main,sub,applied,tip):
                i=QTableWidgetItem(main)
                i.setData(Qt.UserRole,(main,sub,applied))
                i.setToolTip(tip)
                i.setData(Qt.AccessibleTextRole, " ".join((main,sub)))
                t.setItem(r,col,i)
            cell(0,("✓ " if name in held else "")+name,info,name in held,
                 name+"\n"+info)
            if len(details)==1:
                t.setSpan(r,1,1,3)
            for j,(grade,text) in enumerate(details,1):
                applied=name in held and (grade in held[name] or len(details)==1)
                cell(j,text,grade if len(details)==1 else "",applied,name+" · "+grade+"\n"+text)
        self._width=-1
        self.empty.setVisible(not self.entries)
        t.setVisible(bool(self.entries))
        self.reflow()
        t.verticalScrollBar().setValue(top)
        t.setUpdatesEnabled(True)

    def reflow(self):
        t=self.table
        w=t.viewport().width()
        if w==self._width or w<240:
            return
        self._width=w
        head=max(116,min(150,w//5))
        width=(w-head)//3
        for j,size in enumerate((head,width,width,w-head-2*width)):
            t.setColumnWidth(j,size)
        f=QFont(t.font())
        f.setBold(True)
        fm=QFontMetrics(f)
        for r,item in enumerate(self.entries):
            col=w-head-106 if len(item["fx"])==1 else width-24
            height=max(fm.boundingRect(QRect(0,0,max(15,col),5000),Qt.TextWordWrap,txt).height()
                       for txt in item["fx"])
            t.setRowHeight(r,max(74 if item.get("pet") or item.get("fruit") else 60,height+22))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        QTimer.singleShot(0,self.reflow)


SECTIONS=(("overview","概覽"),("skills","技能"),("soul","源脈"),("world","進化與出沒"))
STAGES=("Ⅰ","Ⅱ","Ⅲ","Ⅳ","Ⅴ","Ⅵ")


def _text(value):
    return escape(plain(value)).replace("\n","<br>")


def element(pet):
    return "、".join(ELEMENTS.get(v,v) for v in pet.get("el",[]))


def details_html(data,pet,section,level=1,stage=0):
    """Build a local rich text document. Everything from the catalog is plain text."""
    parts=["<style>p {margin: 0 0 10px;} h3 {font-size: 15px; margin: 9px 0 5px;"
           f"color: {ACCENT};}}</style>"]
    def heading(text):
        parts.append(f"<h3>{_text(text)}</h3>")
    def para(text):
        parts.append(f"<p>{_text(text)}</p>")
    def fact(title,value):
        if value:
            parts.append(f'<p><span style="color:{MUTED}">{_text(title)}　</span>{_text(value)}</p>')
    def costs(items,echo=0):
        names=[f"{i['n']} × {i['c']:,}" for i in items]
        if echo:
            names.append(f"{pet['soul'][1]['n']} × {echo}")
        return "、".join(names)
    def attrs(values,sk=0):
        items=[f"{k} +{v}" for k,v in values]
        if sk:
            items.append(f"技能等級 +{sk}")
        return "　".join(items)
    if section=="overview":
        fact("種族","　·　".join(v for v in (pet.get("race"),pet.get("stage")) if v))
        fact("體型","　·　".join(v for v in (pet.get("size"),pet.get("h"),pet.get("feat")) if v))
        fact("家園工種","、".join(pet.get("work",[])) or "無")
        for t in pet.get("traits",[]):
            heading("特性　"+t["n"])
            para(t["d"])
        if pet.get("desc"):
            heading("圖鑑介紹")
            para(pet["desc"])
    elif section=="skills":
        for s in pet.get("skills",[]):
            heading(s["n"])
            fact(SKILLS.get(s["k"],"技能"),
                 "　·　".join(v for v in (ELEMENTS.get(s.get("el")),f"Lv. {level}") if v))
            para(skill_text(s,level))
        if not pet.get("skills"):
            para("圖鑑暫無技能資料。")
    elif section=="soul":
        s=data.souls.get(pet["soul"][0]) if pet.get("soul") else None
        if not s:
            para("圖鑑暫無源脈資料。")
        elif stage==5:
            heading("階段 Ⅵ　·　全開累計")
            para(attrs(s["full"],s["sk"]))
            heading("全部所需材料")
            para(costs(s["tot"],s["echo"]))
        else:
            current=s["st"][stage]
            heading(f"階段 {STAGES[stage]}　·　累計提升")
            para(attrs(current["cum"]))
            for node in current["rows"]:
                heading(("突破" if node["b"] else "節點")+f" {node['no']}")
                if node["lv"]:
                    fact("星識等級",str(node["lv"]))
                fact("效果",attrs(node["eff"],node["sk"]))
                fact("材料",costs(node["cost"],node["echo"]))
    elif section=="world":
        heading(pet.get("series") or "進化")
        family=data.family(pet)
        if len(family)==1 and not pet.get("from"):
            para("圖鑑未列出其他進化形態。")
        for k in family:
            if k.get("from"):
                conditions=[]
                if k.get("fromLv"):
                    conditions.append("Lv. "+str(k["fromLv"]))
                if k.get("fromMat"):
                    conditions.append(costs(k["fromMat"]))
                fact(" → ".join((k["n"],k["from"])),"　".join(conditions) or "條件未列出")
        heading("出沒與取得")
        for method in pet.get("get",[]):
            para(method)
        for zone,count in pet.get("spawn",{}).items():
            if count:
                fact(ZONES.get(zone,zone),f"{count} 個出沒點")
                places=[f"{place} × {n}" for z,place,n in pet.get("areas",[]) if z==zone]
                if places:
                    para("、".join(places))
        if not any(pet.get("spawn",{}).values()) and not pet.get("get"):
            para("圖鑑未列出野外出沒位置。")
        if pet.get("drops"):
            heading("掉落物")
            para("、".join(item["n"] for item in pet["drops"]))
    return "".join(parts)


class PetPage(QWidget):
    def __init__(self,data):
        super().__init__()
        self.data=data
        self.section="overview"
        self.level=1
        self.stage=0
        self.current=""
        self.selected=""
        self.follow=True
        self.images={}
        layout=row(15)
        self.setLayout(layout)
        self.sidebar=QWidget()
        left=QVBoxLayout(self.sidebar)
        left.setContentsMargins(0,0,0,0)
        left.setSpacing(9)
        self.query=search_box("搜尋奇波或編號")
        left.addWidget(self.query)
        self.pets=QListWidget()
        self.pets.setIconSize(QSize(34,34))
        self.pets.setUniformItemSizes(True)
        self.pets.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pets.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.pets.setAccessibleName("奇波圖鑑")
        left.addWidget(self.pets,1)
        self.count=label("")
        left.addWidget(self.count)
        layout.addWidget(self.sidebar)
        line=QFrame()
        line.setObjectName("divider")
        line.setFixedWidth(1)
        layout.addWidget(line)
        right=QVBoxLayout()
        right.setSpacing(10)
        layout.addLayout(right,1)
        self.card=QWidget()
        card=row(11)
        self.card.setLayout(card)
        self.face=label("")
        self.face.setFixedSize(65,65)
        self.face.setAlignment(Qt.AlignCenter)
        card.addWidget(self.face)
        title=QVBoxLayout()
        title.setSpacing(3)
        self.name=label("","name")
        self.info=label("")
        title.addWidget(self.name)
        title.addWidget(self.info)
        card.addLayout(title,1)
        self.live=action("回到目前奇波",self.show_current)
        card.addWidget(self.live)
        right.addWidget(self.card)
        self.tabs=choices(self,SECTIONS,self.choose_section,"tab")
        self.levels=choices(self,[(i,f"Lv. {i}") for i in range(1,6)],self.choose_level)
        self.stages=choices(self,list(enumerate(STAGES)),self.choose_stage)
        right.addWidget(self.tabs)
        right.addWidget(self.levels)
        right.addWidget(self.stages)
        self.body=QTextBrowser()
        self.body.setOpenLinks(False)
        self.body.setOpenExternalLinks(False)
        self.body.setAccessibleName("奇波資料")
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right.addWidget(self.body,1)
        for key,pet in data.pets.items():
            image=QPixmap()
            image.loadFromData(data.face(key),"PNG")
            self.images[key]=image
            suffix=("  #"+(code(pet) or key)) if len(data.by_name[pet["n"]])>1 else ""
            item=QListWidgetItem(QIcon(image),pet["n"]+suffix,self.pets)
            item.setSizeHint(QSize(0,41))
            item.setData(Qt.UserRole,key)
            item.setToolTip(pet["n"]+"　#"+(code(pet) or key))
        self.pets.currentItemChanged.connect(self.select)
        self.query.textChanged.connect(self.filter)
        self.show_current()

    def resizeEvent(self,event):
        self.sidebar.setFixedWidth(max(158,min(202,self.width()//4)))
        super().resizeEvent(event)

    def select(self,item,*_):
        if item:
            self.follow=False
            self.selected=item.data(Qt.UserRole)
            self.refresh()

    def filter(self,*_,key="",following=False):
        self.follow=following
        self.pets.blockSignals(True)
        self.pets.clearSelection()
        self.pets.setCurrentRow(-1)
        query=self.query.text()
        visible=[]
        for i in range(self.pets.count()):
            item=self.pets.item(i)
            pet=self.data.pets[item.data(Qt.UserRole)]
            show=search_pet(pet,query)
            item.setHidden(not show)
            if show:
                visible.append(item)
        if not following and len(visible)==1:
            key=visible[0].data(Qt.UserRole)
        self.selected=key
        if key:
            chosen=next(x for x in visible if x.data(Qt.UserRole)==key)
            self.pets.setCurrentItem(chosen)
            self.pets.scrollToItem(chosen,QAbstractItemView.PositionAtCenter)
        else:
            self.pets.scrollToTop()
        self.pets.blockSignals(False)
        self.match_count=len(visible)
        self.count.setText(f"{self.match_count} / {len(self.data.pets)} 隻奇波")
        self.refresh()

    def observe(self,feeding):
        if feeding.name!=self.current:
            self.current=feeding.name
            if self.follow:
                self.show_current()
            else:
                self.live.setVisible(bool(self.current))

    def show_current(self):
        ids=self.data.by_name.get(self.current,())
        self.query.blockSignals(True)
        self.query.setText(self.current if len(ids)>1 else "")
        self.query.blockSignals(False)
        self.filter(key=ids[0] if len(ids)==1 else "",following=True)

    def choose_section(self,key):
        self.section=key
        self.refresh()

    def choose_level(self,n):
        self.level=n
        self.refresh()

    def choose_stage(self,n):
        self.stage=n
        self.refresh()

    def refresh(self):
        pet=self.data.pets.get(self.selected)
        self.live.setVisible(bool(self.current) and not self.follow)
        self.face.setVisible(bool(pet))
        self.tabs.setVisible(bool(pet))
        self.levels.setVisible(bool(pet and self.section=="skills" and pet.get("skills")))
        self.stages.setVisible(bool(pet and self.section=="soul" and pet.get("soul")))
        if not pet:
            if self.follow and len(self.data.by_name.get(self.current,()))>1:
                msg="有同名奇波，請從左側選擇"
            elif self.follow:
                msg="未辨識到奇波名稱"
            elif not self.match_count:
                msg="查無相符奇波"
            else:
                msg="請從左側選擇奇波"
            self.name.setText("奇波圖鑑")
            self.info.setText(msg)
            self.body.setPlainText("可用名稱或編號查詢，也可以直接點選左側頭像。")
            return
        self.face.setPixmap(self.images[self.selected].scaled(65,65,Qt.KeepAspectRatio,Qt.SmoothTransformation))
        self.name.setText(pet["n"])
        self.info.setText("　·　".join(v for v in ("#"+(code(pet) or pet["id"]),
                           element(pet),pet.get("tag")) if v))
        self.body.setHtml(details_html(self.data,pet,self.section,self.level,self.stage))
        self.body.verticalScrollBar().setValue(0)


PAGES=(("pets","奇波詳細"),("factors","因子詳細"))


class GuideWindow(QDialog):
    def __init__(self,data,parent=None):
        flags=Qt.FramelessWindowHint|(Qt.Dialog if parent is not None
                                      else Qt.Tool|Qt.WindowStaysOnTopHint)
        super().__init__(parent,flags)
        self.setWindowTitle("星原尋蛋　·　奇波與因子圖鑑")
        self.setStyleSheet(SHEET)
        self.setAttribute(Qt.WA_QuitOnClose,False)
        self.observed=None
        self.page="pets"
        self.setMinimumSize(608,390)
        v=QVBoxLayout(self)
        v.setContentsMargins(18,13,18,15)
        v.setSpacing(14)
        top=row(10)
        self.tabs=choices(self,PAGES,self.choose,"tab")
        top.addWidget(self.tabs)
        self.status=label("離線圖鑑")
        self.status.setAlignment(Qt.AlignCenter)
        top.addWidget(self.status,1)
        self.link=action("前往 Wiki ↗",self.open_wiki)
        top.addWidget(self.link)
        close=action("×",self.reject,"icon")
        close.setStyleSheet("font-size: 23px;")
        close.setFixedSize(32,32)
        close.setAccessibleName("關閉圖鑑")
        close.setToolTip("關閉圖鑑（Esc）")
        top.addWidget(close)
        v.addLayout(top)
        self.stack=QStackedWidget()
        self.pets=PetPage(data)
        self.factors=FactorPage(data)
        self.stack.addWidget(self.pets)
        self.stack.addWidget(self.factors)
        v.addWidget(self.stack,1)

    def browse(self):
        """Open from the settings panel, even when the game is not running."""
        area=self.parentWidget().screen().availableGeometry()
        self.resize(min(960,area.width()-24),min(752,area.height()-24))
        self.move(area.center()-self.rect().center())
        self.choose("factors")
        self.show()
        self.raise_()
        self.activateWindow()

    def open_wiki(self):
        route="factors/" if self.page=="factors" else (
            "k/"+self.pets.selected+"/" if self.pets.selected else "kibo/")
        QDesktopServices.openUrl(QUrl(SITE+route))

    def observe(self,feeding):
        if feeding==self.observed:
            return
        self.observed=feeding
        who=feeding.variant+feeding.name if feeding.name else "未辨識到名稱"
        count=f"辨識到 {len(feeding.slots)} 個因子" if feeding.slots else "未辨識到因子"
        self.status.setText(who+"　·　"+count)
        self.pets.observe(feeding)
        self.factors.observe(feeding)

    def choose(self,key):
        self.page=key
        self.tabs.buttons[key].setChecked(True)
        if key=="factors":
            self.stack.setCurrentWidget(self.factors)
            self.factors.open_all()
        else:
            self.stack.setCurrentWidget(self.pets)
            self.pets.show_current()

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and event.y()<56 and self.windowHandle():
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


class GuideButton(QPushButton):
    def __init__(self,key,title,callback):
        super().__init__(title)
        self.key=key
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.clicked.connect(lambda:callback(key))
        self.setAccessibleName(title)

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(ACCENT if self.underMouse() else "#8e989c"),1.1))
        p.setBrush(QColor(CONTROL if self.underMouse() else BASE))
        h=self.height()
        rect=QRectF(self.rect()).adjusted(1,1,-1,-1)
        p.drawRoundedRect(rect,h*.31,h*.31)
        unit=min(h,self.width()/3.6)
        f=QFont("Microsoft JhengHei UI")
        f.setPixelSize(max(10,round(unit*.43)))
        f.setBold(True)
        p.setFont(f)
        tw=p.fontMetrics().horizontalAdvance(self.text())
        left=(self.width()-tw-.84*unit)/2
        p.save()
        p.translate(left,h/2+int(self.isDown()))
        p.scale(unit/40,unit/40)
        p.setPen(QPen(QColor(ACCENT),2.05,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        path=QPainterPath()
        if self.key=="pets":
            path.moveTo(12,10)
            path.quadTo(8,7,1,8)
            path.lineTo(1,-9)
            path.quadTo(8,-10,12,-7)
            path.quadTo(16,-10,23,-9)
            path.lineTo(23,8)
            path.quadTo(16,7,12,10)
            path.lineTo(12,-7)
        else:
            path.moveTo(10,-11)
            for x,y,u,v in ((11,-2,20,0),(11,2,10,11),(9,2,0,0),(9,-2,10,-11)):
                path.quadTo(x,y,u,v)
            path.moveTo(20,-11)
            path.lineTo(20,-5)
            path.moveTo(17,-8)
            path.lineTo(23,-8)
        p.drawPath(path)
        p.restore()
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(left+.84*unit,int(self.isDown()),tw+2,h),Qt.AlignVCenter|Qt.AlignLeft,self.text())
        p.end()


class GuideBar(QWidget):
    """A separate native window keeps the map overlay entirely click-through."""
    def __init__(self,callback):
        flags=(Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint
               |Qt.WindowDoesNotAcceptFocus|Qt.NoDropShadowWindowHint)
        super().__init__(None,flags)
        self.setWindowTitle("星原尋蛋　·　餵食圖鑑")
        # Qt ignores native resize notifications for an initially zero-height widget.
        self.resize(322,42)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_QuitOnClose,False)
        layout=row(6)
        self.setLayout(layout)
        self.buttons={}
        for key,title in PAGES:
            self.buttons[key]=GuideButton(key,title,callback)
            layout.addWidget(self.buttons[key],1)


def guide_bounds(box,dpr,anchor=None):
    """Return physical, screen-relative rectangles for the bar and the detail window."""
    x,y,w,h=box
    s=min(w/3840,h/2160)
    edge,center=x+w,y+h//2
    if anchor:
        s=anchor[0]*h
        edge=x+round(anchor[1]*w)
        center=y+round(anchor[2]*h)
    bh=round(min(130*s,max(35*dpr,80*s)))
    bw=round(7.7*bh)
    right=min(x+w,edge-round(166*s))
    bottom=max(y+bh,center-round(801*s))
    bar=(right-bw,bottom-bh,bw,bh)
    dw=round(min(w*.94,960*dpr))
    dh=round(min(h*.92,752*dpr))
    left=edge-round(1375*s)-dw
    if left<x+w*.105:
        left=x+(w-dw)//2
    return bar,(left,y+(h-dh)//2,dw,dh)


class FeedingUI:
    def __init__(self,book):
        self.book=book
        self.bar=None
        self.window=None
        self.reading=None
        self.bounds=None
        self.focus_gap=None

    def dismiss(self):
        self.focus_gap=None
        self.reading=None
        self.bounds=None
        if self.bar and self.bar.isVisible():
            self.bar.hide()
        if self.window and self.window.isVisible():
            self.window.hide()

    def close(self):
        self.dismiss()
        for widget in (self.bar,self.window):
            if widget:
                widget.close()

    def foreground_ok(self,hwnd):
        fg=user.GetForegroundWindow()
        if fg:
            self.focus_gap=None
            return fg==hwnd or any(w and w.isVisible() and fg==int(w.winId())
                                   for w in (self.window,self.bar))
        # During a fullscreen focus hand-off Windows may return NULL between
        # mouse down and release. Never show a NEW bar or cover an unrelated app.
        if not self.reading or self.reading.hwnd!=hwnd:
            return False
        now=time.monotonic()
        if self.focus_gap is None:
            self.focus_gap=now
        return now-self.focus_gap<1.1

    def dialog_has_focus(self):
        # The game can stop rendering when the user clicks into the search field.
        # Keep the last page readable only as long as the dialog owns the focus.
        return (self.reading and self.window and self.window.isVisible()
                and self.book.running and self.book.settings["feeding"] and self.book.settings["overlay"]
                and self.reading.hwnd==game_window()
                and user.GetForegroundWindow()==int(self.window.winId()))

    def bounds_for(self,r):
        if (not self.book.running or not self.book.settings["feeding"] or not self.book.settings["overlay"]
                or not r.hwnd or not is_visible_game(r.hwnd) or r.hwnd!=game_window()
                or time.monotonic()-r.stamp>1.3):
            return None
        if not self.foreground_ok(r.hwnd):
            return None
        box=client(r.hwnd)
        if not box or min(box[2:])<420 or abs(box[2]/box[3]-r.size[0]/max(1,r.size[1]))>.035:
            return None
        try:
            dpi=user.GetDpiForWindow(r.hwnd) or 96
        except AttributeError:
            dpi=96
        return guide_bounds(box,dpi/96.,r.feeding.anchor)

    def tick(self,r):
        bounds=self.bounds_for(r) if r and r.mode=="feeding" and r.feeding is not None else None
        if not bounds:
            if self.dialog_has_focus() and r and r.mode in ("feeding","hidden","other","error"):
                self.bar.hide()
            elif self.reading:
                self.dismiss()
            return
        self.reading=r
        if not self.bar:
            self.bar=GuideBar(self.open)
        if bounds!=self.bounds or not self.bar.isVisible():
            self.bounds=bounds
            self.bar.show()
            place_top(int(self.bar.winId()),bounds[0])
            if self.window and self.window.isVisible():
                place_top(int(self.window.winId()),bounds[1])
        if self.window and self.window.isVisible():
            self.window.observe(r.feeding)

    def open(self,page):
        if not self.reading or not (bounds:=self.bounds_for(self.reading)):
            self.dismiss()
            return
        if not self.window:
            data=guide()
            if data is None:
                return
            self.window=GuideWindow(data)
        window=self.window
        window.observe(self.reading.feeding)
        window.choose(page)
        window.show()
        place_top(int(window.winId()),bounds[1])
        window.raise_()
        window.activateWindow()
