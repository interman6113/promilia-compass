"""Pure overlay layout + a click-through topmost window restricted to game focus."""
from __future__ import annotations
from dataclasses import dataclass, field
import math
import time
from PyQt5.QtCore import Qt, QPointF, QRectF, QTimer
from PyQt5.QtGui import QColor,QPainter,QFont,QRegion,QPainterPath
from PyQt5.QtWidgets import QWidget

from atlas import FACE_LAYERS, Target
from desktop import user, client, is_visible_game, overlay_style, place_top
from ink import (icon_egg, line, font, TEXT, MINT, GOLD, LILAC, PATROL_NEW, LAYER_TONES,
                 path, itinerary, patrol_lines, patrol_ring)
from layers import visible_markers
from linkup import Board
from navigation import Front, project, navigation


@dataclass(frozen=True)
class Stamp:
    x: float
    y: float
    key: str
    kind: str
    checked: bool
    portrait: bytes = field(default=b"",repr=False,compare=False)
    anchor: tuple[float,float] | None = None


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
    manual: bool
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
    point_label: str = "蛋點"
    daily_count: str = ""
    board: Board | None = None
    mark_mode: str = ""

    @property
    def label_scale(self):
        # Preserve readable glyphs on 720p/900p. Never shift map coordinates.
        return max(1.,min(1.5,.92/self.ui))

    @property
    def stats_height(self):
        rows=sum(bool(s) for s in (self.count,self.daily_count,self.star_count))
        return (0,31,59,70)[rows] if self.tally or self.mode.startswith("map") else 0

    @property
    def card_height(self):
        return self.stats_height+(26 if self.mark_mode else 0)

    @property
    def corner_scale(self):
        # Leave room for the mode, three progress rows, the guide and O prompt.
        return min(self.label_scale,230./(99+self.card_height))

    @property
    def corner_shift(self):
        return max(0.,8-(82.5+(15.5-self.card_height)*self.corner_scale))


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


def alignment_hint(r):
    """Suggest the next step for the map currently on screen."""
    if r is None or r.mode in ("mini_lost","other"):
        return "按 M 開啟大地圖，自動對齊位置"
    if r.mode=="map_lost":
        return "請調整大地圖縮放，讓地形清楚可見"
    if r.mode=="map" and not r.player:
        return "請將橘色角色箭頭移回畫面內"
    return ""


def layout(r, book, toast=""):
    opts=book.settings
    if not book.running or r is None:
        return None
    if r.mode=="pairs":
        if not (opts["pairs"] and opts["overlay"] and r.board and r.board.moves):
            return None
        return Plan(*r.size,1.,1.,r.mode,(),"","","",False,False,board=r.board)
    if r.mode not in ("map","mini","map_lost","mini_lost"):
        return None
    if opts["overlay"] and not toast:
        toast=book.manual_prompt(r)
        # After the first fix, normal panning and brief terrain loss stay quiet.
        if not toast and not book.last_player:
            toast=alignment_hint(r)
    w,h=r.size
    ui=r.hud*2.
    scale=opts["icons"]*.01
    if not opts["overlay"] and not toast:
        return None
    big=r.mode in ("map","map_lost")
    if not big and not any(opts[k] for k in ("mini","guide","front","tally")) and not toast:
        return None
    pins=[]
    ctext=badge=daily_count=mark_mode=""
    guide=None
    front=None
    tally=False
    track=()
    focus=""
    patrol=join=centre=footprint=()
    star_count=trail_color=""
    if r.pose and opts["overlay"]:
        seen=set(book.zones[r.zone]["checked"])
        total=book.spots(r.zone) if book.show_points else []
        if book.show_daily:
            done,boxes=book.daily_count(r.zone)
            daily_count=f"{done} / {boxes}"
        if book.show_eggs or book.has_layers:
            listed=book.egg_spots(r.zone) if book.show_daily else total
            done=sum(s.key in seen for s in listed)
            ctext=f"{done} / {len(listed)}"
        badge="本區已訪"
        if book.show_stars:
            trail=book.patrol[r.zone]
            star_count=trail.label
            trail_color=PATROL_NEW[r.zone]
            def screen(xy):
                x,y=r.pose.screen(*xy)
                return round(x/ui,1),round(y/ui,1)
            if big or (r.player and opts["mini"]):
                patrol=tuple((painted,tuple(map(screen,coords))) for painted,coords in trail.parts)
            if big and r.player and not trail.done:
                radius=opts["patrol_radius"]*trail.units*r.pose.scale/ui
                footprint=(*screen(r.player),radius,radius)
            player=r.player or book.last_player.get(r.zone)
            aim=book.star_aim(r.zone,player)
            if aim and (big or opts["guide"]):
                total.append(aim)
                focus=aim.key
                if big and opts["route_lines"]:
                    join=(screen(player),screen(aim.xy))
        target=book.target(r) if r.player and not big else None
        if not big and r.player:
            cx,cy=r.pose.screen(*r.player)
            centre=(round(cx/ui,1),round(cy/ui,1))
            tally=opts["tally"]
            if opts["guide"]:
                guide=target
                focus=target.key if target else ""
            if opts["front"]:
                front=project(target,r.heading,w/ui,h/ui,opts["near_limit"])
        route=book.route
        station=target or (route.target if route and route.zone==r.zone else None)
        if book.show_stars and book.guiding_stars(r.zone):
            mark_mode="沿途自動塗色" if not trail.done else "本區已巡完"
        elif not total:
            mark_mode="本區無點位"
        elif not station and all(s.key in seen for s in total):
            mark_mode="本區已完成"
        elif station:
            mark_mode="完成後手動確認" if book.one_time(r.zone,station.key) else "經過自動打勾"
            if not big and station.kind=="tent":
                mark_mode="帳篷綠勾自動確認"
            elif not big and (point:=book.catalog.by_key[r.zone].get(station.key)) and point.layer in FACE_LAYERS:
                mark_mode="圖示消失自動確認"
        elif not book.resettable:
            mark_mode="完成後手動確認"
        elif not book.has_manual:
            mark_mode="經過自動打勾"
        if (big and book.show_points and not book.guiding_stars(r.zone) and
                route and route.zone==r.zone and route.target):
            focus=route.target.key
            if opts["route_lines"]:
                start=r.player or book.last_player.get(r.zone,route.origin)
                coords=[start]+[s.xy for s in route.preview]
                track=tuple((round(x/ui,1),round(y/ui,1)) for x,y in
                            (r.pose.screen(*xy) for xy in coords))
        candidates=[]
        anchors={}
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
                dx,dy=(px-cx)/ui,(py-cy)/ui
                radius=math.hypot(dx,dy)
                if radius>80:
                    continue
                # Keep the player arrow readable even when standing on a chest.
                # Only the artwork moves. Routing and visits use the real spot.
                if (spot.kind=="chest" or spot.icon_kind=="tent") and not checked:
                    clearance=13.+12.*scale
                    if radius<clearance:
                        anchors[spot.key]=(round(x,1),round(y,1))
                        ux,uy=(dx/radius,dy/radius) if radius>=2 else (0.,-1.)
                        x,y=cx/ui+ux*clearance,cy/ui+uy*clearance
                elif radius<10:
                    continue
            candidates.append((spot,x,y,checked))
        if book.uses_index:
            candidates=visible_markers(candidates,focus,(26 if big else 16)*scale)
        pins=[Stamp(round(x,1),round(y,1),spot.key,spot.icon_kind,checked,spot.portrait,anchors.get(spot.key))
              for spot,x,y,checked in candidates]
    elif r.mode=="map_lost" and opts["overlay"]:
        badge="等待地圖對齊"
    if not big and not (pins or toast or guide or tally or front or patrol):
        return None
    return Plan(w,h,ui,scale,r.mode,tuple(pins),ctext,badge,toast,
                bool(book.locked and book.lock_zone==r.zone),not opts["overlay"],guide,front,opts["arrows"]*.01,
                track,focus,r.side,tally,patrol,trail_color,star_count,join,centre,footprint,
                book.point_label,daily_count,
                mark_mode=mark_mode)


def _chip(p, rect):
    p.setPen(line(QColor(187,236,218,135),.9))
    p.setBrush(QColor(10,32,32,224))
    p.drawRoundedRect(rect,10,10)


def corner_transform(p,plan):
    p.translate(273,82.5+plan.corner_shift)
    p.scale(plan.corner_scale,plan.corner_scale)
    p.translate(-273,-82.5)


def progress_chip(p, plan, big=False):
    p.save()
    rows=[row for row in ((plan.count,plan.point_label,"normal",MINT),
                         (plan.daily_count,"寶箱","chest",GOLD),
                         (plan.star_count,"星彩","patrol",LILAC)) if row[0]]
    if not plan.stats_height:
        rows=[]
    height=plan.card_height
    step=plan.stats_height/max(1,len(rows))
    if big:
        p.translate(54,103+(height-plan.stats_height)*plan.label_scale/2)
        p.scale(plan.label_scale,plan.label_scale)
        p.translate(0,-height/2)
    else:
        corner_transform(p,plan)
        p.translate(273,98-height)
    _chip(p,QRectF(0,0,174,height))
    if plan.mark_mode:
        p.setFont(font(13,QFont.Bold))
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(8,0,158,26),Qt.AlignCenter,plan.mark_mode)
        p.translate(0,26)
    for i,(txt,title,kind,tone) in enumerate(rows):
        y=i*step
        if i or plan.mark_mode:
            p.setPen(line(QColor(198,230,225,60),.7))
            p.drawLine(QPointF(10,y),QPointF(164,y))
        icon_egg(p,16,y+step/2,.66 if len(rows)==3 else .76,kind,kind=="normal")
        p.setPen(QColor(TEXT))
        p.setFont(font(13,QFont.Bold))
        label=title+("已巡" if kind=="patrol" else "已訪")
        p.drawText(QRectF(32,y,65,step),Qt.AlignLeft|Qt.AlignVCenter,label)
        p.setPen(QColor(tone))
        for size in range(16 if len(rows)==3 else 17,10,-1):
            p.setFont(font(size,QFont.Bold,True))
            if p.fontMetrics().horizontalAdvance(txt)<=75:
                break
        p.drawText(QRectF(87,y,76,step),Qt.AlignRight|Qt.AlignVCenter,txt)
    p.restore()


def compass(p, plan):
    # Direction uses the same north-up coordinates as the circular minimap.
    # Keep the target card visible when its egg comes inside the circle.
    guide,factor,locked=plan.guide,plan.arrow,plan.manual
    angle=math.degrees(guide.angle)
    stars=guide.kind=="patrol"
    accent=LILAC if stars else LAYER_TONES.get(guide.kind,GOLD)
    p.save()
    if not guide.on_mini:
        p.translate(145,123)
        p.rotate(angle)
        p.translate(89,0)
        p.scale(factor,factor)
        tip=path([(8,0),(-7,-7.5),(-4.4,0),(-7,7.5)],True)
        p.setBrush(QColor(accent))
        p.setPen(line("#172923",2.65))
        p.drawPath(tip)
        p.setPen(line("#fff5c6",.72))
        p.drawPath(tip)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(accent).darker(132) if guide.title else QColor("#b179fd" if stars else "#ffaf35"))
        p.drawPath(path([(6.8,0),(-3.9,0),(-6.2,6.6)],True))
        p.restore()
        p.save()
    corner_transform(p,plan)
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
    if guide.title:
        icon_egg(p,60,15,.88 if guide.portrait else .65,guide.kind,portrait=guide.portrait)
        p.setPen(QColor(accent))
        name=p.fontMetrics().elidedText(guide.label,Qt.ElideRight,94)
        p.drawText(QRectF(72,5,95,20),Qt.AlignVCenter|Qt.AlignLeft,name)
    else:
        p.setPen(QColor("#bee4d5"))
        p.drawText(QRectF(53,5,56,20),Qt.AlignVCenter|Qt.AlignLeft,"巡查" if stars else "已鎖定" if locked else "下一站")
        icon_egg(p,118,14.8,.55,guide.kind)
        p.setFont(font(12,QFont.Bold,not stars))
        p.setPen(QColor(accent))
        p.drawText(QRectF(129,5,40,20),Qt.AlignVCenter|Qt.AlignLeft,guide.label)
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


def draw_pairs(p,board):
    """Match the labels without painting over the sprites or the countdown."""
    p.save()
    p.translate(board.left,board.top)
    p.scale(board.pitch/100.,board.pitch/100.)
    dark="#112625"
    tones=("#61ffd2","#ffda63","#9dcaff")
    radius=max(14.,min(19.,910/board.pitch))
    def centre(cell):
        row,col=cell
        # Compress the outside lane into the wooden rim rather than the timer.
        return (100*min(board.cols-.34,max(-.66,col)),100*min(board.rows-.34,max(-.66,row)))
    for idx in reversed(range(len(board.moves))):
        move=board.moves[idx]
        tone=tones[idx]
        coords=[centre(c) for c in move.points]
        for end,near in ((0,1),(-1,-2)):
            x,y=coords[end]
            u,v=coords[near]
            f=29/math.hypot(u-x,v-y)
            coords[end]=(x+(u-x)*f,y+(v-y)*f)
        wire=path(coords)
        p.setBrush(Qt.NoBrush)
        for colour,weight in ((dark,10),(tone,5.6)):
            p.setPen(line(colour,weight))
            p.drawPath(wire)
        for cell in (move.points[0],move.points[-1]):
            x,y=centre(cell)
            face=QRectF(x-42,y-42,84,84)
            p.setBrush(Qt.NoBrush)
            for colour,weight in ((dark,7.3),(tone,3.6)):
                p.setPen(line(colour,weight))
                p.drawRoundedRect(face,8,8)
            badge=QRectF(x-32-radius,y-32-radius,radius*2,radius*2)
            p.setPen(line(dark,3))
            p.setBrush(QColor(tone))
            p.drawEllipse(badge)
            p.setFont(font(radius*1.52,QFont.Black,True))
            p.setPen(QColor(dark))
            p.drawText(badge,Qt.AlignCenter,str(idx+1))
    p.restore()


def chest_leader(p,item,centre):
    x,y=item.anchor
    distance=math.hypot(x-centre[0],y-centre[1])
    # When the real point sits under the arrow, outline the arrow instead
    # of drawing over its centre or suggesting a direction at zero distance.
    if distance<10:
        x,y=centre
        radius=10.
    else:
        radius=2.
    dx,dy=item.x-x,item.y-y
    length=math.hypot(dx,dy)
    if length<=radius:
        return
    p.save()
    p.setBrush(Qt.NoBrush)
    start=QPointF(x+radius*dx/length,y+radius*dy/length)
    for tone,stroke in (("#102626",3.),(GOLD,1.3)):
        p.setPen(line(tone,stroke))
        p.drawLine(start,QPointF(item.x,item.y))
        p.drawEllipse(QPointF(x,y),radius,radius)
    p.restore()


def render(p, plan, width, height):
    if plan is None:
        return
    p.save()
    p.scale(width*plan.ui/plan.w,height*plan.ui/plan.h)
    w,h=plan.w/plan.ui,plan.h/plan.ui
    p.setRenderHint(QPainter.Antialiasing,True)
    p.setRenderHint(QPainter.TextAntialiasing,True)
    if plan.board:
        draw_pairs(p,plan.board)
        p.restore()
        return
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
    for item in sorted(plan.pins,key=lambda a:(a.key==plan.focus,not a.checked)):
        target=item.key==plan.focus
        if item.anchor:
            chest_leader(p,item,plan.centre)
        icon_egg(p,item.x,item.y,plan.icon*(.97 if big else .72 if target else .64),
                 item.kind,item.checked,emphasis=target,subdued=True,portrait=item.portrait)
    if not big and (plan.tally or plan.mark_mode):
        progress_chip(p,plan)
    if plan.guide:
        compass(p,plan)
    if plan.front:
        navigation(p,plan.front,w,h,plan.label_scale)
    if big and plan.card_height and not plan.hidden:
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
            corner_transform(p,plan)
        p.setFont(font(16 if big else 14,QFont.Bold))
        message=p.fontMetrics().elidedText(plan.toast,Qt.ElideRight,590 if big else 316)
        tw=p.fontMetrics().horizontalAdvance(message)+(42 if big else 26)
        msg=QRectF((w-tw)/2, h*.166, tw,42) if big else QRectF(273,165,tw,32)
        _chip(p,msg)
        p.setPen(QColor(TEXT))
        p.drawText(msg,Qt.AlignCenter,message)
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

    def clear_target(self):
        self.reading=None
        self.flash=""
        self.flash_until=0.
        self.dismiss()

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
        toast=self.flash if now<self.flash_until else ""
        plan=layout(r,self.book,toast)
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
            height=max(239,86+plan.corner_shift+116*plan.corner_scale)*plan.ui/plan.h
            if plan.front:
                width=max(width,.74+112*plan.label_scale*plan.ui/plan.w)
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
