"""Offline regression tests. No game window or existing profile is needed."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from atlas import REGIONS, Pose, Reading
from overlay import layout
from patrol import Patrol, STEP, TRACES, intervals
from progress import Book


def sample(n, player, timestamp=1., mode="mini", factor=1.):
    x,y=player
    pose=Pose(n,1.76*factor,(290-1.76*x)*factor,(246-1.76*y)*factor)
    size=round(3840*factor),round(2160*factor)
    return Reading(mode,timestamp,pose,tuple(player),size,factor,heading=.5)


class Coverage(unittest.TestCase):
    def test_100m_inclusive_boundary_and_flight_between_samples(self):
        for n,z in REGIONS.items():
            p=Patrol(n)
            k=389
            mid=p.centres[k]
            for distance in (99.,100.,100.01,101.):
                for sign in (-1,1):
                    point=mid+[sign*distance*z.units,0.]
                    p.restore([])
                    p.sweep(point,point,100)
                    self.assertEqual(p.mask[k],distance<=100)
                    p.restore([])
                    a=point-[0.,12*z.units]
                    b=point+[0.,12*z.units]
                    p.sweep(a,b,100)
                    self.assertEqual(p.mask[k],distance<=100)

    def test_100m_marks_all_nearby_legs_but_not_the_gap(self):
        for n,j in [("west",8),("east",3)]:
            p=Patrol(n)
            xy=p.nodes[j]
            p.sweep(xy,xy,100)
            expected=[REGIONS[n].metres(xy,m)<=100 for m in p.centres]
            np.testing.assert_array_equal(p.mask,expected)
            self.assertGreaterEqual(len(p.saved),2)
            self.assertFalse(p.mask[p.saved[0][1]:p.saved[1][0]].any())
            self.assertFalse(p.sweep(xy,xy,100))

    def test_alignment_and_boundaries(self):
        for n in REGIONS:
            p=Patrol(n)
            scale=TRACES[n]["view"]
            np.testing.assert_allclose(p.nodes*scale[:2]+scale[2:],TRACES[n]["nodes"],atol=.001)
            np.testing.assert_allclose(p.edges[p.corners],p.nodes)
            self.assertTrue((np.diff(p.distance)<=STEP+.0001).all())
            self.assertTrue(((p.nodes>0)&(p.nodes<4096)).all())
            self.assertTrue(any(not REGIONS[n].contains(xy) for xy in p.nodes))
            self.assertEqual(len(p.parts),1)
            self.assertEqual(p.label,"0%")
            self.assertTrue(9000<p.total<9500 if n=="west" else 13000<p.total<14000)

    def test_intervals(self):
        self.assertEqual(intervals(np.array([True,True,False,True,False,False,True])),[[0,2],[3,4],[6,7]])
        p=Patrol("west")
        p.restore([["a",2],None,[-12,1],[2,1],[0,len(p.mask)+1],[],[10,20]])
        self.assertEqual(p.saved,[[10,20]])
        self.assertEqual(p.parts[0][1][-1],p.parts[1][1][0])
        self.assertEqual(p.parts[1][1][-1],p.parts[2][1][0])
        p.restore([[0,len(p.mask)-1]])
        self.assertNotEqual(p.label,"100%")
        self.assertIsNotNone(p.aim((120,220),30))
        p.restore([[0,len(p.mask)]])
        self.assertEqual(p.label,"100%")
        self.assertIsNone(p.aim((130,220),30))
        self.assertEqual(p.remaining,0.)

    def test_crossing_and_repetition(self):
        p=Patrol("west")
        u=p.units
        i=p.corners[11]-26
        pos=p.centres[i]
        a=pos+[0.,-14*u]
        b=pos+[0.,14*u]
        self.assertGreater(math.dist(a,pos),10*u)
        self.assertGreater(math.dist(b,pos),10*u)
        self.assertTrue(p.sweep(a,b,10))
        self.assertTrue(p.mask[i])
        self.assertFalse(p.mask[i+9])
        self.assertFalse(p.mask[i-9])
        self.assertLess(p.total-p.remaining,26)
        self.assertFalse(p.sweep(b,a,10))
        self.assertTrue(p.sweep(a,b,30))
        self.assertTrue(55<p.total-p.remaining<66)
        self.assertEqual(len(p.saved),1)
        self.assertNotEqual(p.label,"0%")

    def test_follow_aim_all_the_way(self):
        # Feed the suggested heading back into the virtual player. Includes
        # tight bends, 4m gaps and already visited islands in the middle.
        for n in REGIONS:
            for radius in (10,30,70,100):
                with self.subTest(n=n,radius=radius):
                    p=Patrol(n)
                    p.restore([[103,220],[450,561],[714,832],[1500,1612],[1613,1662]])
                    current=np.array([1488.,1640.])
                    for step in range(4000):
                        t=p.aim(tuple(current),radius)
                        if t is None:
                            break
                        diff=np.array(t.xy)-current
                        new=current+diff*min(1,12*p.units/max(.01,math.hypot(*diff)))
                        p.sweep(current,new,radius)
                        current=new
                    self.assertTrue(p.done,(step,p.remaining,p.gaps[:6]))
                    self.assertEqual(p.saved,[[0,len(p.mask)]])


class Combined(unittest.TestCase):
    def setUp(self):
        self.b=Book()
        # These fixtures address exact sample numbers on the reference trace.
        self.b.set("kibo_route", False)
        self.n="west"
        self.place=REGIONS[self.n].base[24]
        self.r=sample(self.n,self.place.xy)
        self.trail=self.b.patrol[self.n]
        self.assertLess(self.trail.nearest(self.place.xy)[1],4.)

    def pair(self,r=None):
        a=r or self.r
        self.b.ingest(a)
        self.b.ingest(replace(a,stamp=a.stamp+.12))

    def test_range_ring_and_egg_distance_independent(self):
        self.assertEqual(self.b.settings["patrol_radius"],100)
        self.assertEqual(self.b.settings["radius"],16)
        xy=(self.place.x+80*self.trail.units,self.place.y)
        self.pair(sample(self.n,xy))
        self.assertNotIn(self.place.key,self.b.zones[self.n]["checked"])
        self.assertTrue(self.trail.mask[self.trail.nearest(self.place.xy)[0]])
        for s in (1/3,.5,1.):
            r=sample(self.n,xy,mode="map",factor=s)
            p=layout(r,self.b)
            self.assertEqual(p.footprint[:2],(145.,123.))
            self.assertAlmostEqual(p.footprint[2],100*self.trail.units*.88)
            self.assertEqual(p.footprint[2],p.footprint[3])
            self.assertFalse(layout(replace(r,player=None),self.b).footprint)
            self.assertFalse(layout(replace(r,mode="mini"),self.b).footprint)
        self.b.set("mode","eggs")
        self.assertFalse(layout(r,self.b).footprint)
        self.b.set("mode","stars")
        self.assertTrue(layout(r,self.b).footprint)
        self.b.set_running(False)
        self.assertIsNone(layout(r,self.b))
        self.b.set_running(True)
        self.assertTrue(layout(r,self.b).footprint)

    def test_old_30m_default_upgrades_exactly_once(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            data=dict(format=1,zones={"west":{"checked":["A05"],"swept":[[10,20]]},"east":{}},
                      settings={"radius":19,"patrol_radius":30,"mode":"both","kibo_route":False})
            f=root/"progress.json"
            f.write_text(json.dumps(data),encoding="utf8")
            b=Book(root)
            self.assertEqual(b.settings["patrol_radius"],100)
            self.assertEqual(b.settings["radius"],19)
            self.assertEqual(b.patrol["west"].saved,[[10,20]])
            self.assertEqual(b.zones["west"]["checked"],["A05"])
            b.flush()
            self.assertEqual(json.loads(f.read_text(encoding="utf8"))["settings"]["patrol_radius"],100)
            b.set("patrol_radius",30)
            self.assertEqual(Book(root).settings["patrol_radius"],30)
            for old,expected in ((45,45),(70,70),(103,100),(0,10)):
                data["settings"]["patrol_radius"]=old
                f.write_text(json.dumps(data),encoding="utf8")
                self.assertEqual(Book(root).settings["patrol_radius"],expected)
            b.set("patrol_radius",150)
            self.assertEqual(b.settings["patrol_radius"],100)
            b.set("patrol_radius",1)
            self.assertEqual(b.settings["patrol_radius"],10)

    def test_both_prioritizes_eggs_then_stars(self):
        self.assertEqual(self.b.settings["mode"],"both")
        self.pair()
        self.assertTrue(self.trail.saved)
        self.assertIn(self.place.key,self.b.zones[self.n]["checked"])
        self.assertNotEqual(self.b.target(self.r).kind,"patrol")
        self.b._check(self.n,[p.key for p in self.b.pending(self.n)])
        plan=layout(self.r,self.b)
        self.assertEqual(plan.guide.kind,"patrol")
        self.assertEqual(plan.focus,"星彩")
        self.assertEqual(plan.count,"64 / 64")
        self.assertEqual(plan.star_count,self.trail.label)
        self.assertTrue(plan.patrol)
        self.b.undo(self.n)
        self.assertTrue(self.trail.saved)
        self.assertNotEqual(self.b.target(self.r).kind,"patrol")

    def test_stars_only_ignore_eggs(self):
        self.b.set("mode","stars")
        self.pair()
        self.assertEqual(self.b.count(self.n),(0,64))
        self.assertTrue(self.trail.saved)
        plan=layout(self.r,self.b)
        self.assertEqual(plan.count,"")
        self.assertTrue(all(v.kind=="patrol" for v in plan.pins))
        self.assertEqual(plan.guide.kind,"patrol")
        self.trail.restore([[0,len(self.trail.mask)]])
        self.assertIsNone(self.b.target(self.r))
        self.b.set("mode","both")
        self.assertEqual(self.b.target(self.r).key,self.place.key)

    def test_eggs_only_ignore_stars(self):
        self.b.set("mode","eggs")
        self.pair()
        self.assertFalse(self.trail.saved)
        self.assertTrue(self.b.count(self.n)[0])
        self.assertEqual(layout(self.r,self.b).patrol,())
        self.b._check(self.n,[p.key for p in self.b.pending(self.n)])
        self.assertIsNone(self.b.target(self.r))
        self.b.set("mode","both")
        self.assertEqual(self.b.target(self.r).kind,"patrol")

    def test_filters_and_custom(self):
        self.b._check(self.n,[s.key for s in self.b.spots(self.n) if not s.special])
        self.assertNotEqual(self.b.target(self.r).kind,"patrol")
        self.b.set("colors",False)
        self.assertEqual(self.b.target(self.r).kind,"patrol")
        k=self.b.add(self.n,REGIONS[self.n].to_world(200,200))
        self.assertEqual(self.b.target(self.r).key,k)
        self.b.toggle(self.n,k)
        self.assertEqual(self.b.target(self.r).kind,"patrol")

    def test_isolated_reset_and_undo(self):
        self.pair()
        before=self.trail.saved
        self.b.set("mode","stars")
        self.b.reset(self.n)
        self.assertFalse(self.trail.saved)
        self.assertTrue(self.b.count(self.n)[0])
        self.pair()
        self.assertFalse(self.trail.saved)
        self.b.set("mode","eggs")
        self.b.reset(self.n)
        self.assertFalse(self.b.count(self.n)[0])
        self.b.set("mode","stars")
        self.assertTrue(self.b.undo(self.n))
        self.assertEqual(self.trail.saved,before)
        self.assertFalse(self.b.count(self.n)[0])
        self.b.set("mode","eggs")
        self.assertTrue(self.b.undo(self.n))
        self.assertTrue(self.b.count(self.n)[0])
        self.assertEqual(self.trail.saved,before)
        self.b.set("mode","both")
        self.b.reset(self.n)
        self.b.set("mode","stars")
        self.assertTrue(self.b.undo(self.n))
        self.assertEqual(self.trail.saved,before)
        self.assertFalse(self.b.count(self.n)[0])
        self.b.set("mode","both")
        self.assertTrue(self.b.undo(self.n))
        self.assertTrue(self.b.count(self.n)[0])

    def test_refuse_bad_pairs(self):
        for a in (replace(self.r,stamp=-2.),replace(self.r,mode="map"),
                  replace(self.r,player=(158.,290.)),replace(self.r,player=None),
                  replace(self.r,pose=replace(self.r.pose,quality=.28)),
                  replace(self.r,mode="other"),replace(self.r,hud=.8),
                  replace(self.r,size=(1280,720)),replace(self.r,stamp=1.15),
                  sample("east",self.place.xy)):
            self.b.previous=None
            self.b.ingest(a)
            self.b.ingest(replace(self.r,stamp=1.15))
            self.assertFalse(self.trail.saved)
        self.b.set_running(False)
        self.pair()
        self.assertFalse(self.trail.saved)
        self.b.set_running(True)
        self.b.ingest(self.r)
        self.b.set("mode","stars")
        self.b.ingest(replace(self.r,stamp=1.15))
        self.assertFalse(self.trail.saved)
        self.pair(replace(self.r,mode="map"))
        self.assertTrue(self.trail.saved)

    def test_hd_alignment_and_independent_display(self):
        self.b.set("mode","stars")
        self.pair()
        first=layout(self.r,self.b)
        for s in (1/3,.5,2/3,1.):
            r=sample(self.n,self.place.xy,factor=s)
            plan=layout(r,self.b)
            self.assertEqual(plan.patrol,first.patrol)
            self.assertEqual(plan.guide,first.guide)
            self.assertEqual(plan.centre,(145,123))
            self.assertEqual(layout(replace(r,mode="map"),self.b).patrol,plan.patrol)
        self.b.set("mini",False)
        self.assertFalse(layout(self.r,self.b).patrol)
        self.assertTrue(layout(replace(self.r,mode="map"),self.b).patrol)
        self.b.set("overlay",False)
        self.assertIsNone(layout(self.r,self.b))

    def test_legacy_save_round_trip_and_undo(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            old={"format":1,"zones":{"west":{"checked":["A07"],"round":3},"east":{"checked":["B08"]}},
                 "settings":{"radius":19,"hide":True,"kibo_route":False},"history":{"west":[{"checked":[]}]}}
            (root/"progress.json").write_text(json.dumps(old),encoding="utf8")
            book=Book(root)
            self.assertEqual(book.settings["mode"],"both")
            self.assertEqual(book.settings["radius"],19)
            self.assertEqual(book.zones["west"]["round"],3)
            self.assertEqual(book.count("east")[0],1)
            self.assertTrue(book.edit_patrol("west",30,True))
            book.set("mode","stars")
            book.set("patrol_radius",38)
            book.ingest(self.r)
            book.ingest(replace(self.r,stamp=1.1))
            self.assertTrue(book.save())
            last=Book(root)
            self.assertEqual(last.patrol["west"].saved,book.patrol["west"].saved)
            self.assertEqual(last.settings["patrol_radius"],38)
            self.assertEqual(last.settings["mode"],"stars")
            self.assertTrue(last.patrol["west"].mask[30])
            self.assertTrue(last.undo("west"))
            self.assertFalse(last.patrol["west"].mask[30])
            self.assertTrue(last.patrol["west"].saved)
            self.assertFalse(last.undo("west"))
            self.assertEqual(last.count("west")[0],1)
            last.set("mode","both")
            self.assertTrue(last.undo("west"))
            self.assertEqual(last.count("west")[0],0)
            self.assertTrue(last.patrol["west"].saved)
            self.assertTrue(last.settings["hide"])
            self.assertFalse(last.patrol["east"].saved)


if __name__=="__main__":
    unittest.main()
