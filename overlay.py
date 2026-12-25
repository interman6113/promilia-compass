"""Pure overlay layout + a click-through topmost window restricted to game focus."""
from __future__ import annotations
from dataclasses import dataclass
import math
import time
from PyQt5.QtCore import Qt, QPointF, QRectF, QTimer
from PyQt5.QtGui import QColor,QPainter,QFont,QRegion,QPainterPath
from PyQt5.QtWidgets import QWidget

from atlas import Target
from desktop import user, client, is_visible_game, overlay_style, place_top
from ink import (icon_egg, line, font, TEXT, MINT, GOLD, LILAC, PATROL_NEW,
                 path, itinerary, patrol_lines, patrol_ring)
from navigation import Front, project, navigation


@dataclass(frozen=True)
class Stamp:
    x: float
    y: float
    key: str
    kind: str
    checked: bool


@dataclass(frozen=True)
class Plan:
    w: int
    h: int
    ui: float
    icon: float
    mode: str
    pins: tuple
    count: str
    badge: str
    toast: str
    paused: bool
    hidden: bool
    guide: Target | None = None
    front: Front | None = None
    arrow: float = 1.55
    route: tuple = ()
    focus: str = ""
    side: bool = False
    tally: bool = False
    patrol: tuple = ()
    trail_color: str = ""
    star_count: str = ""
    join: tuple = ()
    centre: tuple = ()
    footprint: tuple = ()

    @property
    def label_scale(self):
        # Preserve readable glyphs on 720p/900p. Never shift map coordinates.
        return max(1.,min(1.5,.92/self.ui))


def over_control(x,y,w,h,side):
    # Coordinates here are in the UI's 1920x1080 design space.
    if side and x>w-496:
        return True
    if x<334 and y<201:
        return True
    if y<80 and (abs(x-w*.5)<98 or x>w-350):
        return True
    if y>h-110 and abs(x-w*.5)<230:
        return True
    if (x<165 and y>h-210) or (x>w-145 and y>h-218):
        return True
    if x>w-108 and h-509<y<h-228:
        return True
    return False


def layout(r, book, toast=""):
    opts=book.settings
    if r is None or r.mode not in ("map","mini","map_lost","mini_lost"):
        return None
    w,h=r.size
    ui=r.hud*2.
    scale=opts["icons"]*.01
    if not opts["overlay"] and not toast:
        return None
    big=r.mode in ("map","map_lost")
    if not big and not any(opts[k] for k in ("mini","guide","front","tally")) and not toast:
        return None
    pins=[]
    ctext=badge=""
    guide=None
    front=None
    tally=False
    track=()
    focus=""
    patrol=join=centre=footprint=()
    star_count=trail_color=""
    if r.pose and opts["overlay"]:
        seen=book.zones[r.zone]["checked"]
        total=book.spots(r.zone) if book.show_eggs else []
        if book.show_eggs:
            done,count=book.count(r.zone)
            ctext=f"{done} / {count}"
        badge="本輪已去過" if opts["auto"] else "記錄已暫停"
        if book.show_stars:
            trail=book.patrol[r.zone]
            star_count=trail.label
            trail_color=PATROL_NEW[r.zone]
            def screen(xy):
                x,y=r.pose.screen(*xy)
                return round(x/ui,1),round(y/ui,1)
            if big or (r.player and opts["mini"]):
                patrol=tuple((painted,tuple(map(screen,coords))) for painted,coords in trail.parts)
            if big and r.player and opts["auto"] and not trail.done:
                radius=opts["patrol_radius"]*trail.units*r.pose.scale/ui
                footprint=(*screen(r.player),radius,radius)
            player=r.player or book.last_player.get(r.zone)
            aim=book.star_aim(r.zone,player)
            if aim and (big or opts["guide"]):
                total.append(aim)
                focus=aim.key
                if big and opts["route_lines"]:
                    join=(screen(player),screen(aim.xy))
        if not big and r.player:
            cx,cy=r.pose.screen(*r.player)
            centre=(round(cx/ui,1),round(cy/ui,1))
            tally=opts["tally"]
            target=book.target(r)
            if opts["guide"]:
                guide=target
                focus=target.key if target else ""
            if opts["front"]:
                front=project(target,r.heading,w/ui,h/ui,opts["near_limit"])
        route=book.route
        if (big and book.show_eggs and not book.guiding_stars(r.zone) and
                opts["route_lines"] and route and route.zone==r.zone and route.target):
            start=r.player or book.last_player.get(r.zone,route.origin)
            coords=[start]+[s.xy for s in route.stops]
            track=tuple((round(x/ui,1),round(y/ui,1)) for x,y in
                        (r.pose.screen(*xy) for xy in coords))
            focus=route.target.key
        for spot in total:
            checked=spot.key in seen
            if checked and opts["hide"]:
                continue
            px,py=r.pose.screen(*spot.xy)
            x,y=px/ui,py/ui
            if not (10<x<w/ui-10 and 12<y<h/ui-12):
                continue
            if big:
                if over_control(x,y,w/ui,h/ui,r.side):
                    continue
            else:
                if not r.player or (not opts["mini"] and (not guide or guide.key!=spot.key)):
                    continue
                radius=math.hypot(px-cx,py-cy)/ui
                if radius>80 or radius<10:
                    continue
            pins.append(Stamp(round(x,1),round(y,1),spot.key,spot.kind,checked))
    elif r.mode=="map_lost" and opts["overlay"]:
        badge="等待地圖對齊"
    if not big and not (pins or toast or guide or tally or front or patrol):
        return None
    return Plan(w,h,ui,scale,r.mode,tuple(pins),ctext,badge,toast,
                not opts["auto"],not opts["overlay"],guide,front,opts["arrows"]*.01,
                track,focus,r.side,tally,patrol,trail_color,star_count,join,centre,footprint)


def _chip(p, rect):
    p.setPen(line(QColor(187,236,218,135),.9))
    p.setBrush(QColor(10,32,32,224))
    p.drawRoundedRect(rect,10,10)


def corner_transform(p,scale):
    p.translate(273,82.5)
    p.scale(scale,scale)
    p.translate(-273,-82.5)


def progress_chip(p, plan, big=False):
    p.save()
    both=bool(plan.count and plan.star_count)
    height=59 if both else 31
    if big:
        p.translate(54,103)
        p.scale(plan.label_scale,plan.label_scale)
        p.translate(0,-height/2)
    else:
        corner_transform(p,plan.label_scale)
        p.translate(273,98-height)
    _chip(p,QRectF(0,0,174,height))
    if both:
        p.setPen(line(QColor(198,230,225,60),.7))
        p.drawLine(QPointF(10,29.5),QPointF(164,29.5))
    for stars,txt in [(False,plan.count),(True,plan.star_count)]:
        if not txt:
            continue
        y=28 if stars and both else 0
        icon_egg(p,16,y+15.5,.76,"patrol" if stars else "normal",not stars)
        p.setPen(QColor(TEXT if not plan.paused else GOLD))
        p.setFont(font(13,QFont.Bold))
        label=("星彩已巡" if stars else "蛋點已訪") if not plan.paused else ("星彩暫停" if stars else "蛋點暫停")
        p.drawText(QRectF(32,y,65,31),Qt.AlignLeft|Qt.AlignVCenter,label)
        p.setPen(QColor(LILAC if stars else MINT))
        p.setFont(font(17,QFont.Bold,True))
        p.drawText(QRectF(90,y,72,31),Qt.AlignRight|Qt.AlignVCenter,txt)
    p.restore()


def compass(p, guide, factor, legibility):
    # Direction uses the same north-up coordinates as the circular minimap.
    # Keep the target card visible when its egg comes inside the circle.
    angle=math.degrees(guide.angle)
    stars=guide.kind=="patrol"
    accent=LILAC if stars else GOLD
    p.save()
    if not guide.on_mini:
        p.translate(145,123)
        p.rotate(angle)
        p.translate(89,0)
        p.scale(factor,factor)
        tip=path([(8,0),(-7,-7.5),(-4.4,0),(-7,7.5)],True)
        p.setBrush(QColor(LILAC if stars else "#ffdf83"))
        p.setPen(line("#172923",2.65))
        p.drawPath(tip)
        p.setPen(line("#fff5c6",.72))
        p.drawPath(tip)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#b179fd" if stars else "#ffaf35"))
        p.drawPath(path([(6.8,0),(-3.9,0),(-6.2,6.6)],True))
        p.restore()
        p.save()
    corner_transform(p,legibility)
    p.translate(273,103)
    _chip(p,QRectF(0,0,174,57))
    p.setPen(line("#58736a",1.))
    p.setBrush(QColor("#233e36"))
    p.drawEllipse(QPointF(27,28.5),18,18)
    p.save()
    p.translate(27,28.5)
    p.rotate(angle)
    p.setBrush(QColor(accent))
    p.setPen(line("#fff3c3",1.1))
    p.drawPath(path([(12,0),(-8.4,-8),(-4.5,0),(-8.4,8)],True))
    p.restore()
    p.setFont(font(12,QFont.Bold))
    p.setPen(QColor("#bee4d5"))
    p.drawText(QRectF(53,5,56,20),Qt.AlignVCenter|Qt.AlignLeft,"巡查" if stars else "下一站")
    icon_egg(p,118,14.8,.55,guide.kind)
    p.setFont(font(12,QFont.Bold,not stars))
    p.setPen(QColor(accent))
    p.drawText(QRectF(129,5,40,20),Qt.AlignVCenter|Qt.AlignLeft,guide.key)
    p.setPen(QColor(TEXT))
    p.setFont(font(15 if guide.metres>=1000 else 17,QFont.Bold,True))
    p.drawText(QRectF(53,24,72,27),Qt.AlignVCenter|Qt.AlignLeft,f"~{guide.metres} m")
    p.setPen(QColor(accent))
    p.setFont(font(15,QFont.Bold))
    p.drawText(QRectF(125,24,35,27),Qt.AlignVCenter|Qt.AlignRight,guide.direction)
    p.restore()


def draw_route(p,plan,w,h):
    p.save()
    w,h=round(w),round(h)
    mask=QRegion(9,9,w-(505 if plan.side else 18),h-18)
    for x,y,dx,dy in [(0,0,334,201),(w//2-98,0,196,80),(w-350,0,350,80),
                      (w//2-230,h-110,460,110),(0,h-210,165,210),
                      (w-145,h-218,145,218),(w-108,h-509,108,281)]:
        mask-=QRegion(x,y,dx,dy)
    p.setClipRegion(mask,Qt.IntersectClip)
    if plan.footprint:
        patrol_ring(p,*plan.footprint)
    if plan.patrol:
        patrol_lines(p,plan.patrol,plan.trail_color,1.,plan.join)
    itinerary(p,plan.route)
    p.restore()


def render(p, plan, width, height):
    if plan is None:
        return
    p.save()
    p.scale(width*plan.ui/plan.w,height*plan.ui/plan.h)
    w,h=plan.w/plan.ui,plan.h/plan.ui
    p.setRenderHint(QPainter.Antialiasing,True)
    p.setRenderHint(QPainter.TextAntialiasing,True)
    big=plan.mode.startswith("map")
    if big and (plan.route or plan.patrol):
        draw_route(p,plan,w,h)
    elif plan.patrol and plan.centre:
        p.save()
        circle=QPainterPath()
        for radius in (82,10):
            circle.addEllipse(QPointF(*plan.centre),radius,radius)
        p.setClipPath(circle,Qt.IntersectClip)
        patrol_lines(p,plan.patrol,plan.trail_color,.88)
        p.restore()
    for item in sorted(plan.pins,key=lambda a:not a.checked):
        target=item.key==plan.focus
        icon_egg(p,item.x,item.y,plan.icon*(.97 if big else .72 if target else .64),
                 item.kind,item.checked,emphasis=target,subdued=True)
    if plan.tally:
        progress_chip(p,plan)
    if plan.guide:
        compass(p,plan.guide,plan.arrow,plan.label_scale)
    if plan.front:
        navigation(p,plan.front,w,h,plan.label_scale)
    if big and (plan.count or plan.star_count) and not plan.hidden:
        progress_chip(p,plan,True)
    elif big and plan.badge and not plan.hidden:
        p.save()
        p.translate(54,104)
        p.scale(plan.label_scale,plan.label_scale)
        p.translate(-54,-104)
        _chip(p,QRectF(54,85,150,38))
        icon_egg(p,73,104,.76)
        p.setFont(font(14,QFont.Bold))
        p.setPen(QColor(GOLD))
        p.drawText(QRectF(90,85,98,38),Qt.AlignVCenter|Qt.AlignLeft,plan.badge)
        p.restore()
    if plan.toast:
        if big:
            p.translate(w*.5,h*.166)
            p.scale(plan.label_scale,plan.label_scale)
            p.translate(-w*.5,-h*.166)
        else:
            corner_transform(p,plan.label_scale)
        p.setFont(font(16 if big else 14,QFont.Bold))
        tw=p.fontMetrics().horizontalAdvance(plan.toast)+(42 if big else 26)
        msg=QRectF((w-tw)/2, h*.166, tw,42) if big else QRectF(273,165,tw,32)
        _chip(p,msg)
        p.setPen(QColor(TEXT))
        p.drawText(msg,Qt.AlignCenter,plan.toast)
    p.restore()


class Overlay(QWidget):
    def __init__(self,book):
        super().__init__(None, Qt.FramelessWindowHint|Qt.Tool|Qt.WindowStaysOnTopHint|
                         Qt.WindowDoesNotAcceptFocus|Qt.WindowTransparentForInput|Qt.NoDropShadowWindowHint)
        self.book=book
        self.reading=None
        self.plan=None
        self.rect_cache=None
        self.paint_ratio=(1.,1.)
        self.flash=""
        self.flash_until=0.
        self.setWindowTitle("星原尋蛋 · 地圖圖層")
        self.setAttribute(Qt.WA_ShowWithoutActivating,True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents,True)
        self.setAttribute(Qt.WA_TranslucentBackground,True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_QuitOnClose,False)
        self.id=int(self.winId())
        overlay_style(self.id)
        self.timer=QTimer(self)
        self.timer.setInterval(70)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def inform(self,msg,secs=1.8):
        self.flash=msg
        self.flash_until=time.monotonic()+secs
        self.tick()

    def accept(self,reading):
        self.reading=reading
        self.tick()

    def dismiss(self):
        if self.isVisible():
            self.hide()
        self.plan=None
        self.rect_cache=None

    def tick(self):
        r=self.reading
        now=time.monotonic()
        if (not r or not r.hwnd or r.hwnd != user.GetForegroundWindow()
                or not is_visible_game(r.hwnd) or now-r.stamp>.72):
            self.dismiss()
            return
        plan=layout(r,self.book,self.flash if now<self.flash_until else "")
        if not plan:
            self.dismiss()
            return
        box=client(r.hwnd)
        if box is None or min(box[2:])<320 or abs(box[2]/box[3]-plan.w/plan.h)>.035:
            self.dismiss()
            return
        full_w,full_h=box[2],box[3]
        if plan.mode.startswith("mini"):
            # Stable bounds avoid reallocating on every turn of the camera.
            end=273+(357 if plan.toast else 196)*plan.label_scale
            width=end*plan.ui/plan.w
            height=max(239,86+116*plan.label_scale)*plan.ui/plan.h
            if plan.front:
                width=max(width,.74+88*plan.label_scale*plan.ui/plan.w)
                height=max(height,.438+25*plan.ui/plan.h)
            box=(box[0],box[1],min(full_w,math.ceil(width*full_w)),
                 min(full_h,math.ceil(height*full_h)))
        self.paint_ratio=(full_w/box[2],full_h/box[3])
        changed=self.plan!=plan
        self.plan=plan
        if not self.isVisible() or self.rect_cache!=box:
            self.rect_cache=box
            self.setUpdatesEnabled(False)
            # Set geometry in physical pixels. Qt then reports the proper logical paint size
            # for this monitor, even if the panel lives on a different DPI display.
            self.show()
            overlay_style(self.id)
            place_top(self.id,box)
            self.setUpdatesEnabled(True)
            changed=True
        if changed:
            self.update()

    def paintEvent(self,e):
        p=QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(),Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        render(p,self.plan,self.width()*self.paint_ratio[0],self.height()*self.paint_ratio[1])
        p.end()
