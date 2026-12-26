"""Read-only hints for 奇波好夥伴. No templates or saved frames."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
import time
from typing import NamedTuple

import cv2 as cv
import numpy as np

ROWS, COLS = 8, 11  # Maximum grid inside the wooden frame
Cell = tuple[int, int]  # row, column
Groups = tuple[tuple[int, ...], ...]


class Grid(NamedTuple):
    left: float
    top: float
    pitch: float
    cols: int
    rows: int


@dataclass(frozen=True)
class Move:
    pair: tuple[int, int]
    points: tuple[Cell, ...]
    clearance: int
    lanes: int
    length: int

    @property
    def turns(self):
        return len(self.points)-2


@dataclass(frozen=True)
class Board:
    left: float    # centre of the top left tile, in game client pixels
    top: float
    pitch: float
    count: int
    moves: tuple[Move, ...]
    complete: bool  # a full continuation was found, not a claim about game progress
    certain: bool
    cols: int = COLS
    rows: int = ROWS

    @property
    def status(self):
        if self.moves:
            return f"剩 {self.count} 張　·　點選相同編號的兩張牌"
        if not self.certain or not self.count:
            return "正在辨識棋盤"
        return "目前找不到可連的組合，請確認棋盤或使用遊戲的重置"


@lru_cache(maxsize=1200)
def paths(a: int, b: int, cols=COLS, rows=ROWS) -> tuple[Move, ...]:
    """Precompute the straight, L, Z and U paths. Only occupancy changes on a click."""
    y, x = start = divmod(a, cols)
    v, u = end = divmod(b, cols)
    options = []

    def add(*points):
        mask = lanes = length = 0
        for (r,c),(rr,cc) in zip(points,points[1:]):
            dr, dc = (rr>r)-(rr<r), (cc>c)-(cc<c)
            while (r,c)!=(rr,cc):
                r,c = r+dr,c+dc
                length += 1
                if (r,c)==end:
                    continue
                lanes |= 1 << ((r+1)*(cols+2)+c+1)
                if 0<=r<rows and 0<=c<cols:
                    mask |= 1 << (r*cols+c)
        options.append(Move((a,b),points,mask,lanes,length))

    if x==u or y==v:
        add(start,end)
    else:
        add(start,(y,u),end)
        add(start,(v,x),end)
    if x!=u:
        for row in range(-1,rows+1):
            if row not in (y,v):
                add(start,(row,x),(row,u),end)
    if y!=v:
        for col in range(-1,cols+1):
            if col not in (x,u):
                add(start,(y,col),(v,col),end)
    return tuple(sorted(options,key=lambda m:(m.length + m.turns*2, m.turns)))


def _open(choices, mask):
    return next((m for m in choices if not m.clearance & mask),None)


@lru_cache(maxsize=96)
def solve(groups: Groups, cols=COLS, rows=ROWS) -> tuple[Move, ...]:
    """Seek a clearing order. Bound search on hard shuffles to keep capture responsive."""
    mask = sum(1<<i for group in groups for i in group)
    pairs = []
    for group in groups:
        family = sum(1<<i for i in group)
        for a,b in combinations(group,2):
            pair = (1<<a)|(1<<b)
            pairs.append((pair,family^pair,paths(a,b,cols,rows)))
    seen = set()
    best = ()
    deadline = time.perf_counter()+.045

    def search(left, order):
        nonlocal best
        if len(order)>len(best):
            best = order
        if not left:
            return True
        if left in seen or len(seen)>1600 or time.perf_counter()>=deadline:
            return False
        seen.add(left)
        candidates = []
        for pair,others,options in pairs:
            if left & pair != pair:
                continue
            move = _open(options,left)
            if move:
                # Removing the last two of one kind can never block another match.
                candidates.append((bool(others & left),move.length+2*move.turns,pair,move))
        for optional,_,pair,move in sorted(candidates):
            if search(left^pair,order+(move,)):
                return True
            if not optional or time.perf_counter()>=deadline:
                break
        return False

    search(mask,())
    return best


def recommend(groups: Groups, previous=(), selected=None, *, cols=COLS, rows=ROWS):
    """All displayed matches must already work on the *unchanged* board."""
    mask = sum(1<<i for group in groups for i in group)
    order = solve(groups,cols,rows)
    complete = 2*len(order)==mask.bit_count()
    # A subset of a clearing order can be taken early if its routes are clear.
    # Prefer the existing labels so a mouse-over won't shuffle the suggestions.
    pairs = [m.pair for m in order]
    if not complete:
        pairs.extend(pair for group in groups for pair in combinations(group,2) if pair not in pairs)
    choices = {}
    for pair in pairs:
        options = [m for m in paths(*pair,cols,rows) if not m.clearance & mask]
        if options:
            choices[pair] = options
    keep = [p for p in previous if p in choices]
    chosen = []
    lanes = used = 0
    while choices and len(chosen)<3:
        best = None
        for pair,options in choices.items():
            endpoints = (1<<pair[0]) | (1<<pair[1])
            if endpoints & used:
                continue
            # Prefer a slightly longer route over a confusing overlap.
            m = next((m for m in options if not m.lanes & lanes),options[0])
            priority = (pair not in keep and selected not in pair,
                        keep.index(pair) if pair in keep else len(keep),
                        (lanes & m.lanes).bit_count(),m.length+2*m.turns,pair)
            if best is None or priority<best[0]:
                best = (priority,m,endpoints)
        if not best:
            break
        _,m,endpoints = best
        chosen.append(m)
        used |= endpoints
        lanes |= m.lanes
        del choices[m.pair]
    return tuple(chosen),complete


def _clock(frame):
    """Cheap rejection outside the puzzle. Locate the orange clock at native precision."""
    h,w = frame.shape[:2]
    if min(h,w)<320:
        return None
    stride = max(1,min(h,w)//300)
    x0,x1 = w//4,3*w//4
    tiny = frame[:h//3:stride,x0:x1:stride,:3]
    low,high = (36,123,219),(149,207,255)
    colour = cv.inRange(tiny,low,high)
    if cv.countNonZero(colour)<.0015*(min(h,w)/stride)**2:
        return None
    contours = cv.findContours(colour,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0]
    for contour in contours:
        x,y,bw,bh = cv.boundingRect(contour)
        if not (bw*stride>.17*min(h,w) and 5.5< bw/bh <12
                and abs(x+.5*bw-.5*tiny.shape[1])<.12*bw):
            continue
        left,top = x0+(x-2)*stride,max(0,(y-2)*stride)
        crop = frame[top:(y+bh+2)*stride,left:x0+(x+bw+2)*stride,:3]
        orange = cv.inRange(crop,low,high)
        pieces = cv.findContours(orange,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0]
        if not pieces:
            continue
        x,y,bw,bh = cv.boundingRect(max(pieces,key=cv.contourArea))
        fill = cv.countNonZero(orange[y:y+bh,x:x+bw]) / (bw*bh)
        if 7.6<bw/bh<9.4 and .46<fill<.94:
            return left+x+.5*bw,top+y,bw
    return None


def _grid(frame, left, top, pitch):
    # The timer and frame are identical across levels, but a centred board
    # with an even number of columns shifts every tile by half a pitch.
    # Pool the narrow wooden seams across the board, including sparse endgames.
    scale = pitch/32
    matrix = np.array([[scale,0,left-15.5*scale],[0,scale,top-15.5*scale]])
    crop = cv.warpAffine(frame,matrix,(COLS*32,ROWS*32),
                         flags=cv.INTER_LINEAR|cv.WARP_INVERSE_MAP)
    foreground = cv.inRange(crop[:,:,:3],(80,108,151),(191,215,234))==0

    def shifted(axis):
        profile = foreground.sum(axis=axis).reshape(-1,32).sum(axis=0)
        outer = min(profile[[0,1,-2,-1]])
        middle = min(profile[14:18])
        return int(middle < .55*outer)

    dx,dy = shifted(0),shifted(1)
    return Grid(left+dx*pitch*.5,top+dy*pitch*.5,pitch,COLS-dx,ROWS-dy)


def geometry(frame):
    clock = _clock(frame)
    if not clock:
        return None
    cx,y,width = clock
    h,w = frame.shape[:2]
    pitch = width/4.705
    left,top = cx-5.015*pitch, y+1.70*pitch
    if not (left>.52*pitch and left+10.52*pitch<w and top+7.68*pitch<h):
        return None
    # The wooden rails above and below the grid distinguish an actual board
    # from orange banners in menus. Sample just two rows, not the desktop.
    widths = []
    for row in (-.61,7.68):
        yy = round(top+row*pitch)
        band = frame[yy:yy+1,:,:3]
        wood = cv.inRange(band,(97,141,171),(153,193,223))[0]
        # The game's own elimination line can cross an entire rail. Measure
        # the transitions at its ends, ignoring short gaps in the middle.
        edges = np.diff((wood>0).astype(np.int8))
        start,end = np.flatnonzero(edges==1)+1,np.flatnonzero(edges==-1)+1
        if not len(start) or not len(end):
            return None
        a = int(start[np.argmin(abs(start-(cx-5.68*pitch)))])
        b = int(end[np.argmin(abs(end-(cx+5.68*pitch)))])
        if (abs((b-a)/pitch-11.36)<.13 and abs((a+b)*.5-cx)<.07*pitch
                and np.count_nonzero(wood[a:b])>.72*(b-a)):
            widths.append(b-a)
    if not widths:
        return None
    # The rail is over twice as wide as the clock, reducing DPI rounding error.
    pitch = sum(widths)/(len(widths)*11.36)
    left,top = cx-5.015*pitch, y+1.70*pitch-.5
    return _grid(frame,left,top,pitch)


def _line_mask(faces):
    """Mask long hint strokes when a screenshot also contains an older overlay."""
    pixels = faces.reshape(-1,40,3)
    strokes = cv.inRange(pixels,(30,31,10),(45,46,24))
    for color in ((210,255,97),(99,218,255),(255,202,157)):
        strokes |= cv.inRange(pixels,tuple(v-42 for v in color),tuple(v+28 for v in color))
    strokes = strokes.reshape(-1,40,40)
    stripe = (strokes>0).sum(axis=1)>=22
    if not stripe.any():
        return None
    # A similarly coloured sprite alone isn't an overlay. Require a continuous
    # vertical stripe and retain the usable portions on either side of it.
    strokes[~stripe.any(axis=1)] = 0
    band = cv.dilate(stripe.astype(np.uint8),np.ones((1,11),np.uint8))
    strokes[:,9:31,:] *= band[:,None,:]
    mask = cv.resize(strokes.reshape(-1,40),(10,len(faces)*10),interpolation=cv.INTER_AREA)
    return mask.reshape(-1,100)>23


def _tiles(frame, geo):
    """Compare sprites within this frame, whitening hover and selection backgrounds."""
    left,top,pitch,cols,rows = geo
    scale = pitch/48
    transform = np.array([[scale,0,left-23.5*scale],[0,scale,top-23.5*scale]])
    crop = cv.warpAffine(frame,transform,(cols*48,rows*48),
                         flags=cv.INTER_LINEAR|cv.WARP_INVERSE_MAP)
    tiles = crop.reshape(rows,48,cols,48,-1).transpose(0,2,1,3,4)
    inner = tiles[:,:,4:44,4:44,:3].reshape(rows*cols,40,40,3)
    b,g,r = cv.split(inner.reshape(-1,40,3))
    green = (g>168)&(g.astype(np.int16)-r>32)&(b>119)&(g>b)&(b<=215)
    pale = (b>157)&(g>208)&(r>160)
    paper = green|pale
    coverage = paper.reshape(rows*cols,-1).mean(axis=1)
    selected = np.flatnonzero(green.reshape(rows*cols,-1).mean(axis=1)>.32)
    # All real sprites have a dark outline. Two identical golden click flares
    # on newly removed tiles must never be suggested as a matching pair.
    ink = ((b<154)&(g<154)&(r<154)).reshape(rows*cols,-1).mean(axis=1)
    cells = np.flatnonzero((coverage>.32)&(ink>.014))
    if not len(cells):
        return (),None,None
    faces = inner[cells].copy()
    covered = _line_mask(faces)
    faces[paper.reshape(-1,40,40)[cells]] = 255
    # Low-resolution colour and silhouette tolerate animation and DPI rounding.
    small = cv.resize(faces.reshape(-1,40,3),(10,len(cells)*10),interpolation=cv.INTER_AREA)
    features = small.reshape(len(cells),-1).astype(np.float32)/255
    if covered is not None:
        features.reshape(-1,100,3)[covered] = -1
    return tuple(cells.tolist()),features,int(selected[0]) if len(selected)==1 else None


def _groups(cells, features):
    if not cells:
        return ()
    # A single uncertain face remains a blocker. Never treat it as a free cell.
    scores,neighbors = cv.batchDistance(features,features,cv.CV_32F,
                                       normType=cv.NORM_L2,K=min(len(cells),6))
    # Compare only the pixels visible on both cards. Missing evidence must
    # not make two different sprites look identical.
    visible = features.reshape(-1,100,3)[:,:,0]>=0
    for i in np.flatnonzero(~visible.all(axis=1)):
        common = visible & visible[i]
        count = common.sum(axis=1)
        delta = ((features-features[i])**2).reshape(-1,100,3).sum(axis=2)
        dist = np.sqrt((delta*common).sum(axis=1)*100/np.maximum(count,1))
        dist[count<42] = np.inf
        neighbors[i] = np.argsort(dist)[:neighbors.shape[1]]
        scores[i] = dist[neighbors[i]]
    labels = list(range(len(cells)))
    for i,row in enumerate(neighbors):
        for distance,j in zip(scores[i],row):
            if distance>1.60:
                break
            if labels[i]!=labels[j]:
                a,b = labels[i],labels[j]
                labels = [a if k==b else k for k in labels]
    groups = {}
    for label,cell in zip(labels,cells):
        groups.setdefault(label,[]).append(cell)
    return tuple(tuple(family) for family in groups.values())


def _recover(groups, known):
    """A click flare may split one family. Never join two known different pictures."""
    if not known or all(len(g)%2==0 for g in groups):
        return groups
    family = {i:k for k,g in enumerate(known) for i in g}
    present = {i for g in groups for i in g}
    if not present.issubset(family) or any(len({family[i] for i in g})>1 for g in groups):
        return groups
    kept = [tuple(i for i in g if i in present) for g in known]
    if any(len(g)%2 for g in kept):
        return groups
    return tuple(sorted(g for g in kept if g))


class PairReader:
    """Remember a stable board only while its clock and wooden frame stay visible."""
    def __init__(self):
        self.clear()

    def clear(self):
        self._shape = None
        self._groups = ()
        self._moves = ()
        self._known = ()
        self._sample = None
        self._stamp = 0.

    def read(self, frame, stamp):
        geo = geometry(frame)
        if not geo:
            if self._groups or self._sample:
                self.clear()
            return None
        if stamp-self._stamp>.8 or stamp<self._stamp or self._shape!=geo[3:]:
            self.clear()
        self._shape = geo[3:]
        self._stamp = stamp
        cells,features,selected = _tiles(frame,geo)
        groups = _recover(_groups(cells,features),self._known)
        certain = bool(groups) and all(len(g)%2==0 for g in groups)
        # Let sparks and fading faces settle before accepting changed occupancy.
        # A stable partial read can still identify good pairs; keep unknowns blocked.
        if groups!=self._groups and groups!=self._sample:
            self._sample = groups
            mask = sum(1<<i for i in cells)
            still_open = tuple(m for m in self._moves if not m.clearance & mask
                               and any(m.pair[0] in g and m.pair[1] in g for g in groups))
            return Board(*geo[:3],len(cells),still_open,False,False,geo.cols,geo.rows)
        self._sample = groups
        if certain:
            self._known = groups
        previous = tuple(m.pair for m in self._moves)
        moves,complete = recommend(groups,previous,selected,cols=geo.cols,rows=geo.rows) if cells else ((),False)
        self._groups,self._moves = groups,moves
        return Board(*geo[:3],len(cells),moves,complete,certain,geo.cols,geo.rows)
