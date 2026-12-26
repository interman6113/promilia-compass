"""Vector ink for the control panel and the non-interactive Windows overlay."""
from __future__ import annotations
from functools import lru_cache
import math

from PyQt5.QtCore import Qt, QPointF, QRectF, QSize
from PyQt5.QtGui import (QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPixmap, QPolygonF, QRadialGradient)
import ui_theme

TEXT = "#f1f6f2"
DIM = "#a5bcb7"
MINT = "#73e6c1"
GOLD = "#ffda8b"
INK = "#102624"
PATROL_NEW = {"west": "#ffdc41", "east": "#ff993e"}
LILAC = "#e1c2ff"
LAYER_TONES = {
    "chest": "#ffd080", "puzzle": "#89dcff", "gather": "#b8ee83",
    "kibo": "#ffa99e", "boss": "#ff8688", "challenge": "#dbb4ff",
    "collect": "#ffb6e7", "facility": "#e1dad3", "tele": "#84efe5",
    "tent": "#fff3d3",
}
COLORS = {
    "normal": ("#fffdeb","#ffe28b","#efac48","#955922"),
    "stripe": ("#fff3da","#ffc89d","#ed865c","#a34931"),
    "amber": ("#ffdc6d","#f48835","#bd4923","#7f3428"),
    "gold": ("#fffbdd","#ffd04d","#f07821","#b45622"),
    "purple": ("#ffe7ff","#c47eff","#7537c7","#451597"),
    "blue": ("#e1ffff","#45dafa","#1282cc","#004ea5"),
    "red": ("#ffdfce","#ff6b61","#cd253f","#7b1533"),
    "green": ("#f0ffc2","#aeec6b","#59b65a","#2d803e"),
    "custom": ("#e2fffe","#84fff4","#2ccdb9","#127c71"),
}


def font(size, weight=QFont.Normal, latin=False):
    f = QFont("Segoe UI" if latin else "Microsoft JhengHei UI")
    f.setPixelSize(round(size))
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def line(color, width):
    return QPen(QColor(color),width,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin)


def path(points, close=False):
    p = QPainterPath(QPointF(*points[0]))
    for xy in points[1:]:
        p.lineTo(*xy)
    if close:
        p.closeSubpath()
    return p


def itinerary(p,points,scale=1.):
    """The line to the next egg is solid. Later legs use dashes and small arrows."""
    if len(points)<2:
        return
    p.save()
    p.setBrush(Qt.NoBrush)
    for first in (False,True):
        coords=points[:2] if first else points[1:]
        if len(coords)<2:
            continue
        trace=path(coords)
        color=QColor("#ffe393") if first else QColor(148,255,223,214)
        p.setPen(line(QColor(6,33,31,205 if first else 145),(5.2 if first else 3.5)*scale))
        p.drawPath(trace)
        stroke=line(color,(2.7 if first else 1.65)*scale)
        if not first:
            stroke.setDashPattern([4,3.3])
        p.setPen(stroke)
        p.drawPath(trace)
        for (x,y),(xx,yy) in zip(coords,coords[1:]):
            d=math.hypot(xx-x,yy-y)
            if d<(38 if first else 51)*scale:
                continue
            p.save()
            p.translate((x+xx)/2,(y+yy)/2)
            p.rotate(math.degrees(math.atan2(yy-y,xx-x)))
            s=scale*(1.1 if first else .87)
            p.scale(s,s)
            p.setPen(line(QColor(8,34,31,235),1.6))
            p.setBrush(color)
            p.drawPath(path([(6.5,0),(-4,-5),(-2,0),(-4,5)],True))
            p.restore()
    p.restore()


def star(p, x, y, r, color):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(path([(x,y-r),(x+r*.27,y-r*.25),(x+r,y),(x+r*.27,y+r*.25),
                     (x,y+r),(x-r*.27,y+r*.25),(x-r,y),(x-r*.27,y-r*.25)],True))


def patrol_ring(p, x, y, rx, ry):
    """Show the current ground footprint behind the trail and the map pins."""
    p.save()
    p.setBrush(QColor(172,109,252,28))
    p.setPen(line(QColor(31,15,56,125),3.2))
    p.drawEllipse(QPointF(x,y),rx,ry)
    p.setBrush(Qt.NoBrush)
    p.setPen(line(QColor(230,197,255,232),1.45))
    p.drawEllipse(QPointF(x,y),rx,ry)
    p.restore()


def patrol_lines(p, parts, color, scale=1., connector=()):
    """Trace actual coverage continuously. Draw gaps last to keep short ones visible."""
    p.save()
    p.setBrush(Qt.NoBrush)
    for seen, coords in sorted(parts, key=lambda pair:not pair[0]):
        q = path(coords)
        width = 4.4 if seen else 2.7
        p.setPen(line(QColor(26,16,40,195) if seen else QColor(42,24,9,196),(width+2.2)*scale))
        p.drawPath(q)
        p.setPen(line("#b07bfa" if seen else color, width*scale))
        p.drawPath(q)
        if seen:
            p.setPen(line(LILAC,1.35*scale))
            p.drawPath(q)
    if connector:
        ray=path(connector)
        p.setPen(line(QColor(40,16,69,177),4*scale))
        p.drawPath(ray)
        pen=line("#fff1ff",2.*scale)
        pen.setDashPattern([3.2,3.2])
        p.setPen(pen)
        p.drawPath(ray)
    p.restore()


def egg_path():
    q = QPainterPath(QPointF(.1, -11.6))
    q.cubicTo(5.2,-11.6,9.1,-3.5,9.1,2.4)
    q.cubicTo(9.1,8.3,5.2,11.4,.1,11.4)
    q.cubicTo(-5.0,11.4,-9.1,8.3,-9.1,2.4)
    q.cubicTo(-9.1,-3.5,-5.1,-11.6,.1,-11.6)
    q.closeSubpath()
    return q


def layer_glyph(p, kind, *, monochrome=False):
    """Small high-contrast pictograms shared by the list, map and navigation."""
    tone=ui_theme.MUTED if monochrome else LAYER_TONES[kind]
    if not monochrome:
        p.setPen(line("#0b2025",4.2))
        p.setBrush(QColor("#132931"))
        p.drawEllipse(QPointF(),10.9,10.9)
        p.setPen(line(tone,1.6))
        p.drawEllipse(QPointF(),10.8,10.8)
    p.setBrush(QColor(tone))
    p.setPen(Qt.NoPen)
    if kind=="chest":
        p.drawRoundedRect(QRectF(-7,-5.8,14,11.6),2.3,2.3)
        p.setPen(line(ui_theme.BASE if monochrome else "#57351d",1.7))
        p.drawLine(QPointF(-7,-1),QPointF(7,-1))
        p.drawRoundedRect(QRectF(-1.6,-1.8,3.2,3.8),.7,.7)
    elif monochrome and kind in ("umi","element"):
        # Minimap silhouettes in the picker. Keep normal category colours
        # and pins on the map so the overlay is distinct from game icons.
        if kind=="umi":
            p.drawPath(path([(-5,-9),(0,-3),(5,-9),(5,7),(2,6),
                             (0,7),(-2,6),(-5,7)],True))
        else:
            p.drawEllipse(QPointF(0,2.2),6.4,5.5)
            for sign in (-1,1):
                p.drawPath(path([(0,-2),(sign*1.5,-6),(sign*6.6,-8),
                                 (sign*5,-3),(sign*2,0)],True))
        p.setBrush(QColor(ui_theme.BASE))
        for x in (-2.1,2.1):
            p.drawEllipse(QPointF(x,1.8),1.1,1.5)
    elif kind=="puzzle":
        p.drawPath(path([(0,-8),(8,0),(0,8),(-8,0)],True))
        p.setPen(line(ui_theme.BASE if monochrome else "#15526d",2.1))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(),3.1,3.1)
    elif kind=="gather":
        leaf=QPainterPath(QPointF(-4.5,4.5))
        leaf.cubicTo(-9,-3,1,-6,6,-6)
        leaf.cubicTo(6,1,3,8,-4.5,4.5)
        p.drawPath(leaf)
        p.setPen(line(ui_theme.BASE if monochrome else "#396639",1.7))
        p.drawLine(QPointF(-5,5),QPointF(2.5,-2))
        p.setPen(line(tone,1.8))
        p.drawLine(QPointF(-6.6,6.6),QPointF(-4,4))
    elif kind=="kibo":
        for x,y in ((-5.6,-1.9),(-2.1,-5.1),(2.1,-5.1),(5.6,-1.9)):
            p.drawEllipse(QPointF(x,y),1.65,2.1)
        p.drawEllipse(QPointF(0,3.3),4.9,3.5)
    elif kind=="tent":
        # One-colour pennant and canopy, with an open doorway at small sizes.
        p.drawPath(path([(-.8,-8.9),(5,-7.1),(.8,-5.7),(.8,-4.6),
                         (8.6,1.1),(-8.6,1.1),(-.8,-4.6)],True))
        p.drawPath(path([(-6.3,2.1),(6.3,2.1),(7,6.2),(2.4,6.2),
                         (0,2.3),(-2.4,6.2),(-7,6.2)],True))
        p.setBrush(QColor(ui_theme.BASE if monochrome else "#132931"))
        for sign in (-1,1):
            p.drawPath(path([(.35*sign,-3.5),(4.9*sign,1.2),(2.5*sign,1.2)],True))
    elif kind=="challenge":
        p.drawPath(path([(-4,7),(-4,-7),(6,-4),(-2,0),(-2,7)],True))
    elif kind=="boss":
        p.drawPath(path([(-7,-4),(-3,-1),(0,-7),(3,-1),(7,-4),(5,5),(-5,5)],True))
    elif kind=="tele":
        p.drawPath(path([(0,-8),(6,6),(0,3),(-6,6)],True))
    elif kind=="facility":
        p.drawPath(path([(-8,0),(0,-7),(8,0),(6,0),(6,6),(1.5,6),
                         (1.5,1),(-1.5,1),(-1.5,6),(-6,6),(-6,0)],True))
    else:
        star(p,0,0,8,tone)


@lru_cache(maxsize=220)
def portrait_pixmap(data):
    image = QPixmap()
    if not image.loadFromData(data,"PNG") or image.width()!=64 or image.height()!=64:
        return None
    return image


@lru_cache(maxsize=220)
def layer_icon(kind,portrait=b""):
    avatar = portrait_pixmap(portrait) if portrait else None
    if avatar is not None:
        tile = QPixmap(72,72)
        tile.fill(Qt.transparent)
        p = QPainter(tile)
        p.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
        p.setBrush(QColor(ui_theme.TEXT))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(1,1,70,70),14,14)
        p.drawPixmap(4,4,avatar)
        p.end()
        return QIcon(tile)
    img=QPixmap(48,48)
    img.fill(Qt.transparent)
    painter=QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(24,24)
    painter.scale(2,2)
    layer_glyph(painter,kind,monochrome=True)
    painter.end()
    return QIcon(img)


def icon_egg(p, x, y, size=1., kind="normal", checked=False, emphasis=False, subdued=False, portrait=b""):
    p.save()
    p.translate(x,y)
    p.scale(size,size)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    if kind=="patrol":
        if emphasis:
            p.setBrush(QColor(210,160,255,65))
            p.setPen(line("#f6e3ff",1.5))
            p.drawEllipse(QPointF(0,0),16,16)
        p.setPen(line("#251739",4.2))
        p.setBrush(QColor("#713cc2"))
        p.drawEllipse(QPointF(0,0),11.6,11.6)
        p.setPen(line(LILAC,1.6))
        p.drawEllipse(QPointF(0,0),11.6,11.6)
        star(p,0,0,9.5,"#fff5ff")
        star(p,5.9,-5.3,2.2,"#fbd7ff")
        p.restore()
        return
    if emphasis:
        p.setBrush(QColor(255,227,133,45))
        p.setPen(line("#ffe6a5",1.25))
        p.drawEllipse(QPointF(0,0),16,16)
    if checked:
        if subdued:
            p.setOpacity(p.opacity()*.82)
        p.setPen(line("#0b2727",3.4))
        p.setBrush(QColor("#106652"))
        p.drawEllipse(QPointF(0,.2),9.4,9.4)
        p.setPen(line("#86f8cc",1.8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0,.2),9.2,9.2)
        p.setPen(line("#f0fff9",3.0))
        p.drawPath(path([(-4.8,.1),(-1.65,3.3),(5.0,-3.45)]))
        p.restore()
        return
    avatar=portrait_pixmap(portrait) if portrait else None
    if avatar is not None:
        p.setPen(line("#102626",4.))
        p.setBrush(QColor("#fffaed"))
        p.drawRoundedRect(QRectF(-10,-10,20,20),5,5)
        p.setPen(line(LAYER_TONES.get(kind,GOLD),1.6))
        p.drawRoundedRect(QRectF(-10,-10,20,20),5,5)
        p.setRenderHint(QPainter.SmoothPixmapTransform,True)
        p.drawPixmap(QRectF(-9.7,-9.7,19.4,19.4),avatar,QRectF(avatar.rect()))
        p.restore()
        return
    if kind in LAYER_TONES:
        layer_glyph(p,kind)
        p.restore()
        return
    pale, mid, warm, spot = COLORS.get(kind, COLORS["normal"])
    egg = egg_path()
    p.setPen(line("#112622",4.6))
    p.setBrush(QColor(warm))
    p.drawPath(egg)
    fill = QRadialGradient(-3.4,-5.3,18.)
    fill.setColorAt(0,QColor(pale))
    fill.setColorAt(.52,QColor(mid))
    fill.setColorAt(1,QColor(warm))
    p.setPen(line("#fff8d8",1.45))
    p.setBrush(fill)
    p.drawPath(egg)
    p.save()
    p.setClipPath(egg)
    p.setPen(Qt.NoPen)
    if kind in ("normal","gold"):
        p.setBrush(QColor(spot))
        p.setOpacity(p.opacity()*.73)
        p.drawEllipse(QPointF(-4.0,4.3),2.4,2.3)
        p.drawEllipse(QPointF(3.8,1.0),2.4,3.0)
        p.drawEllipse(QPointF(2.2,8.6),1.4,1.35)
    elif kind == "stripe":
        p.setBrush(Qt.NoBrush)
        p.setPen(line("#fffaeb",2.8))
        for dy in [0,6]:
            p.drawPath(path([(-10,3+dy),(-.3,-2+dy),(10,3+dy)]))
    elif kind == "custom":
        p.setPen(line("#104d51",2.4))
        p.drawPath(path([(-4,1.5),(4,1.5)]))
        p.drawPath(path([(0,-2.5),(0,5.5)]))
    else:
        star(p,.6,2.3,5.1,"#fff8e0")
    p.restore()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255,255,255,219))
    p.translate(-3.5,-5.2)
    p.rotate(28)
    p.drawEllipse(QPointF(0,0),1.2,2.3)
    p.restore()


def player_dot(p,x,y,r,scale=1.):
    p.save()
    p.setRenderHint(QPainter.Antialiasing,True)
    p.translate(x,y)
    if r is not None:
        p.setBrush(QColor(91,234,255,47))
        p.setPen(line("#87f3ff",1.25))
        p.drawEllipse(QPointF(0,0),max(10.,r),max(10.,r))
    p.scale(scale,scale)
    p.setBrush(QColor("#11d6ed"))
    p.setPen(line("#0e3851",4))
    p.drawEllipse(QPointF(0,0),6,6)
    p.setPen(line("#f7ffff",2.2))
    p.drawEllipse(QPointF(0,0),5.8,5.8)
    p.restore()


def draw_tool(p,name,color=TEXT):
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(line(color,1.85))
    p.setBrush(Qt.NoBrush)
    if name in ("plus","minus"):
        p.drawLine(QPointF(5,12),QPointF(19,12))
        if name=="plus":
            p.drawLine(QPointF(12,5),QPointF(12,19))
    if name=="fit":
        for _ in range(4):
            p.drawPath(path([(3.5,9),(3.5,3.5),(9,3.5)]))
            p.translate(12,12)
            p.rotate(90)
            p.translate(-12,-12)
    if name=="target":
        p.drawEllipse(QPointF(12,12),7.1,7.1)
        for _ in range(4):
            p.drawLine(QPointF(12,2),QPointF(12,6.5))
            p.translate(12,12)
            p.rotate(90)
            p.translate(-12,-12)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(12,12),1.4,1.4)
    if name=="undo":
        p.drawPath(path([(9,4.8),(3.4,10),(9,15.2)]))
        q=QPainterPath(QPointF(4.5,10))
        q.lineTo(14.5,10)
        q.cubicTo(22.1,10.,22.1,19.4,14.5,19.4)
        q.lineTo(10,19.4)
        p.drawPath(q)
    if name=="reset":
        p.drawArc(QRectF(3.6,3.6,16.8,16.8),46*16,287*16)
        p.drawPath(path([(19.5,2.9),(19.5,8.1),(14.5,8.1)]))
    if name=="swap":
        p.drawPath(path([(3,8),(20,8),(15.5,3.5)]))
        p.drawPath(path([(21,16),(4,16),(8.5,20.5)]))
    if name=="gear":
        for y,x in [(5.5,8),(12,16),(18.5,10)]:
            p.drawLine(QPointF(3,y),QPointF(x-3,y))
            p.drawLine(QPointF(x+3,y),QPointF(21,y))
            p.drawEllipse(QPointF(x,y),2.35,2.35)
    if name=="back":
        p.drawPath(path([(11,5),(4,12),(11,19)]))
        p.drawLine(QPointF(4,12),QPointF(21,12))
    if name=="tick":
        p.drawPath(path([(4.5,12.5),(10,17.5),(19.5,6.5)]))


@lru_cache(maxsize=80)
def tool_icon(name, color=TEXT):
    icon=QIcon()
    for width in (20,24,32,48,64):
        px=QPixmap(width,width)
        px.fill(Qt.transparent)
        p=QPainter(px)
        p.scale(width/24,width/24)
        draw_tool(p,name,color)
        p.end()
        icon.addPixmap(px)
    return icon


def app_mark(width=128):
    px=QPixmap(width,width)
    px.fill(Qt.transparent)
    p=QPainter(px)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(width/64,width/64)
    fill=QLinearGradient(0,0,56,65)
    fill.setColorAt(0,QColor("#22695d"))
    fill.setColorAt(1,QColor("#0b262c"))
    p.setPen(line("#549c8c",1.4))
    p.setBrush(fill)
    p.drawRoundedRect(QRectF(1.5,1.5,61,61),16,16)
    p.translate(30,33)
    p.rotate(14)
    icon_egg(p,0,0,1.72)
    p.resetTransform()
    p.scale(width/64,width/64)
    star(p,48,14,7,"#fff3b8")
    star(p,13.5,22,3.6,"#9dfadd")
    p.end()
    return px
