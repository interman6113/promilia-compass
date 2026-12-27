"""Coordinate conversions and the two independently calibrated user maps."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal
import json
import math

if TYPE_CHECKING:
    from linkup import Board
    from guide_data import Feeding

ASSETS = Path(__file__).resolve().parent / "assets"
VERSION = "3.6.1"
RAW = json.loads((ASSETS / "points.json").read_text("utf-8"))

# Shared in-game symbol only. Keep each category, key and world position separate.
TENT_LAYERS = frozenset((
    "hg", "ck", "cr", "hc", "hz", "hm", "h3", "h5", "h6", "h8", "h9", "h11", "h13",
    "h14", "h18", "h19", "h21", "h23", "h24", "h26", "h28", "h29", "h31", "h35", "h41",
))
# Ordinary Umi and elemental puzzles disappear once solved. The jar challenge
# (h31) has its own tent and must never be inferred from a missing face.
ELEMENT_LAYERS = frozenset(("pa","pd","pe","pf","pi","pl","pn","pt","pw"))
FACE_LAYERS = ELEMENT_LAYERS | {"wu"}
ICON_LAYERS = TENT_LAYERS | FACE_LAYERS


@dataclass(frozen=True)
class Spot:
    key: str
    x: float
    y: float
    kind: str = "normal"
    title: str = ""
    layer: str = ""
    portrait: bytes = field(default=b"", repr=False, compare=False)

    @property
    def label(self):
        return self.title or self.key

    @property
    def xy(self):
        return self.x, self.y

    @property
    def special(self):
        return self.kind not in ("normal", "stripe", "custom")

    @property
    def icon_kind(self):
        return "tent" if self.layer in TENT_LAYERS else self.kind


@dataclass(frozen=True)
class Target:
    key: str
    kind: str
    angle: float
    metres: int
    on_mini: bool
    title: str = ""
    portrait: bytes = field(default=b"", repr=False, compare=False)

    @property
    def label(self):
        return self.title or self.key

    @property
    def direction(self):
        return ("東", "東南", "南", "西南", "西", "西北", "北", "東北")[round(self.angle*4/math.pi)%8]


class Region:
    def __init__(self, tag, meta):
        self.tag = tag
        self.name = meta["name"]
        self.code = meta["code"]
        self.bounds = tuple(meta["bounds"])
        self.ax, self.ay, self.bx, self.by = meta["transform"]
        self.units = meta["units"]  # terrain pixels per approximate game unit
        self.base = []
        for i, p in enumerate(meta["points"], 1):
            self.base.append(Spot(f"{self.code}{i:02d}", *self.to_world(*p[:2]),
                                  p[2] if len(p) > 2 else "normal"))

    def to_world(self, x, y):
        return (x - self.bx) / self.ax, (y - self.by) / self.ay

    def to_ref(self, x, y):
        return self.ax * x + self.bx, self.ay * y + self.by

    def contains(self, xy, pad=0):
        x, y = self.to_ref(*xy)
        x1, y1, x2, y2 = self.bounds
        return x1-pad <= x <= x2+pad and y1-pad <= y <= y2+pad

    def metres(self, a, b):
        return math.dist(a, b) / self.units


REGIONS = {n: Region(n, d) for n, d in RAW.items()}


@dataclass(frozen=True)
class Pose:
    """North-up similarity from 4096 terrain coordinates into client pixels."""
    zone: str
    scale: float
    dx: float
    dy: float
    quality: float = 1.0

    def screen(self, x, y):
        return self.dx + self.scale*x, self.dy + self.scale*y

    def world(self, x, y):
        return (x-self.dx)/self.scale, (y-self.dy)/self.scale

    def readable_face(self,hud,player,spot):
        """Keep absence checks off the player arrow and the fading map rim."""
        distance = math.dist(spot.xy,player)
        return (self.quality>=.50 and distance<=40*REGIONS[self.zone].units
                and 42*hud<=distance*self.scale<=120*hud)


@dataclass(frozen=True)
class IconObservation:
    key: str
    state: Literal["checked", "visible", "clear", "uncertain"]
    xy: tuple[float, float] | None = None


@dataclass(frozen=True)
class Reading:
    mode: str  # map, mini, map_lost, mini_lost, pairs, feeding, other, waiting, hidden, error
    stamp: float
    pose: Pose | None = None
    player: tuple[float, float] | None = None
    size: tuple[int, int] = (0, 0)
    hud: float = 1.0
    side: bool = False
    message: str = ""
    hwnd: int = 0
    offset: tuple[int, int] = (0, 0)
    heading: float | None = None  # camera view fan, independent of character facing
    board: Board | None = None
    # An omitted or uncertain key must never count as a missing face.
    icons: tuple[IconObservation, ...] = ()
    feeding: Feeding | None = None

    @property
    def zone(self):
        return self.pose.zone if self.pose else None
