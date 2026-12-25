"""Distance along a traced patrol, independent of zoom, FPS and screen resolution."""
from __future__ import annotations

import json
import math

import numpy as np

from atlas import ASSETS, REGIONS, Spot

TRACES = json.loads((ASSETS / "patrol.json").read_text("utf-8"))
STEP = 4.0  # Max sample length in approximate game metres. Keep stable for saved intervals.
MIN_RADIUS = 10
MAX_RADIUS = 100


def intervals(bits):
    """Half-open intervals of true samples, including the two boundary cases."""
    edges = np.flatnonzero(np.diff(bits, prepend=False, append=False))
    return edges.reshape(-1, 2).tolist()


class Patrol:
    def __init__(self, zone):
        self.zone = zone
        self.units = REGIONS[zone].units
        trace = TRACES[zone]
        scale = np.array(trace["view"][:2])
        origin = np.array(trace["view"][2:])
        self.nodes = (np.array(trace["nodes"]) - origin) / scale
        lengths = np.linalg.norm(np.diff(self.nodes, axis=0), axis=1) / self.units
        counts = np.maximum(1, np.ceil(lengths / STEP).astype(int))
        self.corners = np.cumsum(np.r_[0, counts])
        self.edges = np.vstack([np.linspace(a, b, count, endpoint=False)
                                for a, b, count in zip(self.nodes, self.nodes[1:], counts)]
                               + [self.nodes[-1:]])
        self.centres = (self.edges[1:] + self.edges[:-1]) * .5
        self.distance = np.cumsum(np.r_[0., np.repeat(lengths / counts, counts)])
        self.total = float(self.distance[-1])
        self.mask = np.zeros(len(self.centres), dtype=bool)
        self.revision = 0
        self.paused_at = None
        self.restore([])

    def _decode(self, saved):
        bits = np.zeros_like(self.mask)
        if isinstance(saved, list):
            for part in saved:
                if (isinstance(part, list) and len(part) == 2 and
                        all(type(v) is int for v in part) and 0 <= part[0] < part[1] <= len(self.mask)):
                    bits[part[0]:part[1]] = True
        return bits

    def restore(self, saved, player=None, after_edit=None):
        """Undo a local edit without losing unrelated new coverage since the edit."""
        previous = self._decode(saved)
        if after_edit is not None:
            changed = previous ^ self._decode(after_edit)
            self.mask[changed] = previous[changed]
        else:
            self.mask[:] = previous
        self.paused_at = player
        self.direction = None
        self._refresh()

    def _refresh(self):
        self.revision += 1
        self.saved = intervals(self.mask)
        self.gaps = intervals(~self.mask)
        self.remaining = float(sum(self.distance[j] - self.distance[i] for i,j in self.gaps))
        self.done = not self.gaps
        self.tenths = 1000 if self.done else max(0, min(999, int(1000 * (1 - self.remaining/self.total))))
        self.percent = self.tenths // 10
        self.label = f"{self.tenths/10:g}%" if self.tenths or not self.saved else "<0.1%"
        # Preserve every bend but omit intermediate collinear samples for drawing.
        parts = []
        for i, j in sorted(self.saved + self.gaps):
            middle = self.corners[(self.corners > i) & (self.corners < j)]
            pts = self.edges[np.r_[i, middle, j]]
            parts.append((bool(self.mask[i]), tuple(map(tuple, pts.tolist()))))
        self.parts = tuple(parts)

    def sweep(self, start, end, radius):
        """Union of discs along one short, validated player movement."""
        if self.paused_at is not None:
            if math.dist(end, self.paused_at) < self.units * 7:
                return False
            self.paused_at = None
            start = end
        if self.done:
            return False
        dx, dy = end[0] - start[0], end[1] - start[1]
        x = self.centres[:, 0] - start[0]
        y = self.centres[:, 1] - start[1]
        denom = dx*dx + dy*dy
        if denom > .01:
            t = np.clip((x*dx + y*dy)/denom, 0., 1.)
            x -= t*dx
            y -= t*dy
        # Inclusive boundary, allowing for round-off after the map transform.
        # Test every sample so a nearby return leg is painted in the same frame.
        hits = (x*x + y*y <= (radius*self.units + 1.e-8)**2) & ~self.mask
        if not hits.any():
            return False
        self.mask |= hits
        self._refresh()
        return True

    def nearest(self, xy):
        xy = np.asarray(xy)
        d = self.centres - xy
        d2 = np.einsum("ij,ij->i", d, d)
        i = int(np.argmin(d2))
        return i, math.sqrt(d2[i])/self.units

    def edit(self, i, radius, value, player=None):
        """Override only the selected stretch, without crossing to a parallel trail."""
        mid = (self.distance[1:] + self.distance[:-1]) * .5
        portion = np.abs(mid - mid[i]) <= radius
        if np.all(self.mask[portion] == value):
            return False
        self.mask[portion] = value
        if not value and player and math.dist(player, self.centres[i]) < self.units*(2*radius+4):
            self.paused_at = player
        self.direction = None
        self._refresh()
        return True

    def aim(self, player, radius):
        """Join a nearby open end, then look ahead only to the next bend or gap.

        Prefer continuing in the current direction when two ends are similarly
        close. Each run is identified by its far end so it survives painting.
        """
        if self.done or player is None:
            return None
        choices = []
        for i, j in self.gaps:
            for entry, end, sign in ((i, j-1, 1), (j-1, i, -1)):
                d = math.dist(self.centres[entry], player)/self.units
                bonus = 38 if self.direction == (end, sign) else 0
                choices.append((d - bonus, d, entry, end, sign))
        _, dist, entry, end, sign = min(choices)
        self.direction = end, sign
        xy = self.centres[entry]
        if dist <= radius + STEP + 1 and entry != end:
            # Advance the target only if following it will actually cover entry.
            # This avoids cutting across a corner from the other side of a river.
            bend = self.corners[np.searchsorted(self.corners, entry, side="right") - (sign < 0)]
            limit = min(end+1, bend) if sign == 1 else max(end, bend)
            start = entry + (sign < 0)
            length = abs(self.distance[limit] - self.distance[start])
            if length > .01:
                ahead = min(1., 100./length)
                wish = self.edges[start] + ahead*(self.edges[limit] - self.edges[start])
                ray = wish - player
                v = xy - player
                t = np.clip((ray @ v) / max(.01, ray @ ray), 0., 1.)
                if np.linalg.norm(v - ray*t) <= self.units * (radius - .5):
                    xy = wish
        return Spot("星彩", float(xy[0]), float(xy[1]), "patrol")
