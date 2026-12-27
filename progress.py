"""Round state, undo and visit decisions. No game state or item detection."""
from __future__ import annotations
from copy import deepcopy
from functools import cached_property
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Iterable

from atlas import REGIONS, Reading, Spot, Target, TENT_LAYERS, FACE_LAYERS, ICON_LAYERS
from kibo_patrol import load_plan
from layers import DAILY, ID, SHORT, catalog
from patrol import Patrol, MIN_RADIUS, MAX_RADIUS

DEFAULTS = dict(overlay=True, mini=True, guide=True, toast=True, hide=False, colors=True,
                radius=16, icons=100, zone="east", front=True, arrows=155,
                route_lines=True, edge=True, tally=True, near_limit=60, pairs=True, feeding=True,
                mode="both", patrol_radius=MAX_RADIUS, kibo_route=True,
                update_check=True, layers=[], return_mode="both")
# Keep the original three saved names. The fourth, "points", always excludes
# this whole set, even if previous choices survive in the preference file.
PRIMARY = {
    "eggs": frozenset(("eggs",)), "stars": frozenset(("stars",)),
    "both": frozenset(("eggs","stars")), "daily": frozenset(("daily",)),
    "egg_daily": frozenset(("eggs","daily")), "star_daily": frozenset(("stars","daily")),
    "all": frozenset(("eggs","stars","daily")),
}
MODES = {"both":"蛋點和星彩", "eggs":"蛋點", "stars":"星彩", "daily":"每日寶箱",
         "egg_daily":"蛋點和寶箱", "star_daily":"星彩和寶箱", "all":"三項"}
MODE_FOR = {choices:name for name,choices in PRIMARY.items()}
UNDO_LIMIT = 30  # Per region and per group (primary / other exploration).
LOCK_METRES = 1000
PARAMETERS = ("radius","patrol_radius","icons","arrows","near_limit")
LOG = logging.getLogger("eggmap")


def blank():
    return {"round": 1, "checked": [], "extra": [], "next": 1,
            "swept": [], "patrol_round": 1}


def clean_survey(obj):
    state = {"swept": [], "patrol_round": 1}
    if isinstance(obj.get("swept"), list):
        state["swept"] = obj["swept"]
    if type(obj.get("patrol_round")) is int:
        state["patrol_round"] = max(1, obj["patrol_round"])
    for key in ("plan_id", "scanned", "after_scan"):
        if isinstance(obj.get(key), str):
            state[key] = obj[key]
    return state


def clean_zone(n, obj):
    if not isinstance(obj, dict):
        raise ValueError("zone state")
    state = blank()
    state.update(clean_survey(obj))
    if isinstance(obj.get("surveys"), dict):
        state["surveys"] = {k: clean_survey(v) for k, v in obj["surveys"].items()
                            if isinstance(v, dict) and len(k) == 20}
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
    state["checked"] = sorted({k for k in obj.get("checked", []) if isinstance(k, str)
                               and (k in valid or ID.fullmatch(k))})
    return state


def clean_history(n, entry, index):
    if entry.get("undo_scope") != "points":
        return clean_zone(n, entry)
    # Keep only the point IDs changed by a visit or reset. A full snapshot
    # for every automatic check would grow rapidly on dense gathering maps.
    result = {"undo_scope": "points"}
    for field in ("restore", "clear"):
        result[field] = [k for k in entry.get(field, ()) if isinstance(k, str)
                         and (ID.fullmatch(k) or k[:1] in ("A","B","P") and k[1:].isdigit())
                         and not ((p := index.by_key[n].get(k)) and p.layer in index.once)]
    if "round" in entry:
        result["round"] = max(1,int(entry["round"]))
    if "swept" in entry and isinstance(entry["swept"],list):
        result.update(clean_survey(entry))
    # Older saves share the "points" scope for both groups. The quota is
    # independent of undo visibility, which still follows the selected IDs.
    if type(entry.get("other")) is bool:
        result["other"] = entry["other"]
    elif "round" not in result and "swept" not in result:
        keys = result["clear"] + result["restore"]
        result["other"] = bool(keys) and all(
            (p := index.by_key[n].get(k)) is not None and p.layer != DAILY for k in keys)
    return result


class Book:
    def __init__(self, root: Path | None = None, index=None):
        self.root = root
        self.catalog = catalog() if index is None else index
        self.settings = deepcopy(DEFAULTS)
        self._selected = {}
        self.zones = {n: blank() for n in REGIONS}
        self.history = {n: [] for n in REGIONS}
        self.hold = {n: set() for n in REGIONS}
        self.warning = ""
        self.running = True
        self.confirm_key = "O"  # Current HUD binding, never stored in progress.
        self.locked = None
        self.lock_zone = None
        self._icon_runs = {}
        self._icon_hold = {n:set() for n in REGIONS}
        self.stable = False
        self.previous = None
        self.last_player = {}
        self.route = None
        self.dirty = False
        self.last_write = 0.
        self._load()

    @cached_property
    def patrol(self):
        # Profiles that open straight into other exploration need no patrol
        # geometry or coverage mask. Keep their saved intervals untouched.
        paths = {n: Patrol(n, self.star_plan(n)) for n in REGIONS}
        for n, path in paths.items():
            data = self._survey(n, path.plan_id)
            path.restore(data["swept"], scanned=data.get("scanned"))
            data.update(path.snapshot())
        return paths

    def star_plan(self, n):
        return load_plan(n, self.catalog) if self.settings["kibo_route"] else None

    def _survey(self, n, key):
        # Original intervals are meaningful only on the traced map. Keep
        # them in place, including when a new map version changes the loop.
        if not key:
            return self.zones[n]
        surveys = self.zones[n].setdefault("surveys", {})
        return surveys.setdefault(key, {"swept": [], "patrol_round": 1})

    def star_data(self, n):
        return self._survey(n, self.patrol[n].plan_id)

    def _star_snapshot(self, n):
        data = clean_survey(self.star_data(n))
        if self.patrol[n].plan_id:
            data["plan_id"] = self.patrol[n].plan_id
        return data

    def _matches_patrol(self, n, entry):
        return (self.show_stars and "swept" in entry and
                entry.get("plan_id", "") == self.patrol[n].plan_id)

    def _restore_patrol(self, n, entry):
        path = self.patrol[n]
        path.restore(entry["swept"], self.last_player.get(n), entry.get("after_edit"),
                     entry.get("scanned"), entry.get("after_scan"))
        self.star_data(n).update(path.snapshot(), patrol_round=entry["patrol_round"])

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
                history = {n:[clean_history(n, x, self.catalog)
                              for x in obj.get("history", {}).get(n, [])[-2*UNDO_LIMIT:]]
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
                self._migrate_selection()
                if self.settings["zone"] not in REGIONS:
                    self.settings["zone"] = DEFAULTS["zone"]
                self.zones, self.history = zones, history
                for n in REGIONS:
                    self.hold[n] = {str(k) for k in obj.get("hold",{}).get(n, [])
                                    if not self.one_time(n, str(k))}
                    holds = obj.get("icon_hold")
                    held = holds.get(n) if isinstance(holds,dict) else None
                    if not isinstance(held,list):
                        held = []
                    self._icon_hold[n] = {key for key in held if isinstance(key,str) and
                                          (spot:=self.catalog.by_key[n].get(key)) and spot.layer in ICON_LAYERS}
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
                        hold={z:sorted(s) for z,s in self.hold.items()},
                        icon_hold={z:sorted(s) for z,s in self._icon_hold.items() if s})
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

    def set_running(self, running):
        # Pausing is session-only. Resume with two fresh position samples.
        self.running = running
        self.previous = self.route = None
        self._icon_runs.clear()
        self.stable = False

    def restore_parameters(self):
        if any(self.settings[k]!=DEFAULTS[k] for k in PARAMETERS):
            self.settings.update({k:DEFAULTS[k] for k in PARAMETERS})
            self.previous = None
            self.save()

    def set(self, name, value):
        if name == "mode":
            if value in MODES:
                self._activate(self._primary_mode(value), self.settings["layers"])
            return
        if name == "layers":
            self.select_layers(value)
            return
        if name == "patrol_radius":
            value = min(MAX_RADIUS, max(MIN_RADIUS, int(value)))
        if name not in DEFAULTS or self.settings[name] == value:
            return
        self.settings[name] = value
        if name == "kibo_route":
            self.__dict__.pop("patrol", None)
            if self.show_stars:
                self.previous = None
        if name in ("radius", "colors", "patrol_radius"):
            self.previous = None
        if name == "colors":
            if self.locked and self.locked not in self.spots(self.lock_zone):
                self.unlock()
            self.route = None
        self.save()

    def valid_layers(self, codes):
        # Older profiles had one "all regional bosses" choice.
        valid = {k for k in codes if isinstance(k,str) and k in self.catalog.names and k!=DAILY}
        if "bs" in codes and "bs" not in self.catalog.names:
            valid.update(self.catalog.groups.get("boss",()))
        return sorted(valid)

    def _primary_mode(self, mode):
        choices = PRIMARY.get(mode,PRIMARY["both"])
        if DAILY not in self.catalog.names:
            choices = choices - {"daily"}
        return MODE_FOR.get(choices,"both")

    def _migrate_selection(self):
        opts = self.settings
        codes = opts["layers"]
        opts["layers"] = self.valid_layers(codes)
        opts["return_mode"] = self._primary_mode(opts["return_mode"])
        if opts["mode"] == "points":
            if DAILY in codes and DAILY in self.catalog.names:
                if not opts["layers"]:
                    opts["mode"] = "daily"
                else:
                    # Keep other selected classes active until the user exits.
                    opts["return_mode"] = MODE_FOR[PRIMARY[opts["return_mode"]] | {"daily"}]
            elif not opts["layers"]:
                opts["mode"] = opts["return_mode"]
        else:
            opts["mode"] = self._primary_mode(opts["mode"])

    def toggled_mode(self, key):
        mode = self.settings["mode"]
        if self.has_layers or key not in PRIMARY["all"]:
            return mode
        return self._primary_mode(MODE_FOR.get(PRIMARY[mode] ^ {key},mode))

    def select_layers(self, codes):
        """Other exploration is mutually exclusive with all primary switches."""
        codes = self.valid_layers(codes)
        if not codes:
            return False
        self._activate("points", codes)
        return True

    def _activate(self, mode, codes):
        if (self.settings["mode"], self.settings["layers"]) == (mode, codes):
            return
        if not self.has_layers:
            self.settings["return_mode"] = self.settings["mode"]
        self.settings.update(mode=mode, layers=codes)
        self.unlock()
        self.previous = None
        self.route = None
        self._selected.clear()
        if self.show_stars:
            for path in self.patrol.values():
                path.direction = None
        self.save()

    @property
    def show_eggs(self):
        return "eggs" in PRIMARY.get(self.settings["mode"],())

    @property
    def show_stars(self):
        return "stars" in PRIMARY.get(self.settings["mode"],())

    @property
    def show_daily(self):
        return "daily" in PRIMARY.get(self.settings["mode"],())

    @property
    def has_layers(self):
        return self.settings["mode"] == "points"

    @property
    def show_points(self):
        return self.show_eggs or self.show_daily or self.has_layers

    @property
    def uses_index(self):
        return self.show_daily or self.has_layers

    @property
    def point_label(self):
        if not self.has_layers:
            return "寶箱" if self.show_daily and not self.show_eggs else "蛋點"
        kinds = {self.catalog.kinds[code] for code in self.settings["layers"]}
        return "探索" if len(kinds)>1 else SHORT[next(iter(kinds))]

    def label_for(self, n, key):
        spot = self.catalog.by_key[n].get(key)
        return spot.label if spot else key

    def one_time(self, n, key):
        spot = self.catalog.by_key[n].get(key)
        return spot is not None and spot.layer in self.catalog.once

    @property
    def has_manual(self):
        return self.has_layers and not self.catalog.once.isdisjoint(self.settings["layers"])

    @property
    def resettable(self):
        return not self.has_layers or any(k not in self.catalog.once for k in self.settings["layers"])

    def locked_in_layer(self, n, code):
        if code not in self.catalog.once:
            return set()
        return set(self.zones[n]["checked"]).intersection(
            p.key for p in self.catalog.by_layer[n].get(code, ()))

    def reset_layer(self, n, code, confirmed):
        """Clear only the IDs shown in this region's explicit confirmation."""
        keys = self.locked_in_layer(n, code).intersection(confirmed)
        if not keys:
            return False
        state = self.zones[n]
        state["checked"] = sorted(set(state["checked"]) - keys)
        if code in ICON_LAYERS:
            # A deliberate reset must survive standing next to the same icon,
            # including when it is not selected or the app is restarted.
            pos = self.last_player.get(n)
            for key in keys:
                self._icon_runs.pop(key,None)
                if pos and REGIONS[n].metres(pos,self.catalog.by_key[n][key].xy)<=80:
                    self._icon_hold[n].add(key)
        if self.has_layers and code in self.settings["layers"]:
            self.previous = self.route = None
            self.stable = False
        self.save()
        return True

    def guiding_stars(self, n):
        return self.show_stars and (not self.show_points or not self.pending(n))

    def star_aim(self, n, player):
        if self.running and self.guiding_stars(n):
            return self.patrol[n].aim(player, self.settings["patrol_radius"])
        return None

    def egg_spots(self, n, all_types=False):
        points = REGIONS[n].base
        if not all_types and not self.settings["colors"]:
            points = [p for p in points if not p.special]
        return points + [Spot(k,x,y,"custom") for k,x,y in self.zones[n]["extra"]]

    def spots(self, n, all_types=False):
        if not self.has_layers:
            if self.show_daily:
                eggs = self.egg_spots(n,all_types) if self.show_eggs else []
                return eggs + self.catalog.daily(n)
            return self.egg_spots(n, all_types)
        if n not in self._selected:
            self._selected[n] = self.catalog.selected(n, self.settings["layers"])
        return self._selected[n]

    def count(self, n):
        points = self.spots(n)
        marks = set(self.zones[n]["checked"])
        return sum(p.key in marks for p in points), len(points)

    def daily_count(self,n):
        marks=set(self.zones[n]["checked"])
        points=self.catalog.daily(n)
        return sum(p.key in marks for p in points),len(points)

    def pending(self,n):
        seen=set(self.zones[n]["checked"])
        return [p for p in self.spots(n) if p.key not in seen]

    def unlock(self):
        self.locked = self.lock_zone = None

    def _lock_station(self, n, p):
        # Called only after two consistent fixes. An optimizer result or a
        # nearby marker must never redirect a pending manual confirmation.
        zone = REGIONS[n]
        if self.lock_zone == n and zone.metres(p,self.locked.xy) <= LOCK_METRES + 1e-8:
            return
        self.unlock()
        pending = self.pending(n)
        if not pending:
            return
        distance = lambda s: zone.metres(p,s.xy)
        next_stop = None
        if self.route and self.route.zone==n:
            # A single flight can complete several automatic stops in the
            # current itinerary. Respect the order of the remaining stops.
            remaining = {s.key for s in pending}
            next_stop = next((s for s in self.route.stops if s.key in remaining),None)
        if next_stop is None or distance(next_stop) > LOCK_METRES + 1e-8:
            next_stop = min(pending,key=distance)
        if next_stop.layer in self.catalog.once and distance(next_stop) <= LOCK_METRES + 1e-8:
            self.lock_zone, self.locked = n, next_stop

    def confirmable(self, reading):
        """Only a fresh, stable fix on the locked station's map can confirm it."""
        if (not self.running or not self.stable or
                not self.locked or not reading or reading is not self.previous or
                self.lock_zone != reading.zone or self.locked.layer not in self.catalog.once):
            return None
        if REGIONS[reading.zone].metres(reading.player,self.locked.xy) <= LOCK_METRES + 1e-8:
            return self.locked
        return None

    def manual_prompt(self, reading):
        spot = self.confirmable(reading)
        if spot:
            run = self._icon_runs.get(spot.key)
            if run and run[0] is reading:
                what = "帳篷綠勾" if spot.layer in TENT_LAYERS else "圖示消失"
                return f"正在確認{what}　·　也可按 {self.confirm_key}"
            if spot.layer in FACE_LAYERS and reading.mode=="mini":
                if spot.key in self._icon_hold[reading.zone]:
                    return f"剛重置　·　已解請按 {self.confirm_key}"
                if any(m.key==spot.key and m.state=="uncertain" for m in reading.icons):
                    return f"圖示不清　·　已解請按 {self.confirm_key}"
            return f"完成請按 {self.confirm_key}　·　{spot.label}"
        return ""

    def _confirmed_icons(self, reading, prev):
        """Accumulate evidence independently of navigation and the active layers."""
        previous,self._icon_runs = self._icon_runs,{}
        n = reading.zone
        zone,points = REGIONS[n],self.catalog.by_key[n]
        pose,hud = reading.pose,reading.hud
        held = self._icon_hold[n]
        if held:
            away = {k for k in held if zone.metres(reading.player,points[k].xy)>80}
            if away:
                held.difference_update(away)
                self.dirty = True
                self.flush()
        if (reading.mode!="mini" or not reading.icons or not .28<=hud<=3
                or not pose.quality>=.45 or not pose.scale>0):
            return []
        if (prev.hwnd!=reading.hwnd or reading.stamp-prev.stamp>.35 or
                abs(prev.pose.scale-pose.scale)>.05*pose.scale):
            previous = {}
        done = []
        ignore = held.union(self.zones[n]["checked"])
        for mark in reading.icons:
            key = mark.key
            spot = points.get(key)
            if key in ignore or not spot or spot.layer not in self.catalog.once:
                continue
            # Count at most once per ID per frame. Distinct IDs may share one
            # checked tent, but every ID needs its own evidence at its position.
            ignore.add(key)
            if spot.layer in TENT_LAYERS:
                if (mark.state!="checked" or not mark.xy or not all(map(math.isfinite,mark.xy)) or
                        math.dist(mark.xy,spot.xy)*pose.scale>18*hud or
                        math.dist(spot.xy,reading.player)*pose.scale>146*hud):
                    continue
                need,delay = 3,.18
            elif spot.layer in FACE_LAYERS:
                if mark.state!="clear" or not pose.readable_face(hud,reading.player,spot):
                    continue
                need,delay = 6,.60
            else:
                continue
            first,count = reading.stamp,1
            last = previous.get(key)
            if (last and last[0] is prev and
                    (not mark.xy or (last[3] and zone.metres(mark.xy,last[3])<=3))):
                first,count = last[1],last[2]+1
            if count>=need and reading.stamp-first>=delay-1e-8:
                done.append(key)
            else:
                self._icon_runs[key] = reading,first,count,mark.xy
        return done

    def confirm_manual(self, reading):
        spot = self.confirmable(reading)
        if spot and self._check(reading.zone,[spot.key]):
            return spot
        return None

    def target(self, reading):
        """Use the active itinerary. Without a route, preview the closest point."""
        if not self.running or not reading or not reading.player or not reading.pose:
            return None
        n=reading.zone
        x,y=reading.player
        options=self.pending(n) if self.show_points else []
        if options:
            p=self.route.target if self.route and self.route.zone==n else None
            if self.lock_zone==n:
                p=self.locked
            if p not in options:
                p=min(options,key=lambda a:(a.x-x)**2+(a.y-y)**2)
        elif self.show_stars:
            p=self.star_aim(n, reading.player)
            if p is None:
                return None
        else:
            return None
        dist=math.hypot(p.x-x,p.y-y)
        angle=math.atan2(p.y-y,p.x-x)
        return Target(p.key,p.icon_kind,round(angle,3),round(dist/REGIONS[n].units),
                        reading.mode=="mini" and dist*reading.pose.scale <= 160*reading.hud, p.title, p.portrait)

    def _remember(self, n, entry):
        # Visiting a dense gathering layer must not evict egg/patrol undo.
        items = self.history[n]
        other = entry.get("other", False)
        items.append(entry)
        matching = [i for i, item in enumerate(items) if item.get("other", False) == other]
        if len(matching) > UNDO_LIMIT:
            items.pop(matching[0])

    def _before(self, n, scope="eggs"):
        entry = {k:deepcopy(self.zones[n][k]) for k in ("round", "next", "extra")}
        entry["checked"] = [k for k in self.zones[n]["checked"] if not k.startswith("w:")]
        entry["undo_scope"] = scope
        if scope != "eggs":
            entry.update(self._star_snapshot(n))
        self._remember(n, entry)

    def _point_change(self, n, clear=(), restore=(), reset=False):
        if not clear and not restore and not (reset and (self.show_eggs or self.show_stars)):
            return
        entry = dict(undo_scope="points", other=self.has_layers,
                     clear=sorted(clear), restore=sorted(restore))
        if reset and self.show_eggs:
            entry["round"] = self.zones[n]["round"]
        if reset and self.show_stars:
            entry.update(self._star_snapshot(n))
        self._remember(n, entry)

    def _check(self, n, keys: Iterable[str]):
        keys = set(keys)
        old = set(self.zones[n]["checked"])
        if keys <= old:
            return False
        reversible = {k for k in keys-old if not self.one_time(n,k)}
        if reversible:
            if self.uses_index:
                self._point_change(n, clear=reversible)
            else:
                self._before(n)
        self.zones[n]["checked"] = sorted(keys|old)
        if self.lock_zone==n and self.locked.key in keys:
            self.unlock()
        self.hold[n].difference_update(keys)
        self._icon_hold[n].difference_update(keys)
        self.save()
        return True

    def toggle(self, n, key):
        marks = self.zones[n]["checked"]
        if not any(p.key == key for p in self.spots(n, True)):
            return None
        if key not in marks:
            return self._check(n, [key])
        if self.one_time(n, key):
            return None
        if self.uses_index:
            self._point_change(n, restore=[key])
        else:
            self._before(n)
        marks.remove(key)
        self.hold[n].add(key)
        self.save()
        return False

    def add(self, n, xy):
        if not self.show_eggs:
            return ""
        zone = REGIONS[n]
        if not zone.contains(xy) or not all(math.isfinite(q) for q in xy):
            return ""
        if any(zone.metres(p.xy,xy)<3 for p in self.egg_spots(n,True)):
            return ""
        self._before(n)
        state = self.zones[n]
        k = f"P{state['next']:02d}"
        state["next"] += 1
        state["extra"].append([k,round(float(xy[0]),3),round(float(xy[1]),3)])
        self.save()
        return k

    def remove(self, n, key):
        if not self.show_eggs:
            return
        state = self.zones[n]
        extra = [p for p in state["extra"] if p[0] != key]
        if len(extra) == len(state["extra"]):
            return
        self._before(n)
        state["extra"] = extra
        if self.lock_zone==n and self.locked.key==key:
            self.unlock()
        if key in state["checked"]:
            state["checked"].remove(key)
        self.hold[n].discard(key)
        self.save()

    def edit_patrol(self, n, index, value):
        if not self.show_stars:
            return False
        path = self.patrol[n]
        if not 0 <= index < len(path.mask):
            return False
        if not path.edit(index, self.settings["patrol_radius"], value, self.last_player.get(n)):
            return False
        self._before(n, "stars")
        self.history[n][-1]["after_edit"] = path.saved
        if path.contacts:
            self.history[n][-1]["after_scan"] = path.contacts.encode()
        self.star_data(n).update(path.snapshot())
        self.previous = None
        self.save()
        return True

    def reset(self, n):
        if not self.resettable:
            return
        state = self.zones[n]
        if self.uses_index:
            visible = {p.key for p in self.spots(n,True) if p.layer not in self.catalog.once}
            marks = set(state["checked"])
            self._point_change(n, restore=marks & visible, reset=True)
            state["checked"] = sorted(marks - visible)
            self.hold[n].difference_update(visible)
        else:
            self._before(n, self.settings["mode"])
            if self.show_eggs:
                state["checked"] = [k for k in state["checked"] if k.startswith("w:")]
                self.hold[n] = {k for k in self.hold[n] if k.startswith("w:")}
        if self.show_eggs:
            state["round"] += 1
        if self.show_points:
            # A new hunt can start on the same spawn. Only a round reset
            # allows this; manual corrections still wait for the player to leave.
            self.hold[n].update(self._near_current(n, exclude_kinds=("kibo", "boss")))
        if self.show_stars:
            self.patrol[n].restore([], self.last_player.get(n))
            data = self.star_data(n)
            data.update(self.patrol[n].snapshot())
            data["patrol_round"] += 1
        self.previous = None
        self.save()

    def _near_current(self, n, *, exclude_kinds=()):
        loc = self.last_player.get(n)
        if not loc:
            return set()
        return {p.key for p in self.spots(n,True) if p.kind not in exclude_kinds
                and p.layer not in self.catalog.once
                and REGIONS[n].metres(p.xy,loc)<=self.settings["radius"]+3}

    def _undo_index(self, n):
        items = self.history[n]
        visible = None
        for i in range(len(items)-1, -1, -1):
            scope = items[i].get("undo_scope", "eggs")
            if scope == "points":
                if (self._matches_patrol(n, items[i]) or
                        (self.show_eggs and "round" in items[i])):
                    return i
                if not self.show_points:
                    continue
                if visible is None:
                    visible = {p.key for p in self.spots(n, True) if p.layer not in self.catalog.once}
                if any(k in visible for k in items[i]["clear"] + items[i]["restore"]):
                    return i
            elif ((scope in ("stars","both") and self._matches_patrol(n, items[i])) or
                  (self.show_eggs and scope in ("eggs","both"))):
                return i
        return None

    def can_undo(self, n):
        return self._undo_index(n) is not None

    def _undo_points(self, n, index):
        state = self.zones[n]
        entry = self.history[n][index]
        visible = {p.key for p in self.spots(n,True) if p.layer not in self.catalog.once} if self.show_points else set()
        clear = visible.intersection(entry["clear"])
        restore = visible.intersection(entry["restore"])
        state["checked"] = sorted((set(state["checked"]) - clear) | restore)
        self.hold[n].difference_update(restore)
        self.hold[n].update(self._near_current(n) & clear)
        for key in ("clear","restore"):
            entry[key] = [k for k in entry[key] if k not in visible]
        if self.show_eggs and "round" in entry:
            state["round"] = entry.pop("round")
        if self._matches_patrol(n, entry):
            self._restore_patrol(n, entry)
            for k in ("swept", "patrol_round", "plan_id", "scanned"):
                entry.pop(k, None)
        if not entry["clear"] and not entry["restore"] and "round" not in entry and "swept" not in entry:
            self.history[n].pop(index)

    def undo(self, n):
        items = self.history[n]
        i = self._undo_index(n)
        if i is None:
            return False
        entry = items[i]
        scope = entry.get("undo_scope", "eggs")
        if scope == "points":
            self._undo_points(n, i)
            if self.lock_zone==n and self.locked not in self.pending(n):
                self.unlock()
            self.previous = None
            self.save()
            return True
        restore_stars = scope != "eggs" and self._matches_patrol(n, entry)
        if scope == "both" and not (self.show_eggs and restore_stars):
            entry["undo_scope"] = "stars" if self.show_eggs else "eggs"
        else:
            items.pop(i)
        state = self.zones[n]
        if self.show_eggs and scope != "stars":
            old = set(state["checked"])
            for k in ("next", "round", "extra"):
                state[k] = deepcopy(entry[k])
            state["checked"] = sorted({k for k in old if k.startswith("w:")} |
                                      {k for k in entry["checked"] if not k.startswith("w:")})
            current = set(state["checked"])
            self.hold[n] = ({k for k in self.hold[n] if k.startswith("w:")} |
                            {k for k in ((old-current) | self._near_current(n))-current
                             if not k.startswith("w:")})
        if restore_stars:
            self._restore_patrol(n, entry)
        if self.lock_zone==n and self.locked not in self.pending(n):
            self.unlock()
        self.previous = None
        self.save()
        return True

    def ingest(self, reading: Reading):
        """Use consecutive visually confirmed positions. Never connect gaps or teleports."""
        self.stable = False
        p = reading.player
        n = reading.zone
        if (not self.running or not p or n not in REGIONS or reading.mode not in ("mini","map") or
                not reading.pose.quality >= .35 or not all(map(math.isfinite,p))):
            self.previous = None
            self._icon_runs.clear()
            return []
        self.last_player[n] = p
        prev = self.previous
        self.previous = reading
        if (not prev or prev.zone != n or prev.mode != reading.mode
                or prev.size!=reading.size or abs(prev.hud-reading.hud)>.025*reading.hud):
            self._icon_runs.clear()
            return []
        dt = reading.stamp-prev.stamp
        zone = REGIONS[n]
        dist = zone.metres(p,prev.player)
        if not .008 < dt <= .65 or dist > min(35, 5+90*dt):
            self._icon_runs.clear()
            return []
        self.stable = True
        if self.show_stars:
            path = self.patrol[n]
            if path.sweep(prev.player, p, self.settings["patrol_radius"]):
                self.star_data(n).update(path.snapshot())
                self.dirty = True
                self.flush()
        visited = self._confirmed_icons(reading,prev)
        completed_lock = self.lock_zone==n and self.locked.key in visited
        if not self.show_points or not self.resettable:
            if visited:
                self._check(n,visited)
            if self.has_manual and not completed_lock:
                self._lock_station(n,p)
            return visited
        radius = self.settings["radius"]
        checked = set(self.zones[n]["checked"])
        released = False
        for spot in self.spots(n):
            if spot.key in checked or spot.layer in self.catalog.once:
                continue
            if spot.key not in self.hold[n] and (abs(spot.x-p[0])>(radius+dist)*zone.units or
                                                  abs(spot.y-p[1])>(radius+dist)*zone.units):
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
        # An automatic stop may have just been crossed. Only lock the next
        # one-time destination, and keep gathering along the way to it.
        if self.has_manual and not completed_lock:
            self._lock_station(n,p)
        return visited
