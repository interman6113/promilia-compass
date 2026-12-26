"""Recognize a completed game tent at a projected minimap position."""
from __future__ import annotations

import math

import cv2 as cv
import numpy as np

from atlas import IconObservation

# Coarse flag, canopy and left curtain. The lower right is reserved for the
# game's completion badge. Both masks are in normalized 2160p HUD pixels.
_SHAPE = """
........#.......
........###.....
........###.....
........#.......
.......###......
......#.#.#.....
.....#..#..#....
...##..##..##...
..###..##...##..
....#########...
.......##.......
....###.........
....###.........
..#..#..........
...######.......
.....####.......
"""
_TENT = np.array([[v == "#" for v in row] for row in _SHAPE.split()], np.float32)
_TENT = cv.GaussianBlur(cv.resize(_TENT, (48,48)), (5,5), .9)
_TICK = np.zeros((19,19),np.float32)
cv.circle(_TICK,(9,9),8,.55,1)
cv.polylines(_TICK,[np.int32([[5,9],[8,12],[14,6]])],False,1.,2)
_TICK = cv.GaussianBlur(_TICK,(5,5),.85)
_DISK = np.add.outer(np.arange(-9,10)**2,np.arange(-9,10)**2) < 49


def _match(plane, shape):
    _,score,_,(x,y) = cv.minMaxLoc(cv.matchTemplate(plane,shape,cv.TM_CCOEFF_NORMED))
    return score,x,y


def checked_offset(tile):
    """An 84×84 BGR crop must contain both the tent and its own checked disk."""
    tile = tile.astype(np.float32)
    lo,hi = tile.min(axis=2),tile.max(axis=2)
    white = np.clip((lo-.6*(hi-lo)-125)/96,0.,1.)
    score,x,y = _match(white,_TENT)
    if score < .61 or math.hypot(x-18,y-18) > 16 or white[y:y+48,x:x+48].sum() < 200:
        return None
    # Match the green V relative to the *observed* canopy. A green tree,
    # unchecked tent, adjacent badge or our overlay's check alone cannot count.
    patch = tile[y+26:y+54,x+23:x+51]
    b,g,r = cv.split(patch)
    green = np.clip(np.minimum(np.minimum((g-r-16)/72,(g-b-9)/50),(g-70)/112),0.,1.)
    score,u,v = _match(green,_TICK)
    if score < .59 or math.hypot(u-5,v-5) > 3:
        return None
    if np.count_nonzero(green[v+5:v+14,u+4:u+15] > .34) < 21:
        return None
    badge = patch[v:v+19,u:u+19]
    if np.count_nonzero(badge.max(axis=2)[_DISK] < 132) < 52:
        return None
    return x-18,y-18


def find_checked_tent(frame, pose, hud, player, request):
    """Compare one known location with game pixels before overlay drawing."""
    if not request or not .28 <= hud <= 3 or not pose.quality >= .45:
        return None
    zone,spot = request
    if zone != pose.zone or spot.icon_kind != "tent":
        return None
    if math.dist(spot.xy,player)*pose.scale > 146*hud:
        return None
    x,y = pose.screen(*spot.xy)
    side = round(84*hud)
    left,top = round(x-side/2+.5),round(y-side/2+.5)
    height,width = frame.shape[:2]
    if left<0 or top<0 or left+side>width or top+side>height:
        return None
    tile = cv.resize(frame[top:top+side,left:left+side,:3],(84,84))
    offset = checked_offset(tile)
    if offset is None:
        return None
    dx,dy = offset
    centre = pose.world(left+(42+dx)*side/84-.5,top+(42+dy)*side/84-.5)
    return IconObservation(spot.key,"checked",centre)
