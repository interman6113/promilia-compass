"""Interactive reference map. Original baked-in icons are masked under live symbols."""
from __future__ import annotations

import math
from functools import lru_cache
import cv2 as cv
import numpy as np
from PyQt5.QtCore import Qt,QPointF,QRectF,pyqtSignal,QSize
from PyQt5.QtGui import QPainter,QPainterPath,QColor,QImage,QPixmap,QPen
from PyQt5.QtWidgets import QWidget,QToolTip,QMenu

from atlas import ASSETS,REGIONS
from ui_theme import BASE, CONTROL
from ink import icon_egg,player_dot,line,itinerary,patrol_lines,patrol_ring,PATROL_NEW
from patrol import TRACES, MAX_RADIUS
from layers import visible_markers


@lru_cache(maxsize=4)
def terrain(n, stars=False):
    # Decode safely for non-ASCII Windows installation paths.
    file=ASSETS/(n+("_patrol.png" if stars else ".png"))
    a=cv.imdecode(np.frombuffer(file.read_bytes(),np.uint8),cv.IMREAD_COLOR)
    mask=np.zeros(a.shape[:2],np.uint8)
    if stars:
        # Hide annotations baked into the reference beneath the dynamic trail.
        poly=np.array(TRACES[n]["nodes"],np.int32)
        cv.polylines(mask,[poly],False,255,7)
        pink=cv.inRange(a,(125,85,200),(242,191,255))
        _,_,stats,_=cv.connectedComponentsWithStats(pink)
        for x,y,w,h,area in stats:
            if 6<=w<=15 and 6<=h<=15 and area>=24:
                cv.rectangle(mask,(x-2,y-2),(x+w+1,y+h+1),255,-1)
        a[np.max(a,axis=2)<9]=(26,25,11)
    else:
        for p in REGIONS[n].base:
            x,y=REGIONS[n].to_ref(*p.xy)
            cv.ellipse(mask,(round(x),round(y)),(8,10),0,0,360,255,-1)
    ground=cv.inpaint(a,mask,4.,cv.INPAINT_NS)
    rgb=cv.cvtColor(ground,cv.COLOR_BGR2RGB)
    img=QImage(rgb.data,rgb.shape[1],rgb.shape[0],rgb.strides[0],QImage.Format_RGB888).copy()
    return QPixmap.fromImage(img)


class MapView(QWidget):
    picked=pyqtSignal(str)
    addPoint=pyqtSignal(object)
    removePoint=pyqtSignal(str)
    editPatrol=pyqtSignal(int,bool)
    zoomed=pyqtSignal(float)
    def __init__(self,book):
        super().__init__()
        self.book=book
        self.view=None
        self.zoom=1.
        self.centre=QPointF()
        self.down=None
        self.drag=False
        self.hover=""
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("導航圖層與星彩巡查地圖")
        self.setMinimumSize(270,165)
        self.set_zone(book.settings["zone"])

    def sizeHint(self):
        return QSize(520,490)

    def set_zone(self,n):
        self.zone=n
        self.reg=REGIONS[n]
        self.set_layers()

    def set_layers(self):
        n=self.zone
        extended=self.book.show_stars or self.book.uses_index
        self.pic=terrain(n,extended)
        l,t,r,b=self.reg.bounds
        if self.book.show_stars:
            # The patrol extends beyond the old egg screenshot on both maps.
            xy=self.book.patrol[n].nodes
            x0,y0=self.reg.to_ref(*xy.min(axis=0))
            x1,y1=self.reg.to_ref(*xy.max(axis=0))
            pad=MAX_RADIUS*self.reg.units*max(self.reg.ax,self.reg.ay)+3
            l,t,r,b=min(l,x0-pad),min(t,y0-pad),max(r,x1+pad),max(b,y1+pad)
        if extended:
            if self.book.uses_index:
                # The egg screenshot crops the edges. Use the wider reference and
                # keep markers outside the visible artwork reachable as well.
                pts=self.book.spots(n)
                if pts:
                    x0,y0=self.reg.to_ref(min(p.x for p in pts),min(p.y for p in pts))
                    x1,y1=self.reg.to_ref(max(p.x for p in pts),max(p.y for p in pts))
                    l,t,r,b=min(l,x0-14),min(t,y0-14),max(r,x1+14),max(b,y1+14)
            sx,sy,ox,oy=TRACES[n]["view"]
            x,y=self.reg.to_world(l,t)
            x2,y2=self.reg.to_world(r,b)
            self.src=QRectF(x*sx+ox,y*sy+oy,(x2-x)*sx,(y2-y)*sy)
        else:
            self.src=QRectF(l,t,r-l,b-t)
        self.bounds=l,t,r,b
        self.hover=""
        self.down=None
        self.fit()

    def fit(self):
        l,t,r,b=self.bounds
        self.centre=QPointF((l+r)/2,(b+t)/2)
        self.zoom=1.
        self.zoomed.emit(self.zoom)
        self.update()

    def accept(self,reading):
        if self.view is not None and self.view.mode==reading.mode and self.view.pose==reading.pose and self.view.player==reading.player:
            return
        self.view=reading
        self.update()

    def geo(self):
        l,t,r,b=self.bounds
        scale=min((self.width()-2)/(r-l),(self.height()-2)/(b-t))*self.zoom
        scale=max(.01,scale)
        xh,yh=self.width()/2/scale,self.height()/2/scale
        x=(l+r)/2 if r-l<2*xh else min(r-xh,max(l+xh,self.centre.x()))
        y=(b+t)/2 if b-t<2*yh else min(b-yh,max(t+yh,self.centre.y()))
        self.centre=QPointF(x,y)
        return scale,self.width()/2-x*scale,self.height()/2-y*scale

    def at(self,pos):
        z,dx,dy=self.geo()
        return self.reg.to_world((pos.x()-dx)/z,(pos.y()-dy)/z)

    def change_zoom(self,factor,pos=None):
        if pos is None:
            pos=QPointF(self.width()/2,self.height()/2)
        orig=self.reg.to_ref(*self.at(pos))
        before=self.zoom
        self.zoom=max(1.,min(16. if self.book.uses_index else 7.5,self.zoom*factor))
        if self.zoom==before:
            return
        z,_,_=self.geo()
        self.centre=QPointF(orig[0]-(pos.x()-self.width()/2)/z,
                            orig[1]-(pos.y()-self.height()/2)/z)
        self.zoomed.emit(self.zoom)
        self.update()

    def target(self):
        p=self.book.last_player.get(self.zone)
        if not p:
            return False
        self.centre=QPointF(*self.reg.to_ref(*p))
        self.zoom=max(2.4,self.zoom)
        self.zoomed.emit(self.zoom)
        self.update()
        return True

    def wheelEvent(self,e):
        steps=e.angleDelta().y()/120.
        if steps:
            self.change_zoom(math.pow(1.22,steps),e.position())
        e.accept()

    def markers(self):
        if not self.book.show_points:
            return []
        z,dx,dy=self.geo()
        checked=set(self.book.zones[self.zone]["checked"])
        route=self.book.route
        focus=route.target.key if route and route.zone==self.zone and route.target else ""
        visible=[]
        for p in self.book.spots(self.zone):
            seen=p.key in checked
            if self.book.settings["hide"] and seen:
                continue
            x,y=self.reg.to_ref(*p.xy)
            x,y=x*z+dx,y*z+dy
            if -20<x<self.width()+20 and -20<y<self.height()+20:
                visible.append((p,x,y,seen))
        if not self.book.uses_index:
            return visible
        return visible_markers(visible,focus,max(17,min(24,15*z)))

    def hits(self,pos):
        z,_,_=self.geo()
        radius=max(9,min(15,z*9))
        matches=[]
        for p,x,y,seen in self.markers():
            d=math.hypot(x-pos.x(),y-pos.y())
            if d<=radius:
                matches.append((d,p))
        return min(matches,key=lambda v:v[0])[1] if matches else None

    def trail_hit(self,pos):
        if self.book.show_stars:
            i,d=self.book.patrol[self.zone].nearest(self.at(pos))
            if d*self.reg.units*self.reg.ax*self.geo()[0] <= 9:
                return i
        return None

    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton:
            self.down=e.pos()
            self.drag=False
            self.anchor=QPointF(self.centre)
        elif e.button()==Qt.RightButton:
            zone=self.zone
            spot=self.hits(e.pos())
            pos=self.at(e.pos())
            idx=self.trail_hit(e.pos())
            menu=QMenu(self)
            toggle=remove=add=edit=None
            if spot:
                checked=spot.key in self.book.zones[self.zone]["checked"]
                if self.book.one_time(zone,spot.key):
                    toggle=menu.addAction("已鎖定，請在分類中重置" if checked else "確認完成並鎖定")
                    toggle.setEnabled(not checked)
                else:
                    toggle=menu.addAction("取消勾選" if checked else "標為已去過")
                remove=menu.addAction("移除自訂點") if spot.kind=="custom" else None
            elif self.book.show_eggs and self.reg.contains(pos):
                add=menu.addAction("在這裡新增蛋點")
            if idx is not None:
                mark=not self.book.patrol[zone].mask[idx]
                edit=menu.addAction("星彩 · 標記這段已巡" if mark else "星彩 · 恢復這段未巡")
            selected=menu.exec_(e.globalPos()) if menu.actions() else None
            if selected is not None and self.zone==zone:
                if selected==edit:
                    self.editPatrol.emit(idx,mark)
                elif selected==toggle:
                    self.picked.emit(spot.key)
                elif selected==remove:
                    self.removePoint.emit(spot.key)
                elif selected==add:
                    self.addPoint.emit(pos)
            menu.deleteLater()

    def mouseMoveEvent(self,e):
        if self.down is not None:
            delta=e.pos()-self.down
            if self.drag or delta.manhattanLength()>4:
                self.drag=True
                self.setCursor(Qt.ClosedHandCursor)
                self.centre=self.anchor-QPointF(delta)/self.geo()[0]
                self.update()
            return
        p=self.hits(e.pos())
        i=None if p else self.trail_hit(e.pos())
        k=p.key if p else ("trail"+str(bool(self.book.patrol[self.zone].mask[i])) if i is not None else "")
        if self.hover!=k:
            self.hover=k
            if p:
                done=k in self.book.zones[self.zone]["checked"]
                if self.book.one_time(self.zone,k):
                    state="已鎖定　·　請在分類中重置" if done else "點一下確認完成並鎖定"
                else:
                    state=("已去過" if done else "未去過")+"　·　點一下切換"
                QToolTip.showText(e.globalPos(),f"{p.label}　{state}",self)
                self.setCursor(Qt.PointingHandCursor)
            elif i is not None:
                state="已巡過" if self.book.patrol[self.zone].mask[i] else "未巡過"
                QToolTip.showText(e.globalPos(),f"星彩　{state}　·　右鍵修正這一段",self)
                self.setCursor(Qt.PointingHandCursor)
            else:
                QToolTip.hideText()
                self.setCursor(Qt.OpenHandCursor if self.zoom>1 else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self,e):
        if e.button()==Qt.LeftButton and self.down is not None:
            if not self.drag:
                hit=self.hits(e.pos())
                if hit:
                    self.picked.emit(hit.key)
                elif self.book.show_eggs and e.modifiers() & Qt.ShiftModifier:
                    self.addPoint.emit(self.at(e.pos()))
            self.down=None
            self.drag=False
            self.unsetCursor()

    def leaveEvent(self,e):
        self.hover=""
        self.update()

    def keyPressEvent(self,e):
        if e.key() in (Qt.Key_Plus,Qt.Key_Equal,Qt.Key_Minus):
            self.change_zoom(1.25 if e.key()!=Qt.Key_Minus else .8)
        elif e.key()==Qt.Key_Home:
            self.fit()
        else:
            super().keyPressEvent(e)

    def paintEvent(self,ev):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        area=QRectF(self.rect()).adjusted(.7,.7,-.7,-.7)
        border=QPainterPath()
        border.addRoundedRect(area,7,7)
        p.setClipPath(border)
        p.fillRect(self.rect(),QColor(BASE))
        z,dx,dy=self.geo()
        l,t,r,b=self.bounds
        full=QRectF(l*z+dx,t*z+dy,(r-l)*z,(b-t)*z)
        p.drawPixmap(full,self.pic,self.src)
        p.fillRect(full,QColor(1,19,21,38))
        v=self.view
        if v and v.zone==self.zone and v.mode=="map":
            q=v.pose
            a,b0=self.reg.to_ref(*q.world(0,0))
            c,d=self.reg.to_ref(*q.world(v.size[0]-(990*v.hud if v.side else 0),v.size[1]))
            rect=QRectF(a*z+dx,b0*z+dy,(c-a)*z,(d-b0)*z)
            shade=QPainterPath()
            shade.addRect(full)
            hole=QPainterPath()
            hole.addRect(rect)
            p.fillPath(shade.subtracted(hole),QColor(0,18,20,48))
            p.setPen(line(QColor(220,255,246,182),1.2))
            p.drawRect(rect)
        pts=self.markers()
        route=self.book.route
        guide=None
        if self.book.show_stars:
            def project(xy):
                a,b=self.reg.to_ref(*xy)
                return a*z+dx,b*z+dy
            trail=self.book.patrol[self.zone]
            if (v and v.zone==self.zone and v.player and v.mode in ("mini","map")
                    and self.book.running and not trail.done):
                radius=self.book.settings["patrol_radius"]*self.reg.units*z
                patrol_ring(p,*project(v.player),radius*self.reg.ax,radius*self.reg.ay)
            parts=[(state,[project(xy) for xy in coords]) for state,coords in trail.parts]
            player=self.book.last_player.get(self.zone)
            guide=self.book.star_aim(self.zone,player)
            join=()
            if guide:
                pts.append((guide,*project(guide.xy),False))
                if self.book.settings["route_lines"]:
                    join=(project(player),project(guide.xy))
            patrol_lines(p,parts,PATROL_NEW[self.zone],max(.68,min(1.25,.55*z+.34)),join)
        if (self.book.show_points and not self.book.guiding_stars(self.zone) and
                route and route.zone==self.zone and route.target):
            guide=route.target
            if self.book.settings["route_lines"]:
                start=self.book.last_player.get(self.zone,route.origin)
                points=[self.reg.to_ref(*xy) for xy in [start]+[s.xy for s in route.preview]]
                itinerary(p,[(x*z+dx,y*z+dy) for x,y in points],max(.61,min(1.,.52*z+.16)))
        size=max(.56,min(1.05,.5*z+.204))
        for pt,x,y,visited in sorted(pts,key=lambda a:(a[0].key==self.hover,
                                     bool(guide and a[0].key==guide.key),not a[3])):
            if not (-24<x<self.width()+24 and -24<y<self.height()+24):
                continue
            icon_egg(p,x,y,size*(1.19 if pt.key==self.hover else 1.0),
                     pt.icon_kind,visited,emphasis=pt.key==self.hover or (guide and guide.key==pt.key),
                     subdued=visited,portrait=pt.portrait)
        if v and v.zone==self.zone and v.player:
            x,y=self.reg.to_ref(*v.player)
            x,y=x*z+dx,y*z+dy
            rad=None if self.book.guiding_stars(self.zone) else self.book.settings["radius"]*self.reg.units*self.reg.ax*z
            player_dot(p,x,y,rad,.81)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(line(CONTROL,1.2))
        p.drawPath(border)
        p.end()
