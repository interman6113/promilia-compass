"""Run with python -m unittest test_progress. Uses only synthetic locations."""
import json
import tempfile
from pathlib import Path
import unittest
from atlas import Pose,Reading,REGIONS
from progress import Book


class Visits(unittest.TestCase):
    def setUp(self):
        self.b=Book()
        self.n="east"
        self.reg=REGIONS[self.n]
        self.s=self.reg.base[2]
        self.sx,self.sy=self.s.xy
        self.clock=1.

    def sample(self,x=0,y=0,dt=.12,mode="mini",quality=1.,position=True):
        self.clock+=dt
        pos=(self.sx+x*self.reg.units,self.sy+y*self.reg.units) if position else None
        pose=Pose(self.n,1.8,50,50,quality)
        return self.b.ingest(Reading(mode,self.clock,pose,pos))

    def test_dataset(self):
        self.assertEqual([self.b.count(n) for n in REGIONS],[(0,64),(0,52)])
        for n,z in REGIONS.items():
            self.assertTrue(all(z.contains(p.xy) for p in z.base))
            self.assertEqual(len({p.key for p in z.base}),len(z.base))

    def test_old_follow_preference_is_ignored_without_resetting_visits(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            b=Book(root)
            b.set("zone","west")
            b.toggle(self.n,self.s.key)
            path=root/"progress.json"
            saved=json.loads(path.read_text("utf8"))
            saved["settings"]["follow"]=False
            path.write_text(json.dumps(saved),"utf8")
            restored=Book(root)
            self.assertNotIn("follow",restored.settings)
            self.assertEqual(restored.settings["zone"],"west")
            self.assertEqual(restored.zones,b.zones)
            restored.save()
            self.assertNotIn("follow",json.loads(path.read_text("utf8"))["settings"])

    def test_flight(self):
        self.assertEqual(self.sample(-20),[])
        self.assertEqual(self.sample(-10),[self.s.key])
        self.assertEqual(self.sample(2),[])
        self.assertEqual(self.b.count(self.n)[0],1)

    def test_cross_between_frames(self):
        self.b.set("radius",5)
        self.sample(-8)
        self.assertEqual(self.sample(8,dt=.2),[self.s.key])

    def test_position_required(self):
        for _ in range(3):
            self.sample(mode="map",position=False)
        self.assertEqual(self.b.count(self.n)[0],0)
        self.sample(mode="map")
        self.assertEqual(self.sample(mode="map"),[self.s.key])

    def test_teleport_suspension(self):
        self.sample(-65)
        self.sample(85)
        self.sample(86)
        self.sample(-85,dt=1.3)
        self.sample(0,quality=.1)
        self.sample(0,position=False)
        self.sample(0)
        self.sample(0,mode="other")
        self.sample(0)
        self.assertEqual(self.b.count(self.n)[0],0)

    def test_uncheck_suppression(self):
        self.sample()
        self.sample()
        self.assertFalse(self.b.toggle(self.n,self.s.key))
        self.sample(0)
        self.sample(2)
        self.sample(8)
        self.assertEqual(self.b.count(self.n)[0],0)
        self.sample(18)
        self.sample(23)
        self.sample(26)
        self.sample(18)
        self.assertEqual(self.sample(10),[self.s.key])

    def test_new_round_not_rechecked(self):
        self.b.toggle("west","A03")
        self.sample()
        self.sample()
        self.b.reset(self.n)
        self.sample()
        self.sample()
        self.assertEqual(self.b.count(self.n)[0],0)
        self.assertEqual(self.b.count("west")[0],1)
        self.assertTrue(self.b.undo(self.n))
        self.assertEqual(self.b.zones[self.n]["round"],1)
        self.assertEqual(self.b.count(self.n)[0],1)
        self.assertTrue(self.b.undo(self.n))
        self.sample()
        self.sample()
        self.assertEqual(self.b.count(self.n)[0],0)

    def test_pause(self):
        self.b.set_running(False)
        for i in (0,0,0,1,4):self.sample(i)
        self.assertEqual(self.b.count(self.n)[0],0)
        self.b.set_running(True)
        self.sample()
        self.assertEqual(self.sample(),[self.s.key])

    def test_filtered_points(self):
        self.b.toggle("east","B18")
        self.b.set("colors",False)
        self.assertEqual(self.b.count("east"),(0,48))
        self.b.set("colors",True)
        self.assertEqual(self.b.count("east"),(1,52))

    def test_nearest_switches_and_undo(self):
        r=Reading("mini",1.,Pose(self.n,1.76,120,80),self.s.xy,(3840,2160))
        self.assertEqual(self.b.target(r).key,self.s.key)
        self.assertEqual(self.b.target(r).metres,0)
        self.assertTrue(self.b.target(r).on_mini)
        self.sample()
        self.sample()
        self.assertNotEqual(self.b.target(r).key,self.s.key)
        self.b.undo(self.n)
        self.assertEqual(self.b.target(r).key,self.s.key)
        self.b.toggle(self.n,self.s.key)
        self.b.reset(self.n)
        self.assertEqual(self.b.target(r).key,self.s.key)
        self.assertIsNone(self.b.target(Reading("other",30.)))

    def test_guide_compass(self):
        for dx,dy,expected in [(0,10,"北"),(0,-10,"南"),(10,0,"西"),(-10,0,"東"),
                               (8,8,"西北"),(-8,-8,"東南"),(-8,8,"東北"),(8,-8,"西南")]:
            p=self.s.x+dx*self.reg.units,self.s.y+dy*self.reg.units
            actual=self.b.target(Reading("mini",1.,Pose(self.n,1.,0,0),p))
            self.assertEqual(actual.direction,expected)
            self.assertEqual(actual.key,self.s.key)
            self.assertEqual(actual.metres,round((dx*dx+dy*dy)**.5))

    def test_guide_omits_filters_and_checked(self):
        self.b.set("mode", "eggs")
        sp=next(s for s in self.reg.base if s.special)
        r=Reading("mini",1.,Pose(self.n,1.,0,0),sp.xy)
        self.assertEqual(self.b.target(r).key,sp.key)
        self.b.set("colors",False)
        self.assertNotEqual(self.b.target(r).key,sp.key)
        for s in self.b.spots(self.n):
            self.b.toggle(self.n,s.key)
        self.assertIsNone(self.b.target(r))

    def test_custom(self):
        self.assertFalse(self.b.add(self.n,self.s.xy))
        k=self.b.add(self.n,self.reg.to_world(233,411))
        self.assertTrue(k)
        self.b.toggle(self.n,k)
        self.assertEqual(self.b.count(self.n),(1,53))
        self.b.reset(self.n)
        self.assertEqual(self.b.count(self.n),(0,53))
        self.b.remove(self.n,k)
        self.assertEqual(self.b.count(self.n),(0,52))
        self.b.undo(self.n)
        self.b.undo(self.n)
        self.assertEqual(self.b.count(self.n),(1,53))

    def test_save_reopen_and_backup(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            book=Book(root)
            book.set("radius",22)
            book.toggle(self.n,self.s.key)
            book.set("mini",False)
            loaded=Book(root)
            self.assertEqual(loaded.count(self.n),(1,52))
            self.assertEqual(loaded.settings["radius"],22)
            self.assertFalse(loaded.settings["mini"])
            (root/"progress.json").write_bytes(b"{}")
            with self.assertLogs("eggmap",level="ERROR"):
                loaded=Book(root)
            self.assertEqual(loaded.count(self.n),(1,52))
            self.assertTrue(loaded.warning)
            self.assertTrue(loaded.undo(self.n))
            self.assertEqual(Book(root).count(self.n),(0,52))


if __name__=="__main__":
    unittest.main()
