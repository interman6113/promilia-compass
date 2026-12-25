"""Read camera yaw from the radial white view fan on a north-up minimap."""
from __future__ import annotations

from functools import lru_cache
import math
import cv2 as cv
import numpy as np


@lru_cache(6)
def _rays(scale):
    # Reference HUD pixels at 2160p. Skip the orange character marker entirely.
    angles=np.deg2rad(np.arange(360,dtype=np.float32))
    radius=np.arange(23.,100.,2.,dtype=np.float32)[:,None]
    # Each edge is slightly displaced from the centre at its narrow end.
    half=np.deg2rad(48.+68./radius)
    x,y=[],[]
    for edge in (-half,half):
        for offset in (3.25,-3.25,1.7,-1.7):
            a=angles+edge-np.sign(edge)*offset/radius
            x.append(np.cos(a)*radius*scale)
            y.append(np.sin(a)*radius*scale)
    opacity=.32*(1.-radius/122.)
    contrast=-np.log(1.-opacity)
    return np.vstack(x),np.vstack(y),.89*contrast[None,:,:,None]


def camera_yaw(patch,cx,cy,scale):
    """Clockwise from screen right, in radians. None if the white fan is ambiguous.

    Translucent white scales the distance of each colour channel from white.
    Check the log-ratio on both fan edges against its expected radial falloff.
    Outliers from roads, labels and waypoints contribute little to the score.
    """
    x,y,contrast=_rays(round(float(scale),5))
    pixels=cv.remap(patch,x+cx,y+cy,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
    values=np.log(265.-pixels[:,:,:3].astype(np.float32)).reshape(2,4,-1,360,3)
    signal=(.57*(values[:,1]-values[:,0])+.43*(values[:,3]-values[:,2]))/contrast
    fit=np.clip(1.-1.04*np.abs(signal-1.),0.,1.)-.22*np.clip(-signal,0.,1.)
    both=fit.mean(axis=(1,3))
    weak=both.min(axis=0)
    scores=.82*both.mean(axis=0)+.18*weak
    best=int(scores.argmax())
    peak=scores[best]
    if peak<.335 or weak[best]<.155:
        return None
    competitors=np.roll(scores,180-best)
    if peak-max(competitors[:166].max(),competitors[195:].max())<.115:
        return None
    before,after=scores[best-1],scores[(best+1)%360]
    gap=2*peak-before-after
    delta=.5*(after-before)/gap if gap>1e-6 else 0.
    return math.radians(best+float(delta))


def relative_angle(direction,heading):
    """Positive is a right turn in clockwise screen coordinates."""
    return (direction-heading+math.pi)%(2.*math.pi)-math.pi
