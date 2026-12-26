"""Validated, precomputed patrol loops for the optional local Kibo index."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
import logging

import numpy as np

from atlas import ASSETS, REGIONS

PLAN_FILE = ASSETS / "patrol_plan.json"
SCAN_RADIUS = 100  # Game search distance, independent of the line-painting preference.
PLAN_RADIUS = SCAN_RADIUS - 10  # Leave room for imperfect steering and screen alignment.


def locations(index, zone):
    """Stable world-coordinate order also defines the saved contact bit order."""
    return np.array(sorted({s.xy for s in index.by_key[zone].values()
                            if s.kind in ("kibo", "boss")}), dtype=float).reshape(-1, 2)


def squared(v):
    return v[..., 0]**2 + v[..., 1]**2


def project(points, nodes):
    """Exact nearest segment, continuous order along it and projection onto it."""
    a = nodes[:-1]
    v = np.diff(nodes, axis=0)
    x = points[:, 0, None] - a[:, 0]
    y = points[:, 1, None] - a[:, 1]
    t = np.clip((x*v[:, 0] + y*v[:, 1]) / np.maximum(1e-15, squared(v)), 0., 1.)
    d2 = (x - t*v[:, 0])**2 + (y - t*v[:, 1])**2
    seg = np.argmin(d2, axis=1)
    rows = np.arange(len(seg))
    frac = t[rows, seg]
    return d2[rows, seg], seg + frac, a[seg] + frac[:, None]*v[seg]


def fingerprint(points, nodes, units):
    # A changed layout or index must never reinterpret an old line or bit mask.
    digest = sha256(np.array([len(points), len(nodes), units], dtype="<f8").tobytes())
    for xy in (points, nodes):
        digest.update(np.asarray(xy, dtype="<f8").tobytes())
    return digest.hexdigest()[:20]


@dataclass(frozen=True)
class Plan:
    key: str
    nodes: np.ndarray
    points: np.ndarray


def validate(record, points, units):
    nodes = np.asarray(record["nodes"], dtype=float)
    if (not len(points) or nodes.ndim != 2 or nodes.shape[1] != 2 or
            not 4 <= len(nodes) <= 1024 or not ((nodes >= 0) & (nodes <= 4096)).all() or
            not np.array_equal(nodes[0], nodes[-1]) or
            np.any(squared(np.diff(nodes, axis=0)) < .01)):
        raise ValueError("invalid patrol geometry")
    key = fingerprint(points, nodes, units)
    if record["key"] != key:
        raise ValueError("patrol and map index differ")
    for i in range(0, len(points), 128):
        d2, _, _ = project(points[i:i+128], nodes)
        if not np.all(d2 <= (PLAN_RADIUS * units)**2):
            raise ValueError("incomplete Kibo coverage")
    nodes.flags.writeable = points.flags.writeable = False
    return Plan(key, nodes, points)


@lru_cache(maxsize=8)
def load_plan(zone, index):
    """Only use a plan matching the installed index. Keep the original maps usable."""
    if not index.groups.get("kibo") or not PLAN_FILE.is_file():
        return None
    points = locations(index, zone)
    if len(points) < 3:
        return None
    try:
        raw = json.loads(PLAN_FILE.read_text("utf8"))
        if raw["format"] != 1:
            raise ValueError("unknown patrol plan format")
        return validate(raw["zones"][zone], points, REGIONS[zone].units)
    except (OSError, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        logging.getLogger("eggmap").warning("Using original %s patrol (%s)", zone, exc)
        return None


def in_range(points, start, end, radius):
    """Test an entire validated movement, including the stationary case."""
    v = np.subtract(end, start, dtype=float)
    delta = points - start
    t = np.clip((delta @ v) / max(1e-12, v @ v), 0., 1.)
    return squared(delta - t[..., None]*v) <= (radius + 1.e-8)**2


class Contacts:
    """Keep the flight inside each search disk even when painting cuts a corner.

    These bits only constrain navigation. The progress bar always measures the
    length of the painted line, with no additional weight for spawn density.
    """
    def __init__(self, plan, centres):
        self.points = plan.points
        self.seen = np.zeros(len(self.points), dtype=bool)
        self.foot = np.empty(len(self.points), dtype=np.intp)
        for i in range(0, len(self.points), 64):
            delta = self.points[i:i+64, None, :] - centres
            self.foot[i:i+64] = np.argmin(squared(delta), axis=1)

    def encode(self):
        return np.packbits(self.seen).tobytes().hex()

    def decode(self, text):
        size = (len(self.seen) + 7) // 8
        if isinstance(text, str) and len(text) == 2*size:
            try:
                packed = bytes.fromhex(text)
                if len(packed) == size:
                    return np.unpackbits(np.frombuffer(packed, dtype=np.uint8),
                                         count=len(self.seen)).astype(bool)
            except ValueError:
                pass
        # Preserve valid line progress but rescan contacts if the mask is damaged.
        return np.zeros_like(self.seen)

    def aim(self, trail, player, radius):
        """Continue along the loop, steering back to any missed outside positions."""
        pending = ~trail.mask
        pending[self.foot[~self.seen]] = True
        todo = np.flatnonzero(pending)
        u = trail.units
        # Work in arc length, since the samples near short bends can be < 4 m.
        arc = trail.distance[todo]
        index = None
        if trail.direction is not None:
            prev, sign = trail.direction
            ahead = (sign * (arc - trail.distance[prev])) % trail.total
            j = int(ahead.argmin())
            if ahead[j] < 360 and squared(trail.centres[todo[j]] - player) < (360*u)**2:
                index = todo[j]
        if index is None:
            # Start near the player. Prefer an open end over splitting a long run.
            distance = np.sqrt(squared(trail.centres[todo] - player)) / u
            gaps = (np.roll(arc, -1) - trail.distance[todo+1]) % trail.total
            bonus = np.minimum(75., np.maximum(gaps, np.roll(gaps, 1)))
            j = int(np.argmin(distance - bonus))
            index = todo[j]
            sign = 1 if gaps[j-1] >= gaps[j] else -1
        trail.direction = index, sign
        corner = np.searchsorted(trail.corners, index, side="right") - (sign < 0)
        bend = trail.nodes[corner]
        point = trail.centres[index]
        # Cutting to the next bend is safe only if the first missing sample and
        # all unscanned positions assigned to that sample will come into range.
        outside = self.points[(self.foot == index) & ~self.seen]
        if ((trail.mask[index] or in_range(point, player, bend, (radius - .25)*u)) and
                (not len(outside) or in_range(outside, player, bend, (SCAN_RADIUS - 4)*u).all())):
            return bend
        return point
