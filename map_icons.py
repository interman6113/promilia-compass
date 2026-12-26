"""Local minimap observations, independent of the route and visible layers."""
from __future__ import annotations

import math

import cv2 as cv
import numpy as np

from atlas import FACE_LAYERS, ICON_LAYERS, REGIONS, IconObservation
from tent import find_checked_tent


def _mask(rows):
    plane = np.array([[v == "#" for v in row] for row in rows.split()],np.float32)
    return cv.GaussianBlur(cv.resize(plane,(48,48)),(5,5),.9)


# Coarse silhouettes, both normalized to the same HUD scale.
_ROUND = _mask("""
................
....###...##....
...#####.####...
...##########...
...#########....
....#######.....
.....######.....
....########....
...##########...
...##..###.##...
...##..##..##...
...##########...
...##########...
....########....
.....#####......
................
""")
_LONG = _mask("""
................
................
....##....##....
....###..###....
....###..###....
....########....
....########....
....########....
....##.##.##....
....##.##.##....
....########....
....########....
....########....
....########....
....#......#....
................
""")


# Normalised 72 px crop. Both white faces are about 36–40 px tall. Use the
# whole crop to find a shifted face but only its footprint to prove absence.
_DISTANCE = np.hypot(*np.ogrid[-35.5:36,-35.5:36])
_FOOTPRINT = _DISTANCE<=18
_CENTRE = _DISTANCE<=14


def face_state(tile,layer):
    """Return 'clear' only if the expected face location is unobstructed."""
    low = tile.min(axis=2).astype(np.float32)
    high = tile.max(axis=2).astype(np.float32)
    white = np.clip((low-.6*(high-low)-125)/96,0.,1.)
    scores = cv.matchTemplate(white,_LONG if layer=="wu" else _ROUND,cv.TM_CCOEFF_NORMED)
    _,score,_,(x,y) = cv.minMaxLoc(scores)
    bright = white[7:65,7:65].sum()
    if score >= .64 and math.hypot(x-12,y-12)<=10 and bright>270:
        return "visible"
    # Keep a possible silhouette, a broad obstruction, a white fragment
    # over the eyes or mouth, and bright foreground symbols inconclusive.
    if score>=.42 or bright>=270 or white[_CENTRE].sum()>=3 or white[_FOOTPRINT].sum()>=38:
        return None
    gray = cv.cvtColor(tile,cv.COLOR_BGR2GRAY)
    if np.count_nonzero(gray[_FOOTPRINT]>=210)>24 or np.count_nonzero(gray[_CENTRE]>=210)>5:
        return None
    # A neighbour's white outline can make an otherwise blank loading tile
    # look textured. Check the actual centre as well as the wider area.
    core = gray[_CENTRE]
    field = gray[7:65,7:65]
    if (core.mean()<36 or low[_CENTRE].mean()>145 or core.std()<1.5 or
            field.mean()<36 or low[7:65,7:65].mean()>145 or field.std()<3.0):
        return None
    return "clear"


def observe_face(frame,pose,hud,player,spot):
    if not pose.readable_face(hud,player,spot):
        return None
    x,y = pose.screen(*spot.xy)
    side = round(72*hud)
    left,top = round(x-side/2+.5),round(y-side/2+.5)
    h,w = frame.shape[:2]
    if left<0 or top<0 or left+side>w or top+side>h:
        return None
    tile = cv.resize(frame[top:top+side,left:left+side,:3],(72,72))
    state = face_state(tile,spot.layer)
    return IconObservation(spot.key,state or "uncertain")


class MiniIcons:
    """Precompute only the supported locations. Never use the user's selection."""
    def __init__(self,index):
        self.tables = {}
        for n in REGIONS:
            spots = tuple(s for s in index.by_key[n].values() if s.layer in ICON_LAYERS)
            xy = np.asarray([s.xy for s in spots],dtype=float).reshape(-1,2)
            self.tables[n] = spots,xy

    def read(self,frame,pose,hud,player):
        if (not pose or pose.zone not in self.tables or not player or not .28<=hud<=3
                or pose.quality<.45 or not 0<pose.scale<math.inf or frame.ndim!=3
                or frame.shape[2]<3 or not all(map(math.isfinite,player))):
            return ()
        spots,xy = self.tables[pose.zone]
        offsets = (xy-player)*(pose.scale/hud)
        visible = np.flatnonzero(np.hypot(offsets[:,0],offsets[:,1])<=146)
        seen = []
        for i in visible:
            spot = spots[i]
            if spot.layer in FACE_LAYERS:
                observation = observe_face(frame,pose,hud,player,spot)
            else:
                # A challenge and a reward can project onto the same badge.
                # Check each of those coordinates independently.
                observation = find_checked_tent(frame,pose,hud,player,(pose.zone,spot))
            if observation:
                seen.append(observation)
        return tuple(seen)
