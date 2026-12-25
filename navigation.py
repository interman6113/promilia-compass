"""Perspective navigation drawn on the external transparent surface, in HUD units."""
from __future__ import annotations
from dataclasses import dataclass
import math

from PyQt5.QtCore import Qt, QPointF, QRectF
from PyQt5.QtGui import QColor, QFont, QLinearGradient, QRadialGradient

from atlas import Target
from heading import relative_angle
from ink import GOLD, TEXT, LILAC, LAYER_TONES, font, icon_egg, line, path


@dataclass(frozen=True)
class Front:
    destination: Target
    turn: float   # clockwise relative to the view fan
    x: float
    y: float
    on_axis: bool
    opacity: float


def project(destination,heading,w,h,hide_within=60):
    if heading is None or destination is None or destination.metres<4:
        return None
    if destination.metres<=hide_within:
        return None
    # Ease out before reaching the search area. There is no depth/altitude
    # information that could anchor the projected marker to the actual egg.
    u=min(1.,(destination.metres-hide_within)/20.) if hide_within else 1.
    opacity=u*u*(3.-2.*u)
    delta=relative_angle(destination.angle,heading)
    # A plausible horizontal perspective, not a readout of the game's camera.
    # Only use the middle of the frame, away from the party and quest panels.
    focal=1.02*h
    bound=min(w*.238,h*.44)
    limit=math.atan(bound/focal)
    visible=abs(delta)<=limit
    dx=focal*math.tan(delta) if visible else math.copysign(bound,delta)
    depth=destination.metres*math.cos(delta)
    y=h*(.337+.047/(1.+max(0.,depth)/55.)) if visible else h*.325
    return Front(destination,delta,w/2+dx,y,visible,opacity)


def _surface(p,rect,r=13):
    p.setBrush(QColor(8,29,30,216))
    p.setPen(line(QColor(255,225,147,227),1.2))
    p.drawRoundedRect(rect,r,r)


def _turn(p,f,legibility):
    # Keep the turn cue on the appropriate side, including targets behind us.
    deg=round(abs(math.degrees(f.turn)))
    side=1 if f.turn>0 else -1
    reverse=deg>=165
    text="向後轉" if reverse else ("右轉" if side>0 else "左轉")+f" {deg}°"
    p.save()
    p.translate(f.x,f.y)
    p.scale(legibility,legibility)
    _surface(p,QRectF(-78,-25,156,50),16)
    p.save()
    p.translate(51*side,0)
    p.scale(side,1)
    p.setPen(line("#443215",2.))
    p.setBrush(QColor("#fff0aa"))
    if reverse:
        p.setPen(line(GOLD,4.5))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path([(-9,11),(-9,-5),(-5,-10),(5,-10),(9,-5),(9,6)]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(GOLD))
        p.drawPath(path([(9,14),(1,3),(17,3)],True))
    else:
        p.drawPath(path([(16,0),(-9,-13),(-4,0),(-9,13)],True))
        p.setBrush(QColor("#ffb33e"))
        p.setPen(Qt.NoPen)
        p.drawPath(path([(14,0),(-3,0),(-7,11)],True))
    p.restore()
    p.translate(-18*side,0)
    p.setPen(QColor(GOLD))
    p.setFont(font(17,QFont.Bold))
    p.drawText(QRectF(-57,-24,114,26),Qt.AlignCenter,text)
    p.setPen(QColor(TEXT))
    p.setFont(font(12 if f.destination.title else 13,QFont.DemiBold,
                   not f.destination.title and f.destination.kind!="patrol"))
    distance=f"  ~{f.destination.metres} m"
    metrics=p.fontMetrics()
    label=metrics.elidedText(f.destination.label,Qt.ElideRight,113-metrics.horizontalAdvance(distance))
    p.drawText(QRectF(-58,0,116,21),Qt.AlignCenter,label+distance)
    p.restore()


def _chevrons(p,f,w,h):
    # Draw a short, receding line of raised chevrons. Near marks are wider
    # and more widely spaced. Stop above the avatar rather than covering it.
    dx,dy=f.x-w*.5,f.y-h*.438
    stretch=math.hypot(dx,dy*2.)
    if stretch<24:
        return
    count=3 if stretch<270 else 4
    for i in range(count):
        z=(i+.35)/count
        t=(1.9*z)/(1.+.9*z)
        s=1.13-.58*t
        p.save()
        p.translate(w*.5+t*dx,h*.438+t*dy)
        p.scale(s,s*.62)
        p.rotate(math.degrees(math.atan2(dy/.62,dx)))
        shape=path([(15,0),(-7,-18),(-14,-16),(-1,0),(-14,16),(-7,18)],True)
        p.setBrush(QColor(80,49,17,212))
        p.setPen(line(QColor(10,28,23,208),3.5))
        p.drawPath(shape)
        fill=QLinearGradient(-12,0,15,0)
        fill.setColorAt(0,QColor(255,173,52,218))
        fill.setColorAt(1,QColor(255,255,210))
        p.setBrush(fill)
        p.setPen(line("#fff3c2",1.35))
        p.drawPath(shape)
        p.restore()


def navigation(p,f,w,h,legibility=1.):
    p.save()
    p.setOpacity(p.opacity()*f.opacity)
    if not f.on_axis:
        _turn(p,f,legibility)
        p.restore()
        return
    _chevrons(p,f,w,h)
    p.translate(f.x,f.y)
    p.scale(legibility,legibility)
    p.setPen(Qt.NoPen)
    glow=QRadialGradient(QPointF(0,-23),39)
    glow.setColorAt(0,QColor(255,225,119,155))
    glow.setColorAt(1,QColor(255,208,76,0))
    p.setBrush(glow)
    p.drawEllipse(QPointF(0,-23),39,39)
    beam=QLinearGradient(0,-46,0,0)
    beam.setColorAt(0,QColor(255,230,146,0))
    beam.setColorAt(1,QColor(255,236,162,183))
    p.setBrush(beam)
    p.drawPath(path([(-13,-46),(13,-46),(5,0),(-5,0)],True))
    p.setBrush(QColor(31,36,22,126))
    p.setPen(line("#ffde8a",1.8))
    p.drawEllipse(QPointF(0,0),13,4.6)
    p.setBrush(QColor(16,46,42,244))
    p.setPen(line("#4d381c",4.6))
    diamond=path([(0,-52),(22,-30),(0,-6),(-22,-30)],True)
    p.drawPath(diamond)
    p.setPen(line("#ffe8aa",2.4))
    p.drawPath(diamond)
    icon_egg(p,0,-30,1.06,f.destination.kind,portrait=f.destination.portrait)
    extra=32 if f.destination.title else 0
    _surface(p,QRectF(-63-extra,-87,126+extra*2,29),13)
    patrol=f.destination.kind=="patrol"
    p.setFont(font(14,QFont.Bold,not patrol and not extra))
    p.setPen(QColor(LILAC if patrol else LAYER_TONES.get(f.destination.kind,GOLD)))
    label=p.fontMetrics().elidedText(f.destination.label,Qt.ElideRight,42+extra*2)
    p.drawText(QRectF(-59-extra,-87,45+extra*2,29),Qt.AlignCenter,label)
    p.setPen(line(QColor(221,237,217,137),1))
    p.drawLine(QPointF(-13+extra,-79),QPointF(-13+extra,-66))
    p.setPen(QColor(TEXT))
    p.setFont(font(14 if f.destination.metres>=1000 else 16,QFont.Bold,True))
    p.drawText(QRectF(-12+extra,-87,72,29),Qt.AlignCenter,f"~{f.destination.metres} m")
    p.restore()
