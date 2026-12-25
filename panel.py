"""Traditional Chinese companion window. No control ever sends keys to the game."""
from __future__ import annotations

from ctypes import wintypes as wt
import logging
import math
import os
import time

from PyQt5.QtCore import Qt, pyqtSignal, QObject, QTimer, QPointF, QSize, QRectF
from PyQt5.QtGui import QPainter, QColor, QIcon, QKeySequence
from PyQt5.QtWidgets import (QWidget, QMainWindow, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QFrame, QSizePolicy, QStackedWidget, QButtonGroup,
    QShortcut, QScrollArea, QProgressBar, QAbstractButton)

from atlas import REGIONS, Reading, VERSION
from ink import app_mark, tool_icon, line
from ui_theme import STYLE, BASE, TEXT, MUTED, ACCENT
from layer_picker import LayerPicker
from layers import DAILY
from canvas import MapView
from progress import Book, MODES, PRIMARY
from patrol import MIN_RADIUS, MAX_RADIUS
from desktop import (GameFeed, user, data_folder, cursor_on_map, is_visible_game,
                     game_window, dark_chrome)
from overlay import Overlay, layout as overlay_layout
from route import Planner
from update_ui import UpdateUI

LOG=logging.getLogger("eggmap")
PRIMARY_BUTTONS=(("eggs","蛋點"), ("stars","星彩"), ("daily","每日寶箱"))


def row(spacing=8):
    box=QHBoxLayout()
    box.setContentsMargins(0,0,0,0)
    box.setSpacing(spacing)
    return box


def label(text,style="",wrap=False):
    obj=QLabel(text)
    if style:
        obj.setObjectName(style)
    obj.setWordWrap(wrap)
    return obj


def rule():
    q=QFrame()
    q.setObjectName("rule")
    return q


def btn(caption,func,style="",hint="",icon="",color=TEXT):
    q=QPushButton(caption)
    q.setObjectName(style)
    q.setCursor(Qt.PointingHandCursor)
    q.setToolTip(hint)
    q.setAccessibleName(caption or hint)
    if func:
        q.clicked.connect(lambda checked=False:func())
    if icon:
        q.setIcon(tool_icon(icon,color))
        q.setIconSize(QSize(19,19))
    if style=="icon":
        q.setFixedSize(32,32)
    else:
        q.setMinimumHeight(36)
    return q


class Switch(QAbstractButton):
    def __init__(self,text,value,action):
        super().__init__()
        self.setText(text)
        self.setAccessibleName(text)
        self.setCheckable(True)
        self.setChecked(value)
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.toggled.connect(action)

    def sizeHint(self):
        return QSize(37+(self.fontMetrics().horizontalAdvance(self.text())+9 if self.text() else 0),30)

    def paintEvent(self,e):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.text():
            p.setPen(QColor(TEXT if self.isChecked() else MUTED))
            p.drawText(QRectF(0,0,self.width()-39,30),Qt.AlignLeft|Qt.AlignVCenter,self.text())
        x=self.width()-35
        on=self.isChecked()
        p.setPen(line(TEXT,1.) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor(ACCENT if on else MUTED))
        p.drawRoundedRect(QRectF(x,6,34,18),9,9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BASE))
        p.drawEllipse(QPointF(x+25 if on else x+9,15),6.25,6.25)
        p.end()


class Channel(QObject):
    sample=pyqtSignal(object)


class Window(QMainWindow):
    def __init__(self, book=None, live=True):
        super().__init__()
        self.book=book or Book(data_folder())
        self.live=live
        self.zone=self.book.settings["zone"]
        self.current=None
        self.mode_since=0.
        self.planner=Planner()
        self.feed=None
        self.msg=""
        self.msg_time=0
        self.arm_until=0.
        self.arm_zone=None
        self.keys_bound=False
        self.shortcuts=set()
        self.key_error=""
        self.closing=False
        self.pending_update=None
        self.setWindowTitle("星原尋蛋")
        self.setWindowIcon(QIcon(app_mark(128)))
        self.setStyleSheet(STYLE)
        self.resize(552,772)
        self.setMinimumSize(436,550)
        self.layer=Overlay(self.book)
        self.stack=QStackedWidget()
        self.updates=UpdateUI(self)
        central=QWidget()
        layout=QVBoxLayout(central)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        layout.addWidget(self.updates.banner)
        layout.addWidget(self.stack,1)
        self.setCentralWidget(central)
        self.mode_rows=[]
        self.build_main()
        self.build_prefs()
        self.picker=LayerPicker(self.book)
        self.picker.applied.connect(self.apply_layers)
        self.picker.dismissed.connect(self.back)
        self.stack.addWidget(self.picker)
        self.sync_buttons()
        self.refresh_view()
        self.update_status()
        self.ticker=QTimer(self)
        self.ticker.timeout.connect(self.heartbeat)
        self.ticker.start(240)
        for seq, callback in [("Ctrl+Z",self.undo),("Ctrl+F11",self.switch_front),
                              ("Ctrl+F6",self.switch_guide),("Ctrl+F7",self.undo),
                              ("Ctrl+F8",self.switch_overlay),("Ctrl+F10",self.arm_reset),
                              ("Esc",self.back),("Ctrl+,",self.settings)]:
            shortcut=QShortcut(QKeySequence(seq),self)
            shortcut.activated.connect(callback)
        if live:
            dark_chrome(int(self.winId()))
            self.channel=Channel()
            self.channel.sample.connect(self.accept,Qt.QueuedConnection)
            self.feed=GameFeed(self.channel.sample.emit)
            self.feed.start()
            self.updates.start()

    def mode_bar(self):
        layout=row(5)
        buttons={}
        leave=btn("",lambda:self.choose_mode(self.opt("return_mode")),"resume",
                  icon="back")
        leave.setMinimumHeight(31)
        buttons["leave"]=leave
        layout.addWidget(leave,6)
        for key,_ in PRIMARY_BUTTONS:
            if key=="daily" and DAILY not in self.book.catalog.names:
                continue
            tip=("每日刷新寶箱（候選位置）" if key=="daily" else "蛋點、星彩和每日寶箱可自由複選")
            b=btn("",lambda k=key:self.toggle_primary(k),"layer",tip)
            b.setCheckable(True)
            b.setIconSize(QSize(17,17))
            b.setMinimumHeight(31)
            buttons[key]=b
            layout.addWidget(b,4 if key=="daily" else 3)
        status=label("其他探索中","section")
        status.setAlignment(Qt.AlignCenter)
        buttons["status"]=status
        layout.addWidget(status,4)
        b=btn("其他探索",self.open_layers,"picker")
        b.setMinimumHeight(31)
        b.setCheckable(True)
        buttons["points"]=b
        layout.addWidget(b,4)
        self.mode_rows.append(buttons)
        return layout

    def build_main(self):
        w=QWidget()
        v=QVBoxLayout(w)
        v.setContentsMargins(18,13,18,15)
        v.setSpacing(6)
        head=row(9)
        self.dot=label("●")
        self.dot.setFixedWidth(14)
        self.status=label("啟動中","status")
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        head.addWidget(self.dot)
        head.addWidget(self.status,1)
        self.auto=Switch("自動記錄",self.opt("auto"),self.toggle_auto)
        self.auto.setToolTip("只記錄目前開啟的種類。走過或飛過都會打勾、塗色。")
        head.addWidget(self.auto)
        head.addSpacing(2)
        head.addWidget(btn("",self.settings,"icon","設定與快捷鍵","gear"))
        v.addLayout(head)
        tabs=row(6)
        self.group=QButtonGroup(self)
        self.buttons={}
        for n in ("west","east"):
            b=btn(REGIONS[n].name,lambda z=n:self.choose(z),"tab")
            b.setCheckable(True)
            b.setChecked(n==self.zone)
            self.group.addButton(b)
            self.buttons[n]=b
            tabs.addWidget(b,1)
        tabs.addSpacing(5)
        self.follow=Switch("跟隨",self.opt("follow"),self.follow_change)
        self.follow.setToolTip("自動切換至遊戲所在的區域")
        tabs.addWidget(self.follow)
        v.addLayout(tabs)
        v.addLayout(self.mode_bar())
        self.canvas=MapView(self.book)
        self.canvas.picked.connect(self.pick)
        self.canvas.addPoint.connect(self.add_point)
        self.canvas.removePoint.connect(self.remove_point)
        self.canvas.editPatrol.connect(self.edit_patrol)
        self.canvas.zoomed.connect(self.show_zoom)
        v.addWidget(self.canvas,1)
        tools=row(2)
        self.round=label("第 1 輪","hint")
        self.round.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        tools.addWidget(self.round,1)
        self.zoomlabel=label("100%","hint")
        tools.addWidget(btn("",lambda:self.canvas.change_zoom(.8),"icon","縮小","minus",MUTED))
        self.zoomlabel.setAlignment(Qt.AlignCenter)
        self.zoomlabel.setMinimumWidth(45)
        tools.addWidget(self.zoomlabel)
        tools.addWidget(btn("",lambda:self.canvas.change_zoom(1.25),"icon","放大","plus",MUTED))
        tools.addWidget(btn("",self.canvas.fit,"icon","回到全圖","fit",MUTED))
        tools.addWidget(btn("",self.target,"icon","移到最近定位的角色位置","target",MUTED))
        v.addLayout(tools)
        v.addWidget(rule())
        counts=row(5)
        self.left=label("未訪","counter")
        counts.addWidget(self.left)
        counts.addSpacing(13)
        self.done=label("已訪","counter")
        counts.addWidget(self.done)
        counts.addStretch()
        self.hide_seen=Switch("隱藏已訪",self.opt("hide"),lambda v:self.set_option("hide",v))
        counts.addWidget(self.hide_seen)
        self.egg_row=QWidget()
        self.egg_row.setLayout(counts)
        v.addWidget(self.egg_row)
        self.progress=QProgressBar()
        self.progress.setTextVisible(False)
        v.addWidget(self.progress)
        self.star_row=QWidget()
        stars=row(5)
        self.swept=label("","counter")
        stars.addWidget(self.swept)
        self.unswept=label("","hint")
        stars.addWidget(self.unswept)
        stars.addStretch()
        self.legend=label("","hint")
        stars.addWidget(self.legend)
        self.star_row.setLayout(stars)
        v.addWidget(self.star_row)
        self.survey=QProgressBar()
        self.survey.setObjectName("survey")
        self.survey.setTextVisible(False)
        self.survey.setRange(0,1000)
        self.survey.setAccessibleName("星彩已巡路線比例")
        v.addWidget(self.survey)
        v.addSpacing(2)
        actions=row(10)
        self.undo_btn=btn(" 復原",self.undo,"","復原最近的勾選、補點、手動塗色或刷新   Ctrl + F7","undo")
        self.undo_btn.setMinimumHeight(41)
        actions.addWidget(self.undo_btn,1)
        self.reset_btn=btn(" 刷新本區",self.reset,"reset","只刷新本區開啟的種類，保留自訂蛋點，可復原","reset")
        self.reset_btn.setMinimumHeight(41)
        actions.addWidget(self.reset_btn,2)
        v.addLayout(actions)
        self.hint=label("點蛋切換狀態　·　右鍵補點　·　滾輪縮放","hint")
        self.hint.setMinimumHeight(21)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        v.addWidget(self.hint)
        self.stack.addWidget(w)

    def build_prefs(self):
        w=QWidget()
        main=QVBoxLayout(w)
        main.setContentsMargins(18,13,14,14)
        main.setSpacing(11)
        title=row(8)
        title.addWidget(btn("",self.back,"icon","回到地圖","back"))
        title.addWidget(label("設定與快捷鍵","heading"))
        title.addStretch()
        title.addWidget(label("v"+VERSION,"hint"))
        main.addLayout(title)
        main.addWidget(rule())
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        main.addWidget(scroll,1)
        child=QWidget()
        v=QVBoxLayout(child)
        v.setContentsMargins(4,2,10,8)
        v.setSpacing(8)
        scroll.setWidget(child)
        self.switches={}
        def switch(key,text):
            t=row()
            t.addWidget(label(text),1)
            s=Switch("",self.opt(key),lambda val:self.set_option(key,val))
            s.setAccessibleName(text)
            t.addWidget(s)
            self.switches[key]=s
            v.addLayout(t)
        version=row(8)
        version.addWidget(label("Promilia Compass","section"))
        version.addStretch()
        version.addWidget(self.updates.check_btn)
        v.addLayout(version)
        v.addWidget(self.updates.status)
        switch("update_check","啟動時和每 6 小時自動檢查更新")
        v.addWidget(label("只向 GitHub 查詢正式版本與簽章。按「安裝更新並重開」才會下載程式，驗證後自動保留進度並重新啟動。","hint",True))
        v.addWidget(rule())
        v.addWidget(label("顯示與記錄","section"))
        v.addLayout(self.mode_bar())
        v.addWidget(label("蛋點、星彩、每日寶箱可自由勾選。蛋點與每日寶箱順路混排，沿途同步記錄已開啟的星彩，點位全跑完才導星彩。其他探索期間，用「調整分類」修改目標，按左側的「切回」恢復原本的組合。","hint",True))
        v.addWidget(label("每日寶箱是候選位置。只想重跑寶箱時，先只開每日寶箱，再按刷新。程式不會在跨日時自動清除進度。","hint",True))
        v.addWidget(label("縮小地圖時，過近的圖示會合併顯示，優先保留下一站。放大可查看細節。切換圖層時，原有的進度會保留。","hint",True))
        v.addWidget(label("黃線或橘線是未巡路段。紫圈是角色的星彩搜尋範圍，預設半徑 100 m。圈內每一段路線都會變紫，面板上可按右鍵修正。刷新只清除本區開啟的種類。","hint",True))
        v.addWidget(rule())
        display=row(8)
        display.addWidget(label("遊戲畫面","section"))
        display.addStretch()
        self.resolution=label("自動偵測遊戲解析度","hint")
        display.addWidget(self.resolution)
        v.addLayout(display)
        switch("overlay","顯示遊戲內圖層")
        switch("mini","在小地圖顯示附近點位和星彩路線")
        switch("tally","在 N 旁顯示本區進度")
        switch("guide","左上角顯示下一站方向與距離")
        switch("front","角色前方顯示視角導航")
        switch("route_lines","在大地圖和面板上畫出導航連線")
        switch("edge","順路時優先走外圍的點位")
        v.addWidget(label("剩餘 80 站以內會嘗試找最短路線，外圍偏好最多多走 1%，上限 40 m。81～400 站會在背景排列整區路線，地圖先畫 40 站。超過 400 站就按附近 40 站分段跑。","hint",True))
        switch("toast","經過點位、切換目標或巡完時提示")
        switch("colors","包含原圖上的彩色蛋點")
        v.addSpacing(3)
        for name,text,lo,hi in [("radius","點位打勾半徑",5,40),("patrol_radius","星彩塗色半徑",MIN_RADIUS,MAX_RADIUS),
                                ("icons","遊戲圖示大小",65,150),
                                ("arrows","小地圖箭頭大小",100,210),
                                ("near_limit","正面隱藏距離",0,150)]:
            t=row(11)
            a=label(text)
            a.setMinimumWidth(108)
            t.addWidget(a)
            slider=QSlider(Qt.Horizontal)
            slider.setRange(lo,hi)
            slider.setValue(self.opt(name))
            slider.setAccessibleName(text)
            t.addWidget(slider,1)
            lab=label("")
            lab.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
            lab.setFixedWidth(75)
            lab.setObjectName("counter")
            def send(val,k=name,L=lab):
                if k=="near_limit":
                    L.setText(f"約 {val} m" if val else "不隱藏")
                else:
                    L.setText(f"約 {val} m" if k in ("radius","patrol_radius") else f"{val} %")
            send(self.opt(name))
            slider.valueChanged.connect(send)
            slider.valueChanged.connect(lambda val,k=name,s=slider: None if s.isSliderDown() else self.set_option(k,val))
            slider.sliderReleased.connect(lambda k=name,s=slider:self.set_option(k,s.value()))
            t.addWidget(lab)
            v.addLayout(t)
        v.addWidget(label("接近點位時，正面指引會提前 20 m 淡出，左上角照常顯示。隱藏距離與打勾半徑可分開調整。","hint",True))
        v.addWidget(label("依平面距離記錄，高空飛過也算。已訪只表示曾經過，無法確認開箱、解謎、採集或奇波是否出現。","hint",True))
        v.addSpacing(4)
        v.addWidget(rule())
        v.addWidget(label("遊戲在前景時","section"))
        for key,desc in [("Ctrl + F6","顯示或隱藏左上角的下一站指引"),
                         ("Ctrl + F7","復原勾選、補點、手動塗色或刷新"),
                         ("Ctrl + F8","顯示或隱藏圖層，記錄繼續"),
                         ("Ctrl + F9","切換附近點位，僅看星彩時修正附近路段"),
                         ("Ctrl + F10 × 2","三秒內按兩次，刷新本區開啟的種類"),
                         ("Ctrl + F11","顯示或隱藏角色前方的視角導航")]:
            item=row(6)
            k=label(key,"keys")
            k.setFixedWidth(112)
            item.addWidget(k)
            item.addWidget(label(desc,"",True),1)
            v.addLayout(item)
        self.keynote=label("","hint",True)
        self.keynote.hide()
        v.addWidget(self.keynote)
        v.addSpacing(5)
        v.addWidget(rule())
        v.addWidget(label("使用提示","section"))
        v.addWidget(label("白框是大地圖視野，藍點是角色，金圈是下一站。金線指向下一站，綠線串起後續點位。左鍵切換勾選，右鍵新增或移除自訂蛋點。","hint",True))
        v.addWidget(label("分類座標參考藍色星原攻略 Wiki 的公開地圖。程式使用本機點位索引，不連動網站的收藏進度。","hint",True))
        v.addWidget(label("導航依小地圖白色扇形估算鏡頭轉向，無法辨識高低差或障礙物。方向不明時隱藏正面指引。定位不穩時暫停記錄，可打開大地圖讓角色箭頭回到畫面內。","hint",True))
        v.addWidget(label("只擷取 AzurPromilia 遊戲視窗。進度存在本機，平時不儲存畫面。","hint",True))
        if self.book.root:
            v.addWidget(btn("開啟進度資料夾",self.open_dir))
        v.addStretch()
        main.addWidget(btn("回到地圖",self.back))
        self.stack.addWidget(w)

    def open_dir(self):
        try:
            self.book.root.mkdir(exist_ok=True,parents=True)
            os.startfile(str(self.book.root))
        except OSError:
            self.back()
            self.note("無法開啟進度資料夾")

    def opt(self,k):
        return self.book.settings[k]

    def settings(self):
        self.stack.setCurrentIndex(1)

    def back(self):
        self.sync_buttons()
        self.stack.setCurrentIndex(0)

    def sync_buttons(self):
        other=self.book.has_layers
        previous=PRIMARY[self.opt("return_mode")]
        destination="＋".join(title for key,title in PRIMARY_BUTTONS if key in previous)
        active=PRIMARY.get(self.opt("mode"),())
        for buttons in self.mode_rows:
            for key,title in PRIMARY_BUTTONS:
                if key not in buttons:
                    continue
                b=buttons[key]
                b.setVisible(not other)
                b.setEnabled(not other)
                b.setChecked(key in active)
                b.setIcon(tool_icon("tick",ACCENT) if key in active else QIcon())
                b.setText(title)
                b.setAccessibleName(title)
            buttons["status"].setVisible(other)
            picker=buttons["points"]
            picker.setChecked(other)
            action="調整分類" if other else "其他探索"
            picker.setText(action+"  ›")
            picker.setAccessibleName(action)
            picker.setToolTip("更改要導航的探索分類，保留已訪進度" if other else
                              "選擇機關、一般寶箱、採集物或奇波等探索目標")
            leave=buttons["leave"]
            leave.setText("切回"+destination)
            leave.setAccessibleName(leave.text())
            leave.setToolTip(f"暫停其他探索，繼續跑{destination}。定位穩定後從當下位置開始記錄，不補算之前的路程。")
            leave.setVisible(other)

    def toggle_primary(self,key):
        if self.book.has_layers:
            return
        mode=self.book.toggled_mode(key)
        if mode==self.opt("mode"):
            self.sync_buttons()
            self.note("請至少保留一項，或切換到其他探索")
            return
        self.choose_mode(mode)

    def open_layers(self):
        self.sync_buttons()
        self.picker.load(self.zone)
        self.stack.setCurrentWidget(self.picker)

    def apply_layers(self,codes):
        before=self.opt("mode"),self.opt("layers")
        if self.book.select_layers(codes):
            self.arm_until=0.
            if before!=(self.opt("mode"),self.opt("layers")):
                self.change_targets()
            self.back()
            self.refresh_view()
            self.note("只記錄所選分類　·　蛋點、星彩和每日寶箱已暫停" if self.opt("auto") else "已套用探索分類　·　自動記錄已暫停")

    def change_targets(self):
        # A frame captured before the switch may still be in the vision worker
        # or the Qt event queue. Start with two fixes from the new selection.
        self.mode_since=time.monotonic()
        self.planner.clear()
        if self.live:
            if self.current and self.current.pose:
                self.current=None
            self.layer.clear_target()
        self.canvas.set_layers()

    def show_zoom(self,value):
        self.zoomlabel.setText(f"{round(100*value)}%")

    def set_option(self,k,v):
        self.book.set(k,v)
        if k=="update_check":
            if v and self.live:
                self.updates.auto_check()
            elif not v and not self.updates.busy:
                self.updates.status.setText("已關閉自動檢查，仍可手動查詢")
        self.refresh_view()
        self.update_status()

    def choose_mode(self,mode):
        self.arm_until=0.
        if mode not in MODES:
            return
        before=self.opt("mode")
        self.book.set("mode",mode)
        self.sync_buttons()
        if before!=self.opt("mode"):
            self.change_targets()
        self.refresh_view()
        self.note({"both":"蛋點優先　·　沿途同步記錄星彩",
                   "all":"蛋點與每日寶箱順路混排　·　沿途同步記錄星彩",
                   "daily":"只看每日寶箱　·　候選位置不保證生成",
                   "egg_daily":"蛋點與每日寶箱順路混排",
                   "star_daily":"每日寶箱優先　·　沿途同步記錄星彩",
                   "eggs":"只看蛋點　·　星彩進度保留",
                   "stars":"只看星彩　·　點位進度保留"}[self.opt("mode")])

    def toggle_auto(self,v):
        self.set_option("auto",v)
        self.note("經過時自動記錄" if v else "自動記錄已暫停，可手動修正")

    def follow_change(self,v):
        self.set_option("follow",v)
        if v and self.current and self.current.zone:
            self.change_zone(self.current.zone)
        elif not v:
            self.note("已固定顯示本區，背景記錄照常")

    def choose(self,n):
        if self.current and self.current.zone and n!=self.current.zone:
            self.follow.setChecked(False)
        self.change_zone(n)

    def change_zone(self,n):
        if n!=self.zone:
            self.zone=n
            self.book.set("zone",n)
            self.buttons[n].setChecked(True)
            self.canvas.set_zone(n)
            self.canvas.accept(self.current)
            self.refresh_view()

    def target(self):
        if not self.canvas.target():
            self.note("還沒有本區的位置，請讓角色出現在地圖內")
        elif not self.current or self.zone!=self.current.zone or not self.current.player:
            self.note("移到本次最後定位的位置")

    def note(self,text,seconds=2.65,in_game=False):
        self.msg=text
        self.msg_time=time.monotonic()+seconds
        if in_game and self.live:
            self.layer.inform(text,seconds)
        self.update_status()

    def pick(self,k,n=None,game=False):
        n=n or self.zone
        mark=self.book.toggle(n,k)
        self.refresh_view()
        if mark is not None:
            note=f"{self.book.label_for(n,k)}　"+("已訪" if mark else "已取消勾選")
            if mark and self.book.guiding_stars(n) and not self.book.patrol[n].done:
                note="本區點位已跑完　·　開始導星彩"
            self.note(note,1.8,game)

    def edit_patrol(self,index,value,n=None,game=False):
        if self.book.edit_patrol(n or self.zone,index,value):
            self.refresh_view()
            self.note("這段已巡過" if value else "這段已恢復為未巡",1.8,game)

    def add_point(self,pos):
        result=self.book.add(self.zone,pos)
        self.refresh_view()
        self.note(f"已新增 {result}" if result else "位置太近或超出範圍")

    def remove_point(self,k):
        self.book.remove(self.zone,k)
        self.refresh_view()
        self.note(f"已移除 {k}，可復原")

    def reset(self,n=None,game=False):
        n=n or self.zone
        self.arm_until=0.
        self.book.reset(n)
        self.refresh_view()
        self.note(f"{REGIONS[n].name}　·　{self.reset_name()}已刷新",2.4,game)

    def reset_name(self):
        if self.book.has_layers:
            return "所選圖層"
        return MODES[self.opt("mode")]

    def arm_reset(self,game=False):
        n=self.current.zone if game and self.current else self.zone
        if not n:
            return
        now=time.monotonic()
        if now<self.arm_until and n==self.arm_zone:
            self.reset(n,game)
        else:
            self.arm_zone=n
            self.arm_until=now+3.
            self.note(f"再按一次 Ctrl + F10 刷新本區{self.reset_name()}",3.,game)

    def undo(self,n=None,game=False):
        n=n or self.zone
        self.arm_until=0.
        changed=self.book.undo(n)
        self.refresh_view()
        self.note("已復原上一次變動" if changed else "目前沒有可復原的變動",1.8,game)

    def switch_overlay(self):
        self.switches["overlay"].setChecked(not self.opt("overlay"))
        self.note("地圖圖層已開啟" if self.opt("overlay") else "圖層已隱藏　·　Ctrl + F8 顯示",1.8,True)

    def switch_guide(self):
        self.switches["guide"].setChecked(not self.opt("guide"))
        if self.opt("guide") and not self.opt("overlay"):
            self.switches["overlay"].setChecked(True)
        self.note("左上角指引已開啟" if self.opt("guide") else "已隱藏左上角指引",1.5,True)

    def switch_front(self):
        self.switches["front"].setChecked(not self.opt("front"))
        if self.opt("front") and not self.opt("overlay"):
            self.switches["overlay"].setChecked(True)
        self.note("視角導航已開啟" if self.opt("front") else "已隱藏視角導航",1.5,True)

    def mark_from_game(self):
        r=self.current
        if not r or not r.pose or time.monotonic()-r.stamp>.7:
            return
        if not self.book.show_points:
            if r.mode=="map":
                pos=cursor_on_map(r)
                xy=r.pose.world(*pos) if pos else None
                limit=32*r.hud/(r.pose.scale*REGIONS[r.zone].units)
            else:
                xy=r.player
                limit=self.opt("patrol_radius")+4
            if xy:
                trail=self.book.patrol[r.zone]
                index,d=trail.nearest(xy)
                if d<=limit:
                    self.edit_patrol(index,not trail.mask[index],r.zone,True)
                else:
                    self.note("附近沒有星彩路線",1.6,True)
            return
        pts=self.book.spots(r.zone)
        if r.mode=="map":
            cursor=cursor_on_map(r)
            if not cursor:
                return
            # When dense points are collapsed, Ctrl+F9 should select the
            # actual symbol under the cursor, never a hidden neighbour.
            if self.book.uses_index and self.opt("overlay"):
                plan=overlay_layout(r,self.book)
                drawn={p.key for p in plan.pins} if plan else set()
                pts=[p for p in pts if p.key in drawn]
            dist=lambda p:math.dist(r.pose.screen(*p.xy),cursor)
            limit=r.hud*48*self.opt("icons")/100.
        elif r.mode=="mini" and r.player:
            dist=lambda p:REGIONS[r.zone].metres(r.player,p.xy)
            limit=max(26,self.opt("radius")+3)
        else:
            return
        best=min(pts,key=dist) if pts else None
        if best and dist(best)<=limit:
            self.pick(best.key,r.zone,True)
        else:
            self.note("沒有足夠接近的點位",1.6,True)

    def sync_route(self):
        r=self.current
        n=r.zone if r and r.zone else self.zone
        origin=self.book.last_player.get(n)
        pending=self.book.pending(n) if self.book.show_points else []
        route=self.planner.update(n,origin,pending,self.opt("edge"))
        if route is not self.book.route:
            self.book.route=route
            self.canvas.update()
        stars=self.book.show_stars and self.book.guiding_stars(self.zone)
        tip=""
        if self.book.has_layers:
            titles=self.book.catalog.summary(self.opt("layers"))
            label="、".join(titles[:2])+("等" if len(titles)>2 else "")
            tip="、".join(titles)
        elif stars:
            label=f"星彩第 {self.book.zones[self.zone]['patrol_round']} 輪"
        elif self.book.show_daily:
            label="蛋點、每日寶箱" if self.book.show_eggs else "每日寶箱"
            tip="每日刷新寶箱（候選位置）"
        else:
            label=f"蛋點第 {self.book.zones[self.zone]['round']} 輪"
        if stars:
            trail=self.book.patrol[self.zone]
            label+="　·　已巡完" if trail.done else "　·　沿線巡查"
            tip="優先接回附近未巡路段的端點，再沿線前進"
        elif route and route.zone==self.zone:
            distance=route.metres(origin)
            remain=f"{distance/1000:.2f} km" if distance>=1000 else f"{round(distance)} m"
            if route.target:
                label+=f"　·　剩約 {remain}"
                status={"shortest":"平面最短路線","planning":"正在最佳化路線","estimate":"目前找到的較短路線",
                        "local":"附近分段導航",
                        "edge":f"優先走外圍，多約 {round(route.extra)} m"}[route.status]
                if route.status=="local":
                    label=label.split("　·　")[0]+f"　·　附近 {len(route.stops)} 站"
                tip=(tip+"\n" if tip else "")+f"{status}　·　下一站 {route.target.label}　·　本段 {len(route.stops)} 站"
            else:
                label+="　·　"+("已跑完" if self.book.count(self.zone)[1] else "本區無點位")
        label=self.round.fontMetrics().elidedText(label,Qt.ElideRight,max(132,self.round.width()))
        if self.round.text()!=label:
            self.round.setText(label)
        if self.round.toolTip()!=tip:
            self.round.setToolTip(tip)

    def refresh_patrol(self):
        trail=self.book.patrol[self.zone]
        self.swept.setText(f"星彩已巡 {trail.label}")
        d=trail.remaining
        self.unswept.setText("已巡完" if trail.done else (f"剩 {d/1000:.2f} km" if d>=1000 else f"剩 {math.ceil(d)} m"))
        self.star_row.setToolTip(f"星彩第 {self.book.zones[self.zone]['patrol_round']} 輪　·　已巡約 {trail.total-d:.0f} / {trail.total:.0f} m　·　半徑 {self.opt('patrol_radius')} m　·　右鍵修正")
        self.survey.setValue(trail.tenths)
        self.canvas.update()

    def refresh_view(self):
        n=self.zone
        if self.stack.currentWidget() is self.picker:
            self.picker.load(n,preserve=True)
        self.egg_row.setVisible(self.book.show_points)
        self.progress.setVisible(self.book.show_points)
        self.star_row.setVisible(self.book.show_stars)
        self.survey.setVisible(self.book.show_stars)
        if self.book.show_stars:
            self.legend.setText(f'巡查半徑 {self.opt("patrol_radius")} m')
            self.legend.setToolTip(("黃線" if n=="west" else "橘線")+"是未巡的路段，紫線是已巡的路段")
            self.refresh_patrol()
        checked,total=self.book.count(n)
        mixed=self.book.show_eggs and self.book.show_daily
        if mixed:
            daily,boxes=self.book.daily_count(n)
            self.left.setText(f"蛋點已訪 {checked-daily} / {total-boxes}")
            self.done.setText(f"寶箱已訪 {daily} / {boxes}")
        else:
            self.left.setText(f"{self.book.point_label}未訪 {total-checked}")
            self.done.setText(f"已訪 {checked} / {total}")
        self.progress.setRange(0,max(1,total))
        self.progress.setValue(checked)
        self.sync_route()
        self.undo_btn.setEnabled(self.book.can_undo(n))
        self.reset_btn.setText(" 刷新本區"+self.reset_name())
        self.reset_btn.setAccessibleName(self.reset_btn.text())
        self.canvas.update()
        self.layer.tick()

    def update_status(self):
        now=time.monotonic()
        r=self.current
        if r and r.pose and min(r.size)>0:
            width,height=r.size
            relative=r.hud/min(width/3840.,height/2160.)
            info=f"{width} × {height}　·　介面約 {relative:.0%}"
        else:
            info="自動偵測遊戲解析度"
        if self.resolution.text()!=info:
            self.resolution.setText(info)
            self.status.setToolTip(info)
        if r is None:
            title,tone="啟動定位中",MUTED
        else:
            title,tone={
                "waiting":("等待遊戲啟動",MUTED), "hidden":("遊戲已最小化",MUTED),
                "other":("等待地圖畫面",MUTED), "error":("擷取暫停",MUTED),
                "map_lost":("大地圖定位中",MUTED), "mini_lost":("小地圖定位中",MUTED),
                "map":("大地圖已對齊",ACCENT), "mini":("小地圖已定位",ACCENT)
            }.get(r.mode,("正在連線",MUTED))
        if r and r.pose and not self.opt("auto"):
            title,tone="自動記錄已暫停",MUTED
        if self.status.text()!=title:
            self.status.setText(title)
            self.dot.setStyleSheet(f"color:{tone};font-size:14px;")
        if self.book.warning:
            hint=self.book.warning
        elif self.msg_time>now:
            hint=self.msg
        elif r and r.message:
            hint=r.message
        elif not self.opt("overlay"):
            hint="圖層已關閉　·　Ctrl + F8 開啟"
        elif r and r.zone and r.zone!=self.zone:
            hint="遊戲目前在"+REGIONS[r.zone].name+"　·　開啟跟隨可切換"
        elif r and r.mode=="map" and not r.player:
            hint="沒有看到角色箭頭　·　拖曳地圖不會記錄"
        elif r and r.mode in ("map_lost","mini_lost"):
            hint="定位不穩時暫停記錄　·　可打開大地圖重新定位"
        elif r and r.mode=="waiting":
            hint="啟動 AzurPromilia 後會自動連線"
        elif r and r.mode=="mini" and r.player and self.zone==r.zone:
            target=self.book.target(r)
            if not target:
                hint=("本區沒有符合的點位　·　請調整圖層"
                      if not self.book.show_stars and not self.book.count(r.zone)[1]
                      else "本區已跑完　·　可刷新開始下一輪")
            else:
                hint=f"下一站 {target.label}　·　{target.direction}方約 {target.metres} m"
                if self.opt("front") and target.metres<=self.opt("near_limit"):
                    hint+="　·　近距離看小地圖"
                elif self.opt("front") and r.heading is None:
                    hint+="　·　等待視角"
        else:
            hint=("滑鼠停留查看名稱　·　點一下切換已訪" if self.book.uses_index else
                  "右鍵修正星彩路段　·　滾輪縮放" if self.book.show_stars else "點一下打勾　·　右鍵補點　·　滾輪縮放")
        if self.hint.text()!=hint:
            self.hint.setText(hint)
            self.hint.setToolTip(hint)

    def accept(self,r):
        if self.closing:
            return
        if self.live and r.pose and (r.stamp < self.mode_since or time.monotonic()-r.stamp > .76):
            return
        self.current=r
        if self.opt("follow") and r.zone:
            self.change_zone(r.zone)
        trail=self.book.patrol.get(r.zone) if self.book.show_stars else None
        old=trail.revision if trail else None
        ids=self.book.ingest(r)
        painted=trail and old!=trail.revision
        if ids:
            self.refresh_view()
            count,total=self.book.count(r.zone)
            what=self.book.label_for(r.zone,ids[0]) if len(ids)==1 else f"{len(ids)} 個點位"
            note=what+f"　已訪　{count} / {total}"
            if count==total and self.book.show_stars:
                note="本區點位和星彩已跑完" if trail.done else "本區點位已跑完　·　開始導星彩"
            self.note(note,2.0,self.opt("toast") and self.opt("overlay"))
        else:
            if painted and self.zone==r.zone:
                self.refresh_patrol()
            if painted and trail.done:
                self.note("本區星彩已巡完",2.0,self.opt("toast") and self.opt("overlay"))
            self.sync_route()
        self.canvas.accept(r)
        if self.live:
            self.layer.accept(r)
        self.update_status()

    def heartbeat(self):
        self.book.flush()
        if self.planner.result is not None:
            self.sync_route()
            self.layer.tick()
        if not self.live:
            self.update_status()
            return
        r=self.current
        if r and r.mode not in ("waiting","hidden","error") and time.monotonic()-r.stamp>1.35:
            self.accept(Reading("other",time.monotonic(),message="等待遊戲更新畫面"))
        game=game_window()
        active=bool(game and game==user.GetForegroundWindow() and is_visible_game(game))
        if active!=self.keys_bound:
            self.bind_keys(active)
        self.update_status()

    def bind_keys(self,bind):
        self.keys_bound=bind
        hw=int(self.winId())
        if bind:
            failed=[]
            for num in range(6,12):
                if user.RegisterHotKey(hw,100+num,0x4002,0x6f+num):
                    self.shortcuts.add(100+num)
                else:
                    failed.append("Ctrl+F"+str(num))
            self.keynote.setVisible(bool(failed))
            self.keynote.setText("快捷鍵已被其他程式使用　"+"、".join(failed))
        else:
            for key in self.shortcuts:
                user.UnregisterHotKey(hw,key)
            self.shortcuts.clear()

    def nativeEvent(self,eventType,message):
        msg=wt.MSG.from_address(int(message))
        if msg.message==0x0312 and hasattr(self,"shortcuts") and msg.wParam in self.shortcuts:
            if user.GetForegroundWindow()==game_window() and self.current:
                n=self.current.zone
                if msg.wParam==111:
                    self.switch_front()
                elif msg.wParam==106:
                    self.switch_guide()
                elif msg.wParam==108:
                    self.switch_overlay()
                elif msg.wParam==107 and n:
                    self.undo(n,True)
                elif msg.wParam==109:
                    self.mark_from_game()
                elif msg.wParam==110 and n:
                    self.arm_reset(True)
            return True,0
        return super().nativeEvent(eventType,message)

    def closeEvent(self,e):
        if self.updates.busy=="download":
            self.updates.close_requested=True
            self.updates.dismiss()
            e.ignore()
            return
        self.shutdown()
        e.accept()

    def shutdown(self):
        if self.closing:
            return
        self.closing=True
        self.updates.timer.stop()
        self.updates.cancel.set()
        self.ticker.stop()
        self.layer.timer.stop()
        if self.keys_bound:
            self.bind_keys(False)
        if self.feed:
            self.feed.stop()
        self.planner.stop()
        self.layer.dismiss()
        self.layer.close()
        if self.feed and self.feed.is_alive():
            self.feed.join(2.0)
        if not self.pending_update:
            self.book.save()
