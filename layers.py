"""Offline map layers. IDs and world coordinates are independent of visibility and zoom."""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import base64
import json
import logging
import math
import re

from atlas import ASSETS, REGIONS, Spot

INDEX = ASSETS / "local-layers.json"
DAILY = "cd"  # 每日刷新寶箱（候選位置）. This is a primary switch, not a picker entry.
REPEATABLE = ("gather", "kibo", "boss")
ELEMENTS = {"fire":"火", "water":"水", "wind":"風", "earth":"地", "ice":"冰",
            "thunder":"雷", "wood":"木", "light":"光", "dark":"暗", "none":"無"}
JOBS = ("元素","耕作","手工","燃火","鍛造","澆水","採礦","照料","伐木","木工")
GROUPS = {
    "puzzle": "機關與解謎", "chest": "寶箱", "gather": "採集物", "kibo": "奇波出沒",
    "collect": "收集品", "challenge": "探索挑戰", "boss": "地區首領",
    "tele": "傳送點", "facility": "設施",
}
SHORT = dict(zip(GROUPS, ("機關", "寶箱", "採集", "奇波", "收集", "挑戰", "首領", "傳送", "設施")))
GATHER = {"berry": "漿果", "herb": "藥材", "flower": "花卉", "food": "食材", "material": "建材"}
ID = re.compile(r"w:[A-Za-z0-9_.\-]{1,80}")


def load_portrait(data):
    """Accept only small, native-size thumbnails from the optional map index."""
    if not isinstance(data,str) or len(data)>36000:
        return b""
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        return b""
    header = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\0@\0\0\0@"
    return raw if raw.startswith(header) and raw.endswith(b"IEND\xaeB\x60\x82") else b""


def world_xy(x, y):
    # The public map uses an origin at the centre, north positive, extent ±4096.
    if not all(type(v) in (int, float) and -4096 <= v <= 4096 for v in (x, y)):
        raise ValueError("invalid map coordinate")
    return 2048 + x / 2, 2048 - y / 2


class Catalog:
    def __init__(self, data=None):
        self.names = {}
        self.groups = defaultdict(list)
        self.kinds = {}
        self.once = set()
        self.families = {}
        self.portraits = {}
        self.traits = {}
        self.elements = {}
        self.by_key = {n: {} for n in REGIONS}
        self.by_layer = {n: defaultdict(list) for n in REGIONS}
        if data is None:
            return
        if data["format"] != 1 or set(data["zones"]) != set(REGIONS):
            raise ValueError("unsupported map index")
        used = {row[0] for points in data["zones"].values() for row in points}
        thumbnails = data.get("portraits",{})
        if not isinstance(thumbnails,dict):
            thumbnails = {}
        if isinstance(data.get("elements"),dict):
            self.elements = {key:load_portrait(data["elements"].get(key)) for key in ELEMENTS}
        traits = data.get("traits",{})
        for code in sorted(used):
            source, name = data["kinds"][code]
            kind = "gather" if source in GATHER else source
            if (kind not in GROUPS or not isinstance(name, str) or not 1 <= len(name) <= 56
                    or not name.isprintable() or any(c in name for c in "<>&")
                    or not isinstance(code, str) or not 1 <= len(code) <= 70):
                raise ValueError("invalid layer metadata")
            if code != DAILY:
                self.groups[kind].append(code)
                if kind not in REPEATABLE:
                    self.once.add(code)
            elif kind!="chest":
                raise ValueError("invalid daily chest type")
            if kind in ("kibo","boss"):
                photo = load_portrait(thumbnails.get(code))
                if photo:
                    self.portraits[code] = photo
            if kind=="kibo" and code in traits:
                elements,jobs=traits[code]
                if not set(elements)<=ELEMENTS.keys() or not set(jobs)<=set(JOBS):
                    raise ValueError("invalid kibo filter")
                self.traits[code]=(frozenset(elements or ["none"]),frozenset(jobs))
            self.names[code] = name
            self.kinds[code] = kind
            self.families[code] = GATHER.get(source, "")
        for kind, codes in self.groups.items():
            if kind != "kibo":
                codes.sort(key=lambda c: (self.families[c], self.names[c]))
        for n, rows in data["zones"].items():
            if not 0 < len(rows) <= 40000:
                raise ValueError("invalid point count")
            for code, x, y, token in rows:
                key = "w:" + token
                if not ID.fullmatch(key) or key in self.by_key[n]:
                    raise ValueError("invalid or duplicate point ID")
                title = "每日寶箱" if code==DAILY else self.names[code]
                spot = Spot(key, *world_xy(x, y), self.kinds[code], title, code,
                            self.portraits.get(code,b""))
                self.by_key[n][key] = spot
                self.by_layer[n][code].append(spot)

    def selected(self, n, codes):
        return [spot for code in codes for spot in self.by_layer[n].get(code, ())]

    def daily(self,n):
        return self.by_layer[n].get(DAILY,[])

    def matches_kibo(self,code,element="",job=""):
        elements,jobs = self.traits.get(code,((),()))
        return (not element or element in elements) and (not job or job in jobs)

    def summary(self, codes):
        chosen = set(codes)
        labels = []
        for group in GROUPS:
            items = chosen.intersection(self.groups.get(group, ()))
            if items:
                labels.append(self.names[next(iter(items))] if len(items)==1 else SHORT[group])
        return labels


@lru_cache(maxsize=1)
def catalog():
    if INDEX.is_file():
        try:
            if INDEX.stat().st_size > 8_000_000:
                raise ValueError("oversized layer index")
            return Catalog(json.loads(INDEX.read_text("utf8")))
        except (OSError, KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError):
            logging.getLogger("eggmap").exception("Cannot load optional map layers")
    return Catalog()


def visible_markers(candidates, focus, cell):
    """Keep the active stop and suppress only markers that would overlap.

    Each item is a tuple of (point, x, y, visited). This affects drawing and
    hit testing only. All points remain eligible for routing and visits.
    """
    if len(candidates) < 2:
        return candidates
    # A marker just over a cell boundary can still cover its neighbour.
    # Search the adjacent cells too. Give unvisited points first choice.
    cells = {}
    kept = []
    for item in sorted(candidates,key=lambda row:(row[0].key!=focus,row[3])):
        _, x, y, _ = item
        i, j = math.floor(x/cell), math.floor(y/cell)
        if any(abs(x-u)<cell and abs(y-v)<cell
               for a in (i,i-1,i+1) for b in (j,j-1,j+1)
               if (a,b) in cells for u,v in (cells[a,b],)):
            continue
        cells[i,j] = x,y
        kept.append(item)
    return kept
