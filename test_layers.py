"""Offline exploration tests. No screen capture, external service or user progress."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from atlas import Pose, Reading, REGIONS, Spot
from layers import Catalog, DAILY, INDEX, catalog, visible_markers, world_xy
from overlay import layout
from progress import Book, MODES, PRIMARY
from route import Planner, LOCAL_STOPS

ZONE = "east"
TYPES = {"a": ["puzzle", "火屬性解謎"], "b": ["chest", "寶箱"], DAILY:["chest","每日刷新寶箱（候選位置）"],
         "c": ["herb", "香草"], "d": ["kibo", "奇波"]}
ROWS = [["a", 0, 0, "p"], ["b", 500, 0, "box"], ["c", 0, 0, "leaf"],
        ["d", 750, 0, "kb_1_750_0"],[DAILY,-300,300,"daily_1"]]


def sample_index():
    return Catalog({"format": 1, "kinds": TYPES,
                    "zones": {"east": ROWS, "west": [["a", 10, 30, "p"]]}})


def reading(pos, stamp=1., mode="mini", zone=ZONE, width=1920):
    ui = width/1920
    scale = ui*.35
    x, y = (145, 123) if mode=="mini" else (960, 540)
    pose = Pose(zone, scale, x*ui-scale*pos[0], y*ui-scale*pos[1])
    return Reading(mode, stamp, pose, pos, (width, int(width*9/16)), ui/2, heading=0.)


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.index = sample_index()
        self.b = Book(index=self.index)
        self.loc = (2048.,2048.)

    def test_map_scale_and_catalog(self):
        self.assertEqual(world_xy(-4096,4096), (0,0))
        self.assertEqual(world_xy(4096,-4096), (4096,4096))
        self.assertEqual(world_xy(-28,36), (2034,2030))
        for value in (4097, -4097, float("nan"), None, "10", True):
            with self.assertRaises(ValueError):
                world_xy(value, 0)
        self.assertEqual(self.index.groups["gather"], ["c"])
        self.assertEqual(self.index.families["c"], "藥材")
        for entry in [ROWS[0], ["x", 0, 0, "bad id"]]:
            with self.assertRaises((KeyError,ValueError)):
                Catalog({"format":1,"kinds":TYPES,"zones":{"west":ROWS,"east":ROWS+[entry]}})

    def test_original_and_other_are_exclusive_even_when_reloaded(self):
        for mode in MODES:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                b = Book(root, self.index)
                b.set("mode", mode)
                b.select_layers(["b","a","b","unknown"])
                b = Book(root, self.index)
                self.assertFalse(b.show_eggs or b.show_stars or b.show_daily)
                self.assertTrue(b.has_layers and b.show_points)
                self.assertEqual(b.settings["return_mode"], mode)
                self.assertEqual(b.settings["layers"], ["a","b"])
                self.assertEqual({p.kind for p in b.spots(ZONE)}, {"chest","puzzle"})
                self.assertIsNone(b.star_aim(ZONE, self.loc))
                self.assertFalse(b.select_layers(["bogus"]))
                self.assertTrue(b.has_layers)
                b.set("mode", b.settings["return_mode"])
                b = Book(root, self.index)
                self.assertEqual(b.settings["mode"], mode)
                self.assertEqual(b.settings["layers"], ["a","b"])
                self.assertFalse(b.has_layers)
                self.assertFalse(any(p.layer and p.layer!=DAILY for p in b.spots(ZONE)))
                self.assertEqual(b.show_stars, "stars" in PRIMARY[mode])
                self.assertEqual(b.show_eggs, "eggs" in PRIMARY[mode])
                self.assertEqual(b.show_daily, "daily" in PRIMARY[mode])

    def test_no_cross_recording_while_flying(self):
        b = self.b
        egg = REGIONS[ZONE].base[0]
        trail = b.patrol[ZONE]
        b.select_layers(["a"])
        for xy in (egg.xy, tuple(trail.nodes[0])):
            b.ingest(reading(xy,1))
            b.ingest(reading(xy,1.15))
        self.assertNotIn(egg.key,b.zones[ZONE]["checked"])
        self.assertFalse(trail.saved)
        b.set("mode","both")
        b.ingest(reading(self.loc,2))
        b.ingest(reading(self.loc,2.15))
        self.assertNotIn("w:p",b.zones[ZONE]["checked"])
        b.select_layers(["a"])
        self.assertFalse(b.ingest(reading(self.loc,2.30)))
        self.assertEqual(b.ingest(reading(self.loc,2.45)), ["w:p"])
        self.assertIsNone(b.target(reading(self.loc)))
        self.assertFalse(b.guiding_stars(ZONE))

    def test_overlap_resume_counts_only_the_current_position(self):
        # A puzzle, egg and daily chest share each location along the patrol.
        zones = {}
        for n, region in REGIONS.items():
            zones[n] = [[code, 2*p.x-4096, 4096-2*p.y, code+str(i)]
                        for i,p in enumerate((region.base[0],region.base[-1]))
                        for code in ("a",DAILY)]
        idx = Catalog({"format":1, "kinds":TYPES, "zones":zones})
        for n, region in REGIONS.items():
            for mode in ("mini","map"):
                with self.subTest(zone=n,mode=mode), tempfile.TemporaryDirectory() as tmp:
                    first,last = region.base[0],region.base[-1]
                    b = Book(Path(tmp),idx)
                    b.set("mode","all")
                    b.select_layers(["a"])
                    b = Book(Path(tmp),idx)
                    fail = AssertionError("inactive layer evaluated")
                    with patch("progress.Patrol",side_effect=fail), \
                         patch.object(b,"egg_spots",side_effect=fail), \
                         patch.object(idx,"daily",side_effect=fail), \
                         patch.object(b,"star_aim",side_effect=fail):
                        for i,p in enumerate((first,last)):
                            b.ingest(reading(p.xy,i+1.,mode,n))
                            r = reading(p.xy,i+1.14,mode,n)
                            self.assertEqual(b.ingest(r),["w:a"+str(i)])
                            plan = layout(r,b)
                            self.assertFalse(plan.daily_count or plan.star_count or plan.patrol)
                        self.assertIsNone(b.target(r))
                        self.assertFalse(b.edit_patrol(n,0,True))
                        self.assertFalse(b.add(n,region.to_world(200,200)))
                        self.assertEqual(set(b.zones[n]["checked"]),{"w:a0","w:a1"})
                        self.assertFalse(b.zones[n]["swept"])
                    b.set("mode",b.settings["return_mode"])
                    self.assertIsNone(b.previous)
                    self.assertFalse(b.ingest(reading(last.xy,2.28,mode,n)))
                    self.assertFalse(b.patrol[n].saved)
                    self.assertCountEqual(b.ingest(reading(last.xy,2.42,mode,n)),
                                          [last.key,"w:cd1"])
                    self.assertNotIn(first.key,b.zones[n]["checked"])
                    self.assertEqual(b.daily_count(n),(1,2))
                    trail = b.patrol[n]
                    self.assertTrue(trail.mask[trail.nearest(last.xy)[0]])
                    self.assertFalse(trail.mask[trail.nearest(first.xy)[0]])

    def test_exploration_undo_does_not_evict_primary_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = Book(root,self.index)
            b.set("mode","all")
            egg = REGIONS[ZONE].base[0].key
            b.toggle(ZONE,egg)
            b.toggle(ZONE,"w:daily_1")
            b.select_layers(["a"])
            b.toggle(ZONE,"w:p")
            # Round-trip a pre-isolation profile with no per-group quota flag.
            path = root/"progress.json"
            data = json.loads(path.read_bytes())
            for entry in data["history"][ZONE]:
                entry.pop("other",None)
            path.write_text(json.dumps(data),encoding="utf-8")
            b = Book(root,self.index)
            for _ in range(32):
                b.toggle(ZONE,"w:p")
            b = Book(root,self.index)
            self.assertEqual(len(b.history[ZONE]),32)
            b.set("mode","all")
            self.assertTrue(b.undo(ZONE))
            self.assertTrue(b.undo(ZONE))
            self.assertFalse(b.undo(ZONE))
            self.assertEqual(b.zones[ZONE]["checked"],["w:p"])
            for p in REGIONS[ZONE].base[:32]:
                b.toggle(ZONE,p.key)
            b.select_layers(["a"])
            b = Book(root,self.index)
            self.assertEqual(len(b.history[ZONE]),60)
            self.assertTrue(b.undo(ZONE))
            self.assertNotIn("w:p",b.zones[ZONE]["checked"])
            self.assertEqual(len(b.zones[ZONE]["checked"]),32)

    def test_all_primary_switches_and_no_empty_selection(self):
        b=self.b
        self.assertNotIn(DAILY,self.index.groups["chest"])
        self.assertFalse(b.select_layers([DAILY]))
        for mode,enabled in PRIMARY.items():
            b.set("mode",mode)
            for key in PRIMARY["all"]:
                new=enabled ^ {key}
                self.assertEqual(PRIMARY[b.toggled_mode(key)],new or enabled)
        b.select_layers([DAILY,"b"])
        self.assertEqual(b.settings["layers"],["b"])
        self.assertEqual(b.toggled_mode("daily"),"points")
        self.assertEqual([s.key for s in b.spots(ZONE)],["w:box"])
        b.set("mode","daily")
        self.assertEqual([s.key for s in b.spots(ZONE)],["w:daily_1"])
        self.assertIsNone(b.target(reading(self.loc,zone="west")))
        self.assertEqual(b.daily_count("west"),(0,0))

    def test_daily_and_egg_share_route_then_patrol(self):
        b=self.b
        b.set("mode","all")
        egg=REGIONS[ZONE].base[0]
        chest=self.index.daily(ZONE)[0]
        b._check(ZONE,[s.key for s in REGIONS[ZONE].base[1:]])
        planner=Planner()
        self.addCleanup(planner.stop)
        for first in (egg,chest):
            b.route=planner.update(ZONE,first.xy,b.pending(ZONE),False,force=True)
            self.assertEqual(b.route.target,first)
            self.assertEqual(set(b.route.stops),{egg,chest})
            self.assertEqual(b.target(reading(first.xy)).key,first.key)
        for width in (1280,1920,3840):
            plan=layout(reading(chest.xy,width=width),b)
            self.assertEqual(plan.count,"51 / 52")
            self.assertEqual(plan.daily_count,"0 / 1")
            self.assertTrue(plan.star_count and plan.patrol)
            self.assertEqual(plan.guide.label,"每日寶箱")
        b.ingest(reading(chest.xy))
        self.assertEqual(b.ingest(reading(chest.xy,1.15)),[chest.key])
        self.assertEqual(b.target(reading(chest.xy)).key,egg.key)
        self.assertFalse(b.guiding_stars(ZONE))
        b.toggle(ZONE,egg.key)
        self.assertTrue(b.guiding_stars(ZONE))
        self.assertEqual(b.target(reading(chest.xy)).kind,"patrol")
        self.assertTrue(b.undo(ZONE))
        self.assertEqual(b.target(reading(chest.xy)).key,egg.key)
        self.assertTrue(b.undo(ZONE))
        self.assertFalse(b.ingest(reading(chest.xy,1.3)))
        self.assertFalse(b.ingest(reading(chest.xy,1.45)))
        self.assertEqual(b.daily_count(ZONE),(0,1))

    def test_daily_sweep_and_reset_undo_across_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            b=Book(root,self.index)
            b.select_layers(["b"])
            b.toggle(ZONE,"w:box")
            b.set("mode","all")
            egg=REGIONS[ZONE].base[0].key
            b._check(ZONE,[egg,"w:daily_1"])
            loc=tuple(b.patrol[ZONE].nodes[1])
            b.ingest(reading(loc))
            b.ingest(reading(loc,1.16))
            swept=b.patrol[ZONE].saved
            self.assertTrue(swept)
            b.set("mode","daily")
            b.reset(ZONE)
            self.assertNotIn("w:daily_1",b.zones[ZONE]["checked"])
            self.assertIn(egg,b.zones[ZONE]["checked"])
            self.assertEqual(swept,b.patrol[ZONE].saved)
            self.assertTrue(b.undo(ZONE))
            b.set("mode","all")
            b.reset(ZONE)
            self.assertEqual(b.zones[ZONE]["checked"],["w:box"])
            self.assertFalse(b.patrol[ZONE].saved)
            b=Book(root,self.index)
            b.set("mode","daily")
            self.assertTrue(b.undo(ZONE))
            self.assertEqual(set(b.zones[ZONE]["checked"]),{"w:daily_1","w:box"})
            b.set("mode","stars")
            self.assertTrue(b.undo(ZONE))
            self.assertEqual(swept,b.patrol[ZONE].saved)
            self.assertNotIn(egg,b.zones[ZONE]["checked"])
            b.set("mode","eggs")
            self.assertTrue(b.undo(ZONE))
            self.assertIn(egg,b.zones[ZONE]["checked"])
            self.assertEqual(b.zones[ZONE]["round"],1)
            self.assertEqual(b.zones[ZONE]["patrol_round"],1)

    def test_daily_migration_from_other_exploration_preserves_visited_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            b=Book(root,self.index)
            b.select_layers(["b"])
            b.toggle(ZONE,"w:box")
            path=root/"progress.json"
            data=json.loads(path.read_text("utf8"))
            data["settings"]["layers"]=[DAILY]
            data["zones"][ZONE]["checked"].append("w:daily_1")
            path.write_text(json.dumps(data),"utf8")
            only=Book(root,self.index)
            self.assertEqual(only.settings["mode"],"daily")
            self.assertEqual(only.count(ZONE),(1,1))
            data["settings"]["layers"]=[DAILY,"b"]
            path.write_text(json.dumps(data),"utf8")
            both=Book(root,self.index)
            self.assertTrue(both.has_layers)
            self.assertEqual(both.settings["layers"],["b"])
            self.assertEqual(both.count(ZONE),(1,1))
            both.set("mode",both.settings["return_mode"])
            self.assertTrue(both.show_daily and both.show_eggs and both.show_stars)
            self.assertEqual(both.daily_count(ZONE),(1,1))
            self.assertEqual(both.count(ZONE),(1,53))

    def test_kibo_filter_includes_secondary_elements_and_jobs(self):
        data={"format":1,"kinds":TYPES,"zones":{"east":ROWS,"west":ROWS},
              "traits":{"d":[["fire","dark"],["手工","採礦"]]}}
        index=Catalog(data)
        for element in ("","fire","dark"):
            for job in ("","手工","採礦"):
                self.assertTrue(index.matches_kibo("d",element,job))
        self.assertFalse(index.matches_kibo("d","wind","採礦"))
        self.assertFalse(index.matches_kibo("d","dark","照料"))
        self.assertFalse(index.matches_kibo("d","none",""))
        self.assertTrue(index.matches_kibo("d"))

    def test_old_boss_group_expands_to_all_named_bosses(self):
        data={"format":1,"kinds":{"boss_1":["boss","甲"],"boss_2":["boss","乙"]},
              "zones":{"east":[["boss_1",0,0,"1"]],"west":[["boss_2",0,0,"2"]]}}
        b=Book(index=Catalog(data))
        self.assertTrue(b.select_layers(["bs"]))
        self.assertEqual(b.settings["layers"],["boss_1","boss_2"])
        self.assertEqual(b.spots(ZONE)[0].label,"甲")
        self.assertEqual(b.spots(ZONE)[0].key,"w:1")

    def test_visit_advance_undo_and_leave_radius(self):
        b = self.b
        b.select_layers(["a","b"])
        first = reading(self.loc)
        self.assertEqual(b.target(first).label,"火屬性解謎")
        self.assertFalse(b.ingest(first))
        self.assertEqual(b.ingest(replace(first,stamp=1.12)),["w:p"])
        self.assertEqual(b.target(first).key,"w:box")
        self.assertTrue(b.undo(ZONE))
        self.assertEqual(b.target(first).key,"w:p")
        self.assertEqual(b.count(ZONE),(0,2))
        # Stay over an undone point, then fly away and return.
        for i,d in enumerate([0,0,12,23,26,18]):
            pos = (2048+d*REGIONS[ZONE].units,2048)
            self.assertFalse(b.ingest(reading(pos,1.24+.15*i)))
        self.assertEqual(b.ingest(reading(self.loc,2.15)),["w:p"])
        self.assertEqual(b.count("west"),(0,1))
        self.assertEqual(b.count("east"),(1,2))

    def test_stationary_refresh_revisits_only_kibo_and_boss(self):
        kinds = {**TYPES, "boss_1": ["boss","首領"]}
        rows = [[code,0,0,code] for code in ("a","b","c","d","boss_1")]
        index = Catalog({"format":1,"kinds":kinds,"zones":{"east":rows,"west":rows}})
        for mode in ("mini","map"):
            with self.subTest(mode=mode):
                b = Book(index=index)
                b.select_layers(list(kinds))
                b.ingest(reading(self.loc,1.,mode))
                b.ingest(reading(self.loc,1.15,mode))
                self.assertEqual(b.count(ZONE),(5,5))
                b.reset(ZONE)
                self.assertEqual(b.count(ZONE),(0,5))
                self.assertFalse(b.ingest(reading(self.loc,1.30,mode)))
                self.assertCountEqual(b.ingest(reading(self.loc,1.45,mode)),["w:d","w:boss_1"])
                self.assertFalse(b.ingest(reading(self.loc,1.60,mode)))
                self.assertEqual(b.count(ZONE),(2,5))
                self.assertEqual(b.count("west"),(0,5))
                self.assertTrue(b.undo(ZONE))
                self.assertFalse(b.ingest(reading(self.loc,1.75,mode)))
                self.assertFalse(b.ingest(reading(self.loc,1.90,mode)))
                self.assertEqual(b.count(ZONE),(0,5))
                self.assertTrue(b.undo(ZONE))
                self.assertEqual(b.count(ZONE),(5,5))

    def test_monster_reset_uses_fresh_location_and_respects_pause(self):
        b = self.b
        b.select_layers(["d"])
        spot = b.spots(ZONE)[0]
        b.ingest(reading(spot.xy))
        self.assertEqual(b.ingest(reading(spot.xy,1.15)),[spot.key])
        b.set("auto",False)
        b.reset(ZONE)
        for t in (1.30,1.45):
            self.assertFalse(b.ingest(reading(spot.xy,t)))
        b.set("auto",True)
        for t in (1.60,1.75):
            self.assertFalse(b.ingest(reading(self.loc,t)))
        self.assertEqual(b.count(ZONE),(0,1))
        self.assertFalse(b.ingest(reading(spot.xy,2.)))
        self.assertEqual(b.ingest(reading(spot.xy,2.15)),[spot.key])
        self.assertFalse(b.toggle(ZONE,spot.key))
        for t in (2.30,2.45):
            self.assertFalse(b.ingest(reading(spot.xy,t)))
        b.reset(ZONE)
        self.assertFalse(b.ingest(reading(spot.xy,2.60)))
        self.assertEqual(b.ingest(reading(spot.xy,2.75)),[spot.key])

    def test_reset_only_changes_selected_subtypes(self):
        b = self.b
        egg = REGIONS[ZONE].base[0].key
        b.toggle(ZONE,egg)
        b.edit_patrol(ZONE,200,True)
        painted = b.patrol[ZONE].saved
        b.select_layers(["a","b"])
        b.toggle(ZONE,"w:p")
        b.toggle(ZONE,"w:box")
        b.select_layers(["a"])
        b.reset(ZONE)
        self.assertEqual(set(b.zones[ZONE]["checked"]),{egg,"w:box"})
        self.assertEqual(b.zones[ZONE]["round"],1)
        self.assertEqual(b.patrol[ZONE].saved,painted)
        self.assertTrue(b.undo(ZONE))
        self.assertEqual(b.count(ZONE),(1,1))
        b.set("mode","both")
        b.reset(ZONE)
        self.assertEqual(set(b.zones[ZONE]["checked"]),{"w:p","w:box"})
        self.assertTrue(b.undo(ZONE))
        self.assertIn(egg,b.zones[ZONE]["checked"])
        self.assertEqual(b.patrol[ZONE].saved,painted)
        b.select_layers(["a","b"])
        self.assertEqual(b.count(ZONE),(2,2))

    def test_overlapping_records_undo_by_layer_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = Book(root,self.index)
            b.select_layers(["a","c"])
            b.ingest(reading(self.loc))
            self.assertEqual(set(b.ingest(reading(self.loc,1.12))),{"w:p","w:leaf"})
            b.select_layers(["c"])
            self.assertTrue(b.undo(ZONE))
            self.assertFalse(b.can_undo(ZONE))
            b = Book(root,self.index)
            self.assertIn("w:leaf",b.hold[ZONE])
            self.assertEqual(b.zones[ZONE]["checked"],["w:p"])
            b.select_layers(["a"])
            self.assertTrue(b.undo(ZONE))
            self.assertEqual(b.count(ZONE),(0,1))
            self.assertFalse(b.can_undo(ZONE))

    def test_legacy_progress_and_missing_optional_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = Book(root,self.index)
            b.set("mode","eggs")
            b.toggle(ZONE,REGIONS[ZONE].base[0].key)
            file = root/"progress.json"
            old = json.loads(file.read_text("utf8"))
            for k in ("layers","return_mode"):
                old["settings"].pop(k,None)
            file.write_text(json.dumps(old),"utf8")
            b = Book(root,self.index)
            self.assertEqual(b.count(ZONE),(1,52))
            b.select_layers(["a"])
            b.toggle(ZONE,"w:p")
            b = Book(root,Catalog())
            self.assertFalse(b.has_layers)
            self.assertEqual(b.settings["mode"],"eggs")
            self.assertEqual(b.count(ZONE),(1,52))
            self.assertFalse(b.select_layers(["a"]))
            b.undo(ZONE)
            self.assertEqual(b.count(ZONE),(0,52))
            self.assertIn("w:p",b.zones[ZONE]["checked"])

    def test_hud_and_map_are_exploration_only(self):
        b = self.b
        b.select_layers(["a","b"])
        start = (1848.,2048.)
        planner = Planner()
        self.addCleanup(planner.stop)
        b.route = planner.update(ZONE,start,b.pending(ZONE),False)
        for width in (1280,1920,3840):
            mini = layout(reading(start,width=width),b)
            self.assertEqual(mini.guide.label,"火屬性解謎")
            self.assertEqual(mini.front.destination,mini.guide)
            self.assertEqual(mini.point_label,"探索")
            self.assertEqual(mini.count,"0 / 2")
            self.assertFalse(mini.patrol or mini.star_count)
            self.assertEqual({p.kind for p in mini.pins},{"puzzle"})
            big = layout(reading(start,mode="map",width=width),b)
            self.assertEqual(len(big.route),3)
            self.assertEqual(big.focus,"w:p")
            self.assertEqual({p.kind for p in big.pins},{"puzzle","chest"})
        b.set("route_lines",False)
        no_lines = layout(reading(start,mode="map"),b)
        self.assertFalse(no_lines.route)
        self.assertEqual(no_lines.focus,"w:p")
        b.set("hide",True)
        b.toggle(ZONE,"w:p")
        b.route = planner.update(ZONE,start,b.pending(ZONE),False)
        self.assertEqual(layout(reading(start),b).guide.kind,"chest")
        self.assertEqual([p.key for p in layout(reading(start,mode="map"),b).pins],["w:box"])
        b.select_layers(["b"])
        self.assertIsNone(b.route)
        self.assertEqual(layout(reading(start),b).point_label,"寶箱")
        self.assertEqual(layout(reading(start),b).guide.key,"w:box")
        self.assertTrue(b.toggle(ZONE,"w:box"))
        self.assertIsNone(layout(reading(start),b).guide)
        self.assertEqual(b.count("west"),(0,0))

    def test_categories_share_one_route_and_drawing_does_not_drop_targets(self):
        self.b.select_layers(["a","b"])
        opts = self.b.pending(ZONE)
        planner = Planner()
        self.addCleanup(planner.stop)
        for x,kind in [(1930,"puzzle"),(2310,"chest")]:
            route = planner.update(ZONE,(x,2048),opts,False,force=True)
            self.assertEqual(route.target.kind,kind)
            self.assertEqual(len(route.stops),2)
        markers = [(opts[0],19,19,False),(opts[1],20,20,False)]
        self.assertEqual(visible_markers(markers,opts[1].key,20),markers[1:])
        self.assertEqual(len(self.b.pending(ZONE)),2)

    def test_switch_cancels_old_solve_even_without_a_new_fix(self):
        planner = Planner()
        self.addCleanup(planner.stop)
        started,release,cancelled = threading.Event(),threading.Event(),threading.Event()
        def running(*args,cancel,**kwargs):
            started.set()
            if release.wait(2) and cancel():
                cancelled.set()
            return None
        with patch("route.optimize",side_effect=running):
            try:
                planner.update(ZONE,self.loc,REGIONS[ZONE].base[:4],False)
                self.assertTrue(started.wait(2))
                planner.clear()
                self.assertIsNone(planner.update(ZONE,None,[],False))
                self.assertIsNone(planner.route)
                self.assertIsNone(planner.signature)
                self.assertIsNone(planner.request)
            finally:
                release.set()
            self.assertTrue(cancelled.wait(2))
        self.b.select_layers(["a"])
        only = self.b.pending(ZONE)
        current = planner.update(ZONE,self.loc,only,False)
        self.assertEqual(current.stops,tuple(only))
        self.assertIsNone(planner.result)

    def test_large_mixed_lists_refill_without_a_full_matrix(self):
        opts = [Spot(f"w:{i}",i*2,100,"chest" if i%2 else "puzzle") for i in range(6000)]
        planner = Planner()
        self.addCleanup(planner.stop)
        first = planner.update(ZONE,(0.,100.),opts,False)
        self.assertEqual(first.status,"local")
        self.assertEqual(set(first.stops),set(opts[:LOCAL_STOPS]))
        next_route = planner.update(ZONE,first.target.xy,opts[1:],False)
        self.assertNotIn(first.target,next_route.stops)
        self.assertIn(opts[LOCAL_STOPS],next_route.stops)
        self.assertEqual(len(next_route.stops),LOCAL_STOPS)

    def test_mid_sized_selection_is_refined_across_the_region(self):
        opts = [Spot(f"w:{i}",i*5,(i*13)%43,"puzzle" if i%2 else "chest") for i in range(122)]
        planner = Planner()
        self.addCleanup(planner.stop)
        origin=(-20.,0.)
        first = planner.update(ZONE,origin,opts,False)
        self.assertEqual(first.status,"local")
        deadline = time.monotonic()+5.
        while time.monotonic()<deadline:
            with planner.changed:
                planner.changed.wait(.02)
            route=planner.update(ZONE,origin,opts,False)
            if route.status=="estimate":
                break
        self.assertEqual(route.status,"estimate")
        self.assertEqual(set(route.stops),set(opts))
        self.assertEqual(route.preview,route.stops[:LOCAL_STOPS])
        next_route=planner.update(ZONE,route.target.xy,list(route.stops[1:]),False)
        self.assertEqual(next_route.stops,route.stops[1:])
        planner.update(ZONE,origin,opts[:1],False)
        planner.stop()
        self.assertEqual(planner.update(ZONE,origin,opts[:1],False).stops,(opts[0],))

    @unittest.skipUnless(INDEX.is_file(),"optional local index not installed")
    def test_local_index_is_complete_and_keyed(self):
        idx = catalog()
        self.assertTrue({"puzzle","chest","gather","kibo"} <= idx.groups.keys())
        for n in REGIONS:
            b = Book(index=idx)
            self.assertTrue(b.select_layers(idx.names))
            self.assertGreater(len(b.pending(n)),1000)
            self.assertEqual({p.key for p in b.pending(n)}|{p.key for p in idx.daily(n)},set(idx.by_key[n]))
            self.assertFalse(any(p.layer==DAILY for p in b.pending(n)))
            self.assertTrue(idx.daily(n))
            self.assertTrue(all(p.title and p.key.startswith("w:") for p in b.pending(n)))
            self.assertTrue(all(idx.selected(n,idx.groups[k]) for k in ("puzzle","chest","gather","kibo")))
