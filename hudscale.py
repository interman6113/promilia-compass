"""Infer HUD scale independently of the game's render or desktop resolution."""
from __future__ import annotations

import cv2 as cv
import numpy as np

from atlas import ASSETS
from features import small


class Labels:
    """Recognize both key labels and require consistent size and position."""
    def __init__(self):
        with np.load(ASSETS/"labels.npz",allow_pickle=False) as data:
            self.refs=((data["esc"],52,10),(data["north"],245,22))

    def measure(self,frame,scale):
        h,w=round(228*scale),round(584*scale)
        if w>frame.shape[1] or h>frame.shape[0] or h<35:
            return None
        img=cv.cvtColor(small(frame[:h,:w],(292,114)),cv.COLOR_BGR2GRAY)
        points=[]
        for ref,cx,pad in self.refs:
            rx=ref.shape[1]//2
            left=cx-rx-pad
            patch=img[59:106,left:cx+rx+pad]
            score=cv.matchTemplate(patch,ref,cv.TM_CCOEFF_NORMED)
            _,peak,_,(x,y)=cv.minMaxLoc(score)
            if peak<.40:
                return None
            points.append((peak,(left+x+rx)*w/292.,(59+y+9)*h/114.))
        (a,x1,y1),(b,x2,y2)=points
        # Least-squares scale from two hotkey centres on the 3840x2160 HUD.
        s=(104*x1+490*x2+165*(y1+y2))/(104**2+490**2+2*165**2)
        error=max(abs(x1/s-104),abs(x2/s-490),abs(y1/s-165),abs(y2/s-165))
        if error>7.:
            return None
        return s,min(a,b),a+b,error

    def locate(self,frame,usual,discover):
        base=min(frame.shape[1]/3840.,frame.shape[0]/2160.)
        tests=list(usual)
        if discover:
            tests.extend(base*m for m in (.8,1.2,.9,1.1,1.3,1.4,1.5,.73,.67))
        best=None
        for trial in tests:
            result=self.measure(frame,trial)
            if result is None:
                continue
            s,weak,both,error=result
            if abs(s/trial-1.)>.008:
                result=self.measure(frame,s)
                if result is None:
                    continue
                s,weak,both,error=result
            if weak<.43 or both<1.04 or error>4.6:
                continue
            score=both-.025*error
            if best is None or score>best[0]:
                best=(score,s)
            if score>1.37 and error<2.5:
                break
        if best is None:
            return None
        s=best[1]
        # Keep a stable centre and aperture at the common display dimensions.
        return next((q for q in usual if abs(q/s-1)<.005),round(s,5))
