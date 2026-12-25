"""Round state, undo and visit decisions. No game state or item detection."""
from __future__ import annotations
from copy import deepcopy
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Iterable

from atlas import REGIONS, Reading, Spot, Target
from patrol import Patrol, MIN_RADIUS, MAX_RADIUS

DEFAULTS = dict(overlay=True, auto=True, mini=True, guide=True, toast=True, hide=False, colors=True,
                radius=16, icons=100, follow=True, zone="east", front=True, arrows=155,
                route_lines=True, edge=True, tally=True, near_limit=60,
                mode="both", patrol_radius=MAX_RADIUS, update_check=True)
MODES = {"both": "蛋＋星彩", "eggs": "只看蛋", "stars": "只看星彩"}
LOG = logging.getLogger("eggmap")


def blank():
    return {"round": 1, "checked": [], "extra": [], "next": 1,
            "swept": [], "patrol_round": 1}


def clean_zone(n, obj):
    if not isinstance(obj, dict):
        raise ValueError("zone state")
    state = blank()
    if isinstance(obj.get("swept"), list):
        state["swept"] = obj["swept"]
    if type(obj.get("patrol_round")) is int:
        state["patrol_round"] = max(1, obj["patrol_round"])
    if obj.get("undo_scope") in ("eggs", "stars", "both"):
        state["undo_scope"] = obj["undo_scope"]
        if isinstance(obj.get("after_edit"), list):
            state["after_edit"] = obj["after_edit"]
    state["round"] = max(1, int(obj.get("round", 1)))
    state["next"] = max(1, int(obj.get("next", 1)))
    valid = {p.key for p in REGIONS[n].base}
    for k, x, y in obj.get("extra", []):
        if not isinstance(k, str) or not k.startswith("P") or not k[1:].isdigit():
            continue
        if k in valid or not REGIONS[n].contains((float(x),float(y))):
            continue
        valid.add(k)
        state["extra"].append([k, float(x), float(y)])
        state["next"] = max(state["next"], int(k[1:])+1)
    state["checked"] = sorted(set(obj.get("checked", [])) & valid)
    return state


class Book:
    def __init__(self, root: Path | None = None):
        self.root = root
        self.settings = dict(DEFAULTS)
        self.zones = {n: blank() for n in REGIONS}
        self.history = {n: [] for n in REGIONS}
        self.hold = {n: set() for n in REGIONS}
        self.warning = ""
        self.previous = None
        self.last_player = {}
        self.route = None
        self.patrol = {n: Patrol(n) for n in REGIONS}
        self.dirty = False
        self.last_write = 0.
        self._load()
        for n, path in self.patrol.items():
            path.restore(self.zones[n]["swept"])
            self.zones[n]["swept"] = path.saved

    def _load(self):
        if self.root is None:
            return
        for fname in ("progress.json", "previous.json"):
            path = self.root / fname
            if not path.exists():
                continue
            try:
                obj = json.loads(path.read_text(encoding="utf8"))
                if obj.get("format") != 1:
                    raise ValueError("unknown format")
                zones = {n:clean_zone(n, obj["zones"][n]) for n in REGIONS}
                history = {n:[clean_zone(n, x) for x in obj.get("history", {}).get(n, [])[-30:]]
                           for n in REGIONS}
                for k, v in obj.get("settings", {}).items():
                    if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                        self.settings[k] = v
                self.settings["radius"] = min(40, max(5, self.settings["radius"]))
                self.settings["icons"] = min(150, max(65, self.settings["icons"]))
                self.settings["arrows"] = min(210, max(100, self.settings["arrows"]))
                self.settings["near_limit"] = min(150, max(0, self.settings["near_limit"]))
                radius = self.settings["patrol_radius"]
                # Upgrade the old default once. An explicit 30 m choice made
                # on a new version must also survive subsequent restarts.
                if "patrol_radius_version" not in obj and radius == 30:
                    radius = DEFAULTS["patrol_radius"]
                    self.dirty = True
                self.settings["patrol_radius"] = min(MAX_RADIUS, max(MIN_RADIUS, radius))
                if self.settings["mode"] not in MODES:
                    self.settings["mode"] = "both"
                if self.settings["zone"] not in REGIONS:
                    self.settings["zone"] = DEFAULTS["zone"]
                self.zones, self.history = zones, history
                for n in REGIONS:
                    self.hold[n] = {str(k) for k in obj.get("hold",{}).get(n, [])}
                if fname == "previous.json":
                    self.warning = "已從備份恢復進度"
                return
            except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
                LOG.exception("Bad progress file")
                self.warning = "進度檔讀取失敗，請保留原檔"
                try:
                    os.replace(path, self.root/(path.stem+".invalid.json"))
                except OSError:
                    pass

    def flush(self):
        if self.dirty and time.monotonic() - self.last_write >= 1.:
            self.save()

    def save(self):
        self.last_write = time.monotonic()
        self.dirty = False
        if self.root is None:
            return True
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            dst = self.root/"progress.json"
            tmp = self.root/"progress.new"
            data = dict(format=1, patrol_radius_version=2, settings=self.settings, zones=self.zones, history=self.history,
                        hold={z:sorted(s) for z,s in self.hold.items()})
            with tmp.open("w",encoding="utf-8") as f:
                json.dump(data,f,ensure_ascii=False,separators=(",",":"),allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            if dst.exists():
                os.replace(dst, self.root/"previous.json")
            os.replace(tmp,dst)
            self.warning = ""
            return True
        except OSError:
            LOG.exception("Cannot save")
            self.dirty = True
            self.warning = "無法寫入進度，本次變動尚未儲存"
            return False

    def set(self, name, value):
        if name == "mode" and value not in MODES:
            return
        if name == "patrol_radius":
            value = min(MAX_RADIUS, max(MIN_RADIUS, int(value)))
        if name not in DEFAULTS or self.settings[name] == value:
            return
        self.settings[name] = value
        if name in ("auto", "radius", "colors", "mode", "patrol_radius"):
            self.previous = None
        if name == "mode":
            self.route = None
            for path in self.patrol.values():
                path.direction = None
        self.save()

    @property
    def show_eggs(self):
        return self.settings["mode"] != "stars"

    @property
    def show_stars(self):
        return self.settings["mode"] != "eggs"

    def guiding_stars(self, n):
        return self.show_stars and (not self.show_eggs or not self.pending(n))

    def star_aim(self, n, player):
        if self.guiding_stars(n):
            return self.patrol[n].aim(player, self.settings["patrol_radius"])
        return None

    def spots(self, n, all_types=False):
        points = REGIONS[n].base
        if not all_types and not self.settings["colors"]:
            points = [p for p in points if not p.special]
        return points + [Spot(k,x,y,"custom") for k,x,y in self.zones[n]["extra"]]

    def count(self, n):
        points = self.spots(n)
        marks = self.zones[n]["checked"]
        return sum(p.key in marks for p in points), len(points)

    def pending(self,n):
        seen=set(self.zones[n]["checked"])
        return [p for p in self.spots(n) if p.key not in seen]

    def target(self, reading):
        """Use the active itinerary. Without a route, preview the closest point."""
        if not reading or not reading.player or not reading.pose:
            return None
        n=reading.zone
        x,y=reading.player
        options=self.pending(n) if self.show_eggs else []
        if options:
            p=self.route.target if self.route and self.route.zone==n else None
            if p not in options:
                p=min(options,key=lambda a:(a.x-x)**2+(a.y-y)**2)
        else:
            p=self.star_aim(n, reading.player)
            if p is None:
                return None
        dist=math.hypot(p.x-x,p.y-y)
        angle=math.atan2(p.y-y,p.x-x)
        return Target(p.key,p.kind,round(angle,3),round(dist/REGIONS[n].units),
                      reading.mode=="mini" and dist*reading.pose.scale <= 160*reading.hud)

    def _before(self, n, scope="eggs"):
        entry = deepcopy(self.zones[n])
        entry["undo_scope"] = scope
        if scope == "eggs":
            entry["swept"] = []
        self.history[n] = (self.history[n] + [entry])[-30:]

    def _check(self, n, keys: Iterable[str]):
        keys = set(keys)
        old = set(self.zones[n]["checked"])
        if keys <= old:
            return False
        self._before(n)
        self.zones[n]["checked"] = sorted(keys|old)
        self.hold[n].difference_update(keys)
        self.save()
        return True

    def toggle(self, n, key):
        marks = self.zones[n]["checked"]
        if not any(p.key == key for p in self.spots(n, True)):
            return None
        if key not in marks:
            return self._check(n, [key])
        self._before(n)
        marks.remove(key)
        self.hold[n].add(key)
        self.save()
        return False

    def add(self, n, xy):
        zone = REGIONS[n]
        if not zone.contains(xy) or not all(math.isfinite(q) for q in xy):
            return ""
        if any(zone.metres(p.xy,xy)<3 for p in self.spots(n,True)):
            return ""
        self._before(n)
        state = self.zones[n]
        k = f"P{state['next']:02d}"
        state["next"] += 1
        state["extra"].append([k,round(float(xy[0]),3),round(float(xy[1]),3)])
        self.save()
        return k

    def remove(self, n, key):
        state = self.zones[n]
        extra = [p for p in state["extra"] if p[0] != key]
        if len(extra) == len(state["extra"]):
            return
        self._before(n)
        state["extra"] = extra
        if key in state["checked"]:
            state["checked"].remove(key)
        self.hold[n].discard(key)
        self.save()

    def edit_patrol(self, n, index, value):
        path = self.patrol[n]
        if not self.show_stars or not 0 <= index < len(path.mask):
            return False
        if not path.edit(index, self.settings["patrol_radius"], value, self.last_player.get(n)):
            return False
        self._before(n, "stars")
        self.history[n][-1]["after_edit"] = path.saved
        self.zones[n]["swept"] = path.saved
        self.previous = None
        self.save()
        return True

    def reset(self, n):
        self._before(n, self.settings["mode"])
        state = self.zones[n]
        if self.show_eggs:
            state["checked"] = []
            state["round"] += 1
            self.hold[n] = self._near_current(n)
        if self.show_stars:
            self.patrol[n].restore([], self.last_player.get(n))
            state["swept"] = []
            state["patrol_round"] += 1
        self.previous = None
        self.save()

    def _near_current(self, n):
        loc = self.last_player.get(n)
        return set() if not loc else {p.key for p in self.spots(n,True)
                                       if REGIONS[n].metres(p.xy,loc)<=self.settings["radius"]+3}

    def undo(self, n):
        mode = self.settings["mode"]
        items = self.history[n]
        for i in range(len(items)-1, -1, -1):
            scope = items[i].get("undo_scope", "eggs")
            if mode == "both" or scope in (mode, "both"):
                break
        else:
            return False
        entry = items[i]
        if scope == "both" and mode != "both":
            entry["undo_scope"] = "stars" if mode == "eggs" else "eggs"
        else:
            items.pop(i)
        state = self.zones[n]
        if self.show_eggs and scope != "stars":
            old = set(state["checked"])
            for k in ("checked", "next", "round", "extra"):
                state[k] = deepcopy(entry[k])
            current = set(state["checked"])
            self.hold[n] = ((old-current) | self._near_current(n)) - current
        if self.show_stars and scope != "eggs":
            self.patrol[n].restore(entry["swept"], self.last_player.get(n), entry.get("after_edit"))
            state["swept"] = self.patrol[n].saved
            state["patrol_round"] = entry["patrol_round"]
        self.previous = None
        self.save()
        return True

    def ingest(self, reading: Reading):
        """Use consecutive visually confirmed positions. Never connect gaps or teleports."""
        p = reading.player
        n = reading.zone
        if (not p or n not in REGIONS or reading.mode not in ("mini","map") or
                not reading.pose.quality >= .35 or not all(map(math.isfinite,p))):
            self.previous = None
            return []
        self.last_player[n] = p
        prev = self.previous
        self.previous = reading if self.settings["auto"] else None
        if (not self.settings["auto"] or not prev or prev.zone != n or prev.mode != reading.mode
                or prev.size!=reading.size or abs(prev.hud-reading.hud)>.025*reading.hud):
            return []
        dt = reading.stamp-prev.stamp
        zone = REGIONS[n]
        dist = zone.metres(p,prev.player)
        if not .008 < dt <= .65 or dist > min(35, 5+90*dt):
            return []
        if self.show_stars:
            path = self.patrol[n]
            if path.sweep(prev.player, p, self.settings["patrol_radius"]):
                self.zones[n]["swept"] = path.saved
                self.dirty = True
                self.flush()
        if not self.show_eggs:
            return []
        radius = self.settings["radius"]
        checked = self.zones[n]["checked"]
        visited = []
        released = False
        for spot in self.spots(n):
            if spot.key in checked:
                continue
            here = zone.metres(p,spot.xy)
            before = zone.metres(prev.player,spot.xy)
            if spot.key in self.hold[n]:
                if min(here,before)>radius+4:
                    self.hold[n].discard(spot.key)
                    released = True
                continue
            if here <= radius or before <= radius:
                visited.append(spot.key)
            elif dist > .1 and dist < 22 and dt <= .32 and reading.mode == "mini":
                # A brief fast flight can cross between two adjacent samples.
                ax,ay = prev.player
                dx,dy = p[0]-ax,p[1]-ay
                t = ((spot.x-ax)*dx+(spot.y-ay)*dy)/(dx*dx+dy*dy)
                if 0 < t < 1 and zone.metres((ax+dx*t,ay+dy*t),spot.xy) <= radius:
                    visited.append(spot.key)
        if visited:
            self._check(n, visited)
        elif released:
            self.save()
        return visited
