"""Live itinerary over the entire active region. The game is never controlled."""
from __future__ import annotations
from dataclasses import dataclass
from heapq import nsmallest
import logging
import math
import threading
import time
import numpy as np

from atlas import REGIONS, Spot
from pathsolve import distances, quick_path, exact_path, length

LOG=logging.getLogger("eggmap")
FULL_ROUTE_LIMIT=80
ESTIMATE_LIMIT=400
LOCAL_STOPS=40


def exposed(costs, xy):
    """Candidate side branches, based on ground neighbours, never viewport edges."""
    n=len(xy)
    if n<4:
        return []
    pair=costs[1:-1,1:-1]
    gaps=np.sort(pair,axis=1)[:,1:4]
    spacing=float(np.clip(np.median(gaps[:,0]),90.,150.))
    side=np.argsort(pair,axis=1)[:,1:min(7,n)]
    vectors=xy[side]-xy[:,None,:]
    angles=np.sort(np.arctan2(vectors[:,:,1],vectors[:,:,0]),axis=1)
    arcs=np.diff(np.hstack((angles,angles[:,:1]+2*np.pi)),axis=1)
    opening=np.clip((arcs.max(axis=1)-2.45)/1.65,0.,1.)
    sparse=np.clip((gaps.mean(axis=1)/spacing-.95)/.82,0.,1.)
    border=.65*opening+.35*sparse
    head=costs[0,1:-1]
    near=float(np.min(head))
    if near<32:
        return []
    # A likely one-way branch within reach is worth checking before leaving.
    limit=min(near*2.8,near+min(225.,max(135.,1.72*spacing)))
    mask=(border>=.73)&(head<=limit)&(head-border*np.minimum(245.,gaps[:,1])<near*.86)
    return [(int(i),float(border[i])) for i in np.flatnonzero(mask)]


@dataclass(frozen=True)
class Route:
    zone: str
    origin: tuple
    stops: tuple[Spot,...]
    status: str
    extra: float=0.

    def metres(self, player=None):
        if not self.stops:
            return 0.
        seq=[player if player is not None else self.origin]+[s.xy for s in self.stops]
        return sum(map(math.dist,seq,seq[1:]))/REGIONS[self.zone].units

    @property
    def target(self):
        return self.stops[0] if self.stops else None

    @property
    def preview(self):
        """Avoid filling a zoomed-out map with hundreds of segments."""
        return self.stops[:LOCAL_STOPS] if len(self.stops)>FULL_ROUTE_LIMIT else self.stops


def problem(zone,origin,options,previous=(),cancel=lambda:False):
    unit=REGIONS[zone].units
    xy=np.array([p.xy for p in options],float).reshape((-1,2))/unit
    matrix=distances(xy,np.array(origin)/unit)
    index={p.key:i for i,p in enumerate(options)}
    retained=[index[p.key] for p in previous if p.key in index]
    initial=quick_path(matrix,retained,cancel)
    return matrix,xy,initial


def optimize(zone,origin,options,base,xy,seed,edge=True,cancel=lambda:False,seconds=5.):
    order,ok=exact_path(base,seed,seconds=seconds,cancel=cancel)
    best=length(base,order)
    status="shortest" if ok else "estimate"
    more=0.
    # First prove the shortest distance. A nearby outer branch may only win
    # inside a strict budget. The user can turn this preference off.
    if ok and edge and not cancel() and order:
        budget=min(best*.01,40.)
        branches=exposed(base,xy)
        if branches and order[0] not in {i for i,weight in branches}:
            adjusted=base.copy()
            for i,weight in branches:
                adjusted[0,i+1]=adjusted[i+1,0]=base[0,i+1]-budget*weight
            alt,finished=exact_path(adjusted,order,seconds=min(2.5,seconds),cancel=cancel)
            increase=length(base,alt)-best
            if (alt[0]!=order[0] and -.001<=increase<=budget+.0001 and
                    length(adjusted,alt)<length(adjusted,order)-.001):
                order=alt
                status="edge"
                more=max(0.,increase)
    return Route(zone,origin,tuple(options[i] for i in order),status,more)


class Planner:
    """One native solver worker, with latest-request wins and no stale results."""
    def __init__(self):
        self.route=None
        self.signature=None
        self.generation=0
        self.request=None
        self.result=None
        self.changed=threading.Condition()
        self.closing=False
        self.thread=None
        self.at=-1.e6

    def clear(self):
        """Discard both pending work and warm starts from a different selection."""
        with self.changed:
            self.generation+=1
            self.request=self.result=None
            self.route=self.signature=None
            self.at=-1.e6

    def _queue(self,n,origin,options,edge,previous,initial=None):
        with self.changed:
            self.request=(self.generation,n,origin,options,edge,previous,initial)
            if self.thread is None:
                self.thread=threading.Thread(target=self._work,name="remaining-stops",daemon=True)
                self.thread.start()
            self.changed.notify_all()

    def _work(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda:self.request is not None or self.closing)
                if self.closing:
                    return
                number,n,origin,options,edge,previous,initial=self.request
                self.request=None
            def cancelled():
                return self.closing or self.generation!=number
            try:
                if cancelled():
                    continue
                if initial is None:
                    # A few hundred chests/puzzles fit the matrix but the full
                    # multi-start search would stall drawing on the UI thread.
                    _,_,order=problem(n,origin,options,previous,cancel=cancelled)
                    if cancelled():
                        continue
                    route=Route(n,origin,tuple(options[i] for i in order),"estimate")
                else:
                    route=optimize(n,origin,options,*initial,edge,cancel=cancelled)
            except Exception:
                LOG.exception("Unable to optimise route, retaining initial path")
                if initial is None:
                    continue
                route=Route(n,origin,tuple(options[i] for i in initial[2]),"estimate")
            with self.changed:
                if not cancelled():
                    self.result=(number,route)

    def _deviated(self,position):
        if not self.route or not self.route.target:
            return False
        z=REGIONS[self.route.zone]
        src=self.route.origin
        dest=self.route.target.xy
        moved=z.metres(src,position)
        start=z.metres(src,dest)
        remaining=z.metres(position,dest)
        if moved<24.:
            return False
        # Small wobbles or forward movement along the planned segment do not
        # invalidate the ordering. A turn away or a teleport does.
        return moved+remaining-start>46. or (moved>110 and moved+remaining-start>18.)

    def update(self,n,origin,pending,edge,force=False):
        if not origin or n not in REGIONS:
            return None
        now=time.monotonic()
        options=tuple(pending)
        key=(n,options,bool(edge))
        with self.changed:
            if self.result is not None:
                gen,route=self.result
                self.result=None
                if self.generation==gen:
                    self.route=route
        if (not force and self.signature==key and
            (now-self.at<1.15 or not self._deviated(origin))):
            return self.route
        self.at=now
        previous=self.route.stops if self.route and self.route.zone==n else ()
        self.signature=key
        self.generation+=1
        if not options:
            self.route=Route(n,origin,(),"done")
            return self.route
        if len(options)>FULL_ROUTE_LIMIT:
            # Preserve the good remaining path between visits while refining it.
            # If a different set was chosen, start with a bounded local preview.
            if len(options)<=ESTIMATE_LIMIT:
                self._queue(n,origin,options,edge,previous)
                if len(previous)>=len(options) and not self._deviated(origin):
                    keys={p.key for p in options}
                    kept=tuple(p for p in previous if p.key in keys)
                    if len(kept)==len(options):
                        self.route=Route(n,origin,kept,"estimate")
                        return self.route
            # Dense gathering layers can have thousands of stops. Never allocate
            # a full pairwise matrix. Refill the route after each visit.
            x,y=origin
            nearby=nsmallest(LOCAL_STOPS,options,key=lambda p:(p.x-x)**2+(p.y-y)**2)
            _,_,order=problem(n,origin,nearby,previous)
            self.route=Route(n,origin,tuple(nearby[i] for i in order),"local")
            return self.route
        cost,xy,seed=problem(n,origin,options,previous)
        state="shortest" if len(options)<=2 else "planning"
        self.route=Route(n,origin,tuple(options[i] for i in seed),state)
        if state=="planning":
            self._queue(n,origin,options,bool(edge),previous,(cost,xy,seed))
        return self.route

    def stop(self):
        with self.changed:
            self.closing=True
            self.changed.notify_all()
        if self.thread:
            self.thread.join(timeout=1.)
