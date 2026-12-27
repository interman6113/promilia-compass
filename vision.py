"""Read-only, local matching for the adventure map, minimap and matching puzzle."""
from __future__ import annotations

from functools import lru_cache
import math
import time

import cv2 as cv
import numpy as np

from atlas import ASSETS, REGIONS, Pose, Reading
from features import detail, heading_stamp, light, map_contrast, marker_planes, small
from heading import camera_yaw
from hudscale import Labels
from linkup import PairReader
from feeding import create_reader
from layers import catalog
from map_icons import MiniIcons

cv.setNumThreads(3)
cv.ocl.setUseOpenCL(False)


class Arrow:
    """Compare orange body + white rim + brown ornament at every heading."""
    def __init__(self, binary):
        y, x = np.nonzero(binary[0])
        centre = np.array([x.mean(), y.mean()])
        bank = []
        offsets = []
        for angle in range(0, 360, 10):
            m = cv.getRotationMatrix2D(tuple(centre), angle, 1.)
            m[:, 2] += 28 - centre
            levels = [cv.warpAffine(plane, m, (57, 57), flags=cv.INTER_NEAREST)
                      for plane in binary]
            bank.append(np.array(levels, np.uint8) > 0)
            offsets.append(m @ np.array([28.5, 28.5, 1.]) - 28)
        self.bank = np.array(bank, np.float32)
        self.flat = (self.bank / np.maximum(1, self.bank.sum(axis=(2, 3), keepdims=True))).reshape(-1, 57**2)
        self.offsets = offsets

    def find(self, half, cutoff):
        h, w = half.shape[:2]
        planes = marker_planes(half)
        _, _, stats, centers = cv.connectedComponentsWithStats(planes[0], connectivity=8)
        best, bestpt = .59, None
        for (_, _, rw, rh, area), (cx, cy) in zip(stats[1:], centers[1:]):
            if not (104 <= area <= 400 and 12 <= min(rw, rh) and max(rw, rh) <= 44):
                continue
            # The orange badge at the edge points to an off-screen character.
            if not (58 < cx < min(cutoff - 30, w - 58) and 58 < cy < h - 58):
                continue
            if cx < 230 and cy < 90:
                continue
            x, y = round(cx), round(cy)
            slices = [p[y-28:y+29, x-28:x+29] for p in planes]
            if cv.countNonZero(slices[1]) < 72:
                continue
            mask = np.array([cv.dilate(p, np.ones((3, 3), np.uint8)) for p in slices],
                            np.float32).reshape(3, -1)/255.
            scores = (self.flat.reshape(-1, 3, 57*57)*mask[None, :, :]).sum(axis=2)
            quality = scores @ np.array([.47, .35, .18])
            i = int(np.argmax(quality))
            if scores[i, 0] < .70 or scores[i, 1] < .44 or quality[i] <= best:
                continue
            best, bestpt = float(quality[i]), (np.array([cx, cy]) + self.offsets[i])
        return tuple(bestpt) if bestpt is not None else None


class LargeMap:
    """Register map terrain to screen. Only scale and translation are feasible."""
    def __init__(self, db):
        self.names = tuple(db)
        self.xy = {n: db[n]["points"] for n in db}
        self.matcher = cv.FlannBasedMatcher(dict(algorithm=1, trees=3), dict(checks=38))
        self.matcher.add([db[n]["desc"].astype(np.float32) for n in db])
        self.matcher.train()
        self.detector = cv.SIFT_create(nfeatures=2400, contrastThreshold=.022, edgeThreshold=12)
        self.clear()

    def clear(self):
        self.previous = None
        self.pose = None
        self.points = None
        self.last_full = -100.
        self.source_size = None

    @staticmethod
    def fit(a, b, error=2.1, min_inliers=10):
        if len(a) < min_inliers:
            return None
        m, mask = cv.estimateAffinePartial2D(a, b, method=cv.RANSAC, ransacReprojThreshold=error,
                                             maxIters=1500, confidence=.997, refineIters=7)
        if m is None or not np.isfinite(m).all() or m[0, 0] <= 0 or abs(m[0, 1]) > .017*m[0, 0]:
            return None
        active = mask.ravel().astype(bool)
        for _ in range(2):
            if active.sum() < min_inliers:
                return None
            aa, bb = a[active].astype(float), b[active].astype(float)
            if np.linalg.norm(np.ptp(bb, axis=0)) < 77 or np.min(np.ptp(bb, axis=0)) < 22:
                return None
            ac, bc = aa.mean(0), bb.mean(0)
            slope = float(np.sum((aa-ac)*(bb-bc))/max(1e-9, np.sum((aa-ac)**2)))
            bias = bc-slope*ac
            err = np.linalg.norm(b.astype(float)-(a.astype(float)*slope+bias), axis=1)
            active = err < error
        if active.sum() < min_inliers:
            return None
        return slope, bias, active, float(np.median(err[active]))

    def locate(self, half, original, stamp):
        wh = (max(320, round(half.shape[1]*.40)), max(200, round(half.shape[0]*.40)))
        gray = light(small(half, wh))
        if original != self.source_size or self.previous is None or self.previous.shape != gray.shape:
            self.clear()
            self.source_size = original
        now = stamp
        if self.pose is not None and self.previous is not None:
            diff = cv.absdiff(gray[::3, ::3], self.previous[::3, ::3])
            if np.mean(diff > 12) < .006 and diff.mean() < 2.5 and now-self.last_full < 6.:
                return self.pose
            if self.points is not None and len(self.points) >= 20 and now-self.last_full < .85:
                nxt, status, err = cv.calcOpticalFlowPyrLK(self.previous, gray, self.points, None,
                                                           winSize=(19,19), maxLevel=3)
                ok = (status.ravel() == 1) & (err.ravel() < 15.)
                if int(ok.sum()) >= max(16, .34*len(self.points)):
                    matched = self.fit(self.points[ok], nxt[ok], 1.3, 15)
                    if matched:
                        slope, bias, good, residual = matched
                        old = self.pose
                        if (.72 < slope < 1.34 and good.mean() > .58 and residual < .8):
                            s = original[0] / wh[0]
                            offset = (np.array([old.dx, old.dy]) + .5 - .5*s)*slope + bias*s + .5*s - .5
                            self.pose = Pose(old.zone, old.scale*slope, *offset, old.quality)
                            self.previous, self.points = gray, nxt[ok][good].copy()
                            return self.pose
        keys, desc = self.detector.detectAndCompute(map_contrast(gray), None)
        if desc is None or len(keys) < 16:
            self.clear()
            return None
        groups = {n: [] for n in self.names}
        for m, other in self.matcher.knnMatch(desc, k=2):
            if m.distance < .784*other.distance:
                groups[self.names[m.imgIdx]].append(m)
        winner, most, landmarks = None, 0, None
        for n, matches in groups.items():
            if len(matches) < 10:
                continue
            a = self.xy[n][[m.trainIdx for m in matches]]
            b = np.array([keys[m.queryIdx].pt for m in matches], np.float32)
            fit = self.fit(a, b)
            if not fit:
                continue
            slope, bias, ok, error = fit
            votes = int(ok.sum())
            if votes <= most or not (.048 < slope < 3.1) or error > 1.15:
                continue
            if votes < 18 and (ok.mean() < .18 or np.max(np.ptp(b[ok], axis=0)) < .24*min(wh)):
                continue
            scale = original[0]/wh[0]
            winner = Pose(n, slope*scale, *((bias+.5)*scale-.5), min(1., votes/45.))
            most = votes
            chosen = b[ok]
            landmarks = chosen[::max(1, len(chosen)//160)].copy()
        if winner is None:
            self.clear()
            return None
        self.last_full = now
        self.previous, self.pose, self.points = gray, winner, landmarks
        return winner


@lru_cache(maxsize=32)
def ring(size):
    y, x = np.indices((size, size))
    r2 = ((x+.5-size*.5)**2 + (y+.5-size*.5)**2)/(size*.5)**2
    return ((r2 < .965) & (r2 > .079)).astype(np.float32)


class SmallMap:
    """Coarse search over both regions, followed by local high-pass matching."""
    def __init__(self, db):
        self.coarse = {n: d["coarse"].astype(np.float32) for n,d in db.items()}
        self.fine = {n: d["fine"].astype(np.float32) for n,d in db.items()}
        self.last = None
        self.last_size = {}
        self.last_global = -100.
        self.failure = 0

    def anchor(self, zone, xy, stamp):
        self.last = (zone, xy, stamp)

    @staticmethod
    def _measure(frame, width):
        return detail(small(frame, (width, width))).astype(np.float32)*ring(width)

    def search(self, gray, stamp):
        cache = {}
        def template(d):
            if d not in cache:
                cache[d] = self._measure(gray, d)
            return cache[d]

        def refine(zone, diameter, x, y, span):
            image = self.fine[zone]
            radius = diameter//2
            x0, y0 = max(0, round(x/2)-span-radius), max(0, round(y/2)-span-radius)
            x1, y1 = round(x/2)+span+radius+1, round(y/2)+span+radius+1
            roi = image[y0:y1, x0:x1]
            if min(roi.shape) < diameter:
                return None
            m = cv.matchTemplate(roi, template(diameter), cv.TM_CCORR_NORMED)
            _, high, _, (px, py) = cv.minMaxLoc(m)
            # Subpixel peak interpolation, with clamping for non-parabolic maxima.
            def shift(a, b, c):
                q = a - 2*b + c
                return float(np.clip(.5*(a-c)/q, -.5, .5)) if q < -1e-5 else 0.
            sx = shift(m[py,px-1],high,m[py,px+1]) if 0<px<m.shape[1]-1 else 0.
            sy = shift(m[py-1,px],high,m[py+1,px]) if 0<py<m.shape[0]-1 else 0.
            actual = (2*(x0+px+sx)+diameter-.5, 2*(y0+py+sy)+diameter-.5)
            return high, zone, actual, diameter

        best = None
        if self.last is not None:
            n, loc, old = self.last
            if 0 <= stamp-old < 4.:
                widths = [self.last_size.get(n, 82 if n == "east" else 98)]
                if n == "west" and n not in self.last_size:
                    widths.append(82)
                for d in widths:
                    match = refine(n, d, *loc, min(120, 19 + round((stamp-old)*60)))
                    if match and match[0] >= .385 and (not best or match[0] > best[0]):
                        best = match
                if best and (best[0] < .47 and REGIONS[n].metres(loc, best[2]) > 8+40*(stamp-old)):
                    best = None
        if best is None:
            if stamp - self.last_global < .33:
                return None
            self.last_global = stamp
            choices = [("east",41), ("west",49), ("west",41)]
            for n, size in self.last_size.items():
                pair = (n, round(size/2))
                if pair not in choices:
                    choices.insert(0, pair)
            if self.failure:
                wider = [(36,45,54),(32,38,52),(43,47,58)]
                sizes = wider[(self.failure-1)%len(wider)]
                choices += [(z, d) for z in REGIONS for d in sizes]
            pool = []
            for n, d in choices:
                out = cv.matchTemplate(self.coarse[n], template(d), cv.TM_CCORR_NORMED)
                for _ in range(2):
                    _, score, _, (x, y) = cv.minMaxLoc(out)
                    if score < .302:
                        break
                    pool.append((score, n, 4*x+2*d-.5, 4*y+2*d-.5, 2*d))
                    cv.circle(out, (x,y), 7, -1., -1)
                if pool and max(pool)[0] > .61:
                    break
            results = []
            for peak, n, x, y, initial in sorted(pool, reverse=True)[:5]:
                spans = [0,-2,2,-4,4] if peak < .62 else [0]
                tests = [refine(n, initial+i, x, y, 5) for i in spans]
                hits = [v for v in tests if v is not None]
                if hits:
                    hit = max(hits)
                    if hit[0] >= .424:
                        results.append(hit)
            if results:
                results.sort(reverse=True)
                guess = results[0]
                unique = all(other[0] < guess[0]-.06 or
                             (guess[1] == other[1] and math.dist(guess[2], other[2]) < 20)
                             for other in results[1:])
                if unique:
                    best = guess
        if best is None:
            self.failure += 1
            return None
        quality, n, pos, d = best
        self.failure = 0
        self.last_size[n] = d
        self.anchor(n, pos, stamp)
        return n, pos, quality, d


class Locator:
    def __init__(self):
        with np.load(ASSETS/"hud.npz", allow_pickle=False) as data:
            self.title = data["stamp"]
            self.arrow = Arrow(data["arrow"])
        db = {}
        for n in REGIONS:
            with np.load(ASSETS/(n+".npz"), allow_pickle=False) as data:
                db[n] = dict(data)
        self.large = LargeMap(db)
        self.mini = SmallMap(db)
        self.labels = Labels()
        self.pair_reader = PairReader()
        self.feeding_reader = create_reader()
        self.icons = MiniIcons(catalog())
        self.hud_scale = None
        self.last_size = None
        self.last_discovery = -1.e9

    def _header(self, frame, scale):
        h,w = round(210*scale), round(530*scale)
        region = small(frame[:h,:w], (265,105))
        q = cv.matchTemplate(heading_stamp(region), self.title, cv.TM_CCORR_NORMED)
        return cv.minMaxLoc(q)[1]

    def _header_scale(self, frame):
        # Search only the small title patch after a normal-scale miss. Do not
        # repeatedly scan the game world while a menu or loading screen is up.
        first=min(frame.shape[1]/3840.,frame.shape[0]/2160.)
        options=(first*1.022**i for i in range(-18,20))
        score,s=max((self._header(frame,a),a) for a in options)
        return s if score>.56 else None

    @staticmethod
    def _mini(frame, scale, confirmed=False):
        cx, cy, radius = round(290*scale), round(246*scale), round(144*scale)
        window = frame[cy-radius:cy+radius, cx-radius:cx+radius]
        if window.shape[:2] != (radius*2, radius*2):
            return None
        k = round(26*scale)
        mid = small(window[radius-k:radius+k, radius-k:radius+k], (52,52))
        gold, white, _ = marker_planes(mid)
        firm=64<cv.countNonZero(gold)<710 and cv.countNonZero(white)>=(12 if scale<.46 else 26)
        if not firm:
            if not confirmed:
                return None
            # Downsampling can erase the thin white rim on the player marker.
            # A looser colour test is safe only with two matching UI anchors
            # and a subsequent, independent terrain match.
            hsv=cv.cvtColor(mid,cv.COLOR_BGR2HSV)
            color=cv.inRange(hsv,(8,48,176),(33,255,255))
            pale=cv.inRange(hsv,(0,0,176),(179,116,255))
            if not (110<cv.countNonZero(color)<2200 and cv.countNonZero(pale)>40):
                return None
        return light(window), (float(cx)-.5,float(cy)-.5)

    def read(self, frame, stamp=None, *, pairs=True, scan_icons=True, feeding=True):
        stamp = time.monotonic() if stamp is None else stamp
        h,w = frame.shape[:2]
        if min(h,w) < 320:
            return Reading("other", stamp)
        if feeding and self.feeding_reader is not None:
            current = self.feeding_reader.read(frame)
            if current is not None:
                self.large.clear()
                self.pair_reader.clear()
                return Reading("feeding",stamp,size=(w,h),hud=min(w/3840,h/2160),feeding=current)
        if pairs:
            board = self.pair_reader.read(frame,stamp)
            if board is not None:
                self.large.clear()
                return Reading("pairs",stamp,size=(w,h),hud=board.pitch/156.45,board=board)
        else:
            self.pair_reader.clear()
        if self.last_size != (w,h):
            self.last_size, self.hud_scale = (w,h), None
            self.last_discovery = -1.e9
            self.large.clear()
            self.mini.last_global = -1.e9
        sizes = [v for v in (self.hud_scale, min(h/2160, w/3840), h/2160, w/3840)
                 if v and v*550 < min(w,h)]
        scales = []
        for s in sizes:
            if not any(abs(s/x-1)<.018 for x in scales):
                scales.append(s)
        if not scales:
            return Reading("other",stamp)
        discover=stamp-self.last_discovery>.45
        header=next((s for s in scales if self._header(frame,s)>.56),None)
        labels=None
        if header is None:
            labels=self.labels.locate(frame,scales,discover)
            if labels is None and discover:
                self.last_discovery=stamp
                header=self._header_scale(frame)
        if header is not None:
            s=header
            self.hud_scale = s
            half = small(frame, (round(w/(2*s)), round(h/(2*s))))
            pose = self.large.locate(half,(w,h),stamp)
            if not pose:
                return Reading("map_lost",stamp,size=(w,h),hud=s)
            side_patch = half[int(.12*len(half)):int(.90*len(half)):6,int(half.shape[1]*.815)::6,:3]
            side = float((side_patch.min(axis=2) > 182).mean()) > .72
            cutoff = half.shape[1] - (495 if side else 0)
            arrow = self.arrow.find(half,cutoff)
            player = None
            if arrow is not None:
                px = (arrow[0]+.5)*w/half.shape[1]-.5
                py = (arrow[1]+.5)*h/half.shape[0]-.5
                player = pose.world(px,py)
                if not (0<player[0]<4096 and 0<player[1]<4096):
                    player = None
                else:
                    self.mini.anchor(pose.zone,player,stamp)
            return Reading("map",stamp,pose,player,(w,h),s,side)
        self.large.clear()
        for s in ([labels] if labels is not None else scales):
            sample = self._mini(frame,s,labels is not None)
            if sample is None:
                continue
            gray, (cx,cy) = sample
            found = self.mini.search(gray,stamp)
            if found:
                self.hud_scale = s
                zone, p, q, diameter = found
                m = gray.shape[1]/(2*diameter)
                pose = Pose(zone,m,cx-p[0]*m,cy-p[1]*m,q)
                radius=round(110*s)
                x0,y0=round(cx+.5)-radius,round(cy+.5)-radius
                patch=frame[y0:y0+2*radius,x0:x0+2*radius]
                heading=camera_yaw(patch,cx-x0,cy-y0,s)
                icons=self.icons.read(frame,pose,s,p) if scan_icons else ()
                return Reading("mini",stamp,pose,p,(w,h),s,heading=heading,icons=icons)
            return Reading("mini_lost",stamp,size=(w,h),hud=s)
        return Reading("other",stamp,size=(w,h))
