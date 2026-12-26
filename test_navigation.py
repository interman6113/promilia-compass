"""Offline tests for the itinerary, HUD layout and camera fan. No game connection."""
from dataclasses import replace
import itertools
import math
import time
import unittest

import cv2 as cv
import numpy as np

from atlas import Pose,Reading,REGIONS,Target
from progress import Book
from heading import camera_yaw,relative_angle
from navigation import project
from overlay import layout
from pathsolve import distances,quick_path,exact_path,length
from route import Planner,Route,optimize,problem


class Routing(unittest.TestCase):
    def test_small_matches_all_permutations(self):
        rng=np.random.default_rng(114)
        for count in range(1,9):
            xy=rng.random((count,2))*1760.
            costs=distances(xy,(300.,270.))
            seed=quick_path(costs)
            order,proved=exact_path(costs,seed)
            self.assertTrue(proved)
            self.assertEqual(sorted(order),list(range(count)))
            brute=min(length(costs,p) for p in itertools.permutations(range(count)))
            self.assertAlmostEqual(length(costs,order),brute,5)

    def test_timeout_preserves_complete_route(self):
        xy=np.array([p.xy for p in REGIONS["west"].base])
        costs=distances(xy,(2200.,1550.))
        seed=quick_path(costs)
        reply,proved=exact_path(costs,seed,seconds=0.)
        self.assertFalse(proved)
        self.assertEqual(sorted(reply),list(range(len(xy))))
        self.assertEqual(seed,reply)
        self.assertEqual(exact_path(costs,seed,cancel=lambda:True),(seed,False))

    def test_edge_tradeoff_ceiling(self):
        z=REGIONS["east"]
        origin=z.to_world(339.713,219.944)
        seen={26,29,33,37,41,44,47,48}
        points=[p for i,p in enumerate(z.base,1) if i not in seen]
        data=problem("east",origin,points)
        shortest=optimize("east",origin,points,*data,False)
        tour=optimize("east",origin,points,*data,True)
        self.assertEqual(shortest.status,"shortest")
        self.assertEqual(tour.status,"edge")
        self.assertEqual(tour.target.key,"B28")
        self.assertLessEqual(tour.metres()-shortest.metres(),min(40.,shortest.metres()*.01))
        self.assertAlmostEqual(tour.extra,tour.metres()-shortest.metres(),6)
        self.assertEqual(set(tour.stops),set(points))
        self.assertEqual(len(tour.stops),len(points))

    def test_latest_job_wins(self):
        planner=Planner()
        try:
            origin=(1524.,2311.)
            west=REGIONS["west"].base
            east=REGIONS["east"].base
            route=planner.update("west",origin,west,True)
            self.assertEqual(len(route.stops),64)
            route=planner.update("east",origin,east[:6],False)
            start=time.monotonic()
            while route.status=="planning" and time.monotonic()-start<5:
                with planner.changed:
                    planner.changed.wait(.01)
                route=planner.update("east",origin,east[:6],False)
            self.assertEqual(route.status,"shortest")
            self.assertEqual(route.zone,"east")
            self.assertEqual(set(route.stops),set(east[:6]))
            planner.at=-10.
            dest=route.target.xy
            straight=tuple((v+w)*.5 for v,w in zip(origin,dest))
            self.assertIs(route,planner.update("east",straight,east[:6],False))
            self.assertIsNot(route,planner.update("east",(3700.,3860.),east[:6],False))
            self.assertEqual(planner.update("east",origin,[],False).status,"done")
        finally:
            planner.stop()


class Indicators(unittest.TestCase):
    def setUp(self):
        self.book=Book()
        self.n="east"
        self.origin=REGIONS[self.n].to_world(285,266)
        x,y=self.origin
        self.r=Reading("mini",1.,Pose(self.n,1.76,289.5-1.76*x,245.5-1.76*y),self.origin,
                       (3840,2160),1.,heading=1.5)
        self.book.ingest(self.r)
        self.points=self.book.pending(self.n)
        self.book.route=Route(self.n,self.origin,tuple(self.points),"estimate")

    def test_startup_alignment_instructions_follow_the_visible_map(self):
        book=Book()
        lost=replace(self.r,mode="mini_lost",pose=None,player=None)
        for width in (1280,1920,3840):
            frame=replace(lost,size=(width,width*9//16),hud=width/3840)
            plan=layout(frame,book)
            self.assertIn("按 M 開啟大地圖",plan.toast)
            self.assertFalse(plan.pins or plan.guide or plan.front)
            self.assertIn("縮放",layout(replace(frame,mode="map_lost"),book).toast)
        big=replace(self.r,mode="map")
        self.assertIn("角色箭頭",layout(replace(big,player=None),book).toast)
        self.assertEqual(layout(lost,book,"刷新確認").toast,"刷新確認")
        self.assertIsNone(layout(replace(lost,mode="other"),book))
        book.set("overlay",False)
        self.assertIsNone(layout(lost,book))
        book.set("overlay",True)
        book.set_running(False)
        self.assertIsNone(layout(lost,book))
        book.set_running(True)
        book.ingest(big)
        self.assertFalse(layout(big,book).toast)
        self.assertFalse(layout(replace(big,player=None),book).toast)
        self.assertIsNone(layout(lost,book))

    def test_guide_uses_itinerary_in_both_places(self):
        plan=layout(self.r,self.book)
        self.assertEqual(self.points[0].key,plan.front.destination.key)
        self.assertEqual(plan.guide,plan.front.destination)
        self.assertEqual(plan.arrow,1.55)
        self.assertEqual(plan.count,"0 / 52")
        self.assertTrue(plan.tally)
        self.assertNotEqual(plan.guide.key,
                            min(self.points,key=lambda p: math.dist(p.xy,self.origin)).key)

    def test_unreadable_fan(self):
        plan=layout(replace(self.r,heading=None),self.book)
        self.assertIsNone(plan.front)
        self.assertIsNotNone(plan.guide)
        self.assertIsNone(layout(replace(self.r,mode="other"),self.book))

    def test_separate_switches(self):
        self.book.set("guide",False)
        self.assertIsNotNone(layout(self.r,self.book).front)
        self.book.set("front",False)
        self.book.set("mini",False)
        plan=layout(self.r,self.book)
        self.assertIsNone(plan.guide)
        self.assertIsNone(plan.front)
        self.assertTrue(plan.tally)
        self.book.set("tally",False)
        self.assertIsNone(layout(self.r,self.book))

    def test_completed_then_undone(self):
        self.book.set("mode","eggs")
        self.book._check(self.n,[p.key for p in self.points])
        self.book.route=Route(self.n,self.origin,(),"done")
        plan=layout(self.r,self.book)
        self.assertEqual(plan.count,"52 / 52")
        self.assertIsNone(plan.guide)
        self.assertIsNone(plan.front)
        self.assertTrue(plan.tally)
        self.book.reset(self.n)
        self.assertEqual(layout(self.r,self.book).count,"0 / 52")
        self.assertTrue(self.book.undo(self.n))
        self.assertEqual(layout(self.r,self.book).count,"52 / 52")

    def test_big_map_path_without_player(self):
        r=replace(self.r,mode="map",player=None)
        plan=layout(r,self.book)
        self.assertEqual(len(plan.route),53)
        self.assertEqual(plan.focus,self.points[0].key)
        self.assertIsNone(plan.front)
        self.assertFalse(plan.tally)
        self.assertFalse(self.book.ingest(r))
        self.book.set("route_lines",False)
        self.assertFalse(layout(r,self.book).route)
        self.book.set("overlay",False)
        self.assertIsNone(layout(r,self.book))
        self.assertIsNone(layout(self.r,self.book))

    def test_camera_wrap_and_sides(self):
        for target,heading,deg in [(0,355,5),(353,3,-10),(90,270,-180),(270,180,90)]:
            a,b=math.radians(target),math.radians(heading)
            self.assertAlmostEqual(math.degrees(relative_angle(a,b)),deg)
            f=project(Target("B01","normal",a,100,False),b,1920,1080)
            self.assertEqual(f.on_axis,abs(deg)<20)
            self.assertEqual(f.x>960,deg>0)
        self.assertIsNone(project(None,0,1920,1080))
        self.assertIsNone(project(Target("B01","normal",0,2,True),0,1920,1080))

    def test_A58_near_target_goes_quiet(self):
        origin=(1595.985,3160.006)
        x,y=origin
        r=Reading("mini",10.,Pose("west",1.756,289.5-x*1.756,245.5-y*1.756),
                  origin,(3840,2160),1.,heading=4.515)
        spot=REGIONS["west"].base[57]
        self.book.route=Route("west",origin,(spot,),"shortest")
        plan=layout(r,self.book)
        self.assertEqual(plan.guide.key,"A58")
        self.assertEqual(plan.guide.metres,54)
        self.assertEqual(plan.count,"0 / 64")
        self.assertIsNone(plan.front)
        self.book.ingest(r)
        self.assertFalse(self.book.ingest(replace(r,stamp=10.15)))
        self.book.set("near_limit",30)
        self.assertIsNotNone(layout(r,self.book).front)
        self.assertEqual(self.book.settings["radius"],16)

    def test_near_fade_affects_straight_and_turn_signs(self):
        for yaw in (0.,1.1,-1.1,math.pi):
            def front(m):
                return project(Target("A58","normal",0.,m,False),yaw,1920,1080)
            self.assertIsNone(front(60))
            self.assertLess(front(61).opacity,.01)
            self.assertEqual(front(70).opacity,.5)
            self.assertEqual(front(80).opacity,1.)
            self.assertEqual(front(140).opacity,1.)


class ViewFan(unittest.TestCase):
    def test_translucent_wedge_with_fixed_orange_icon(self):
        y,x=np.indices((320,320),dtype=np.float32)-159.5
        radius=np.hypot(y,x)
        angle=np.arctan2(y,x)
        rng=np.random.default_rng(212)
        for degree in range(0,360,15):
            actual=math.radians(degree)
            region=np.abs((angle-actual+math.pi)%(math.tau)-math.pi)
            mask=region<np.deg2rad(48.+68./radius)
            base=rng.normal(0.,5.,(320,320,1))+[53,108,57]
            alpha=(.32*np.clip(1.-radius/122.,0,1)*mask)
            alpha=cv.GaussianBlur(alpha,(7,7),1.45)[:,:,None]
            image=np.clip(base+(255-base)*alpha,0,255).astype(np.uint8)
            cv.fillPoly(image,[np.array([[149,147],[175,157],[154,174]])],(34,162,246))
            for scale in (1.,.66667,.5,.33333):
                side=round(scale*320)
                small=cv.resize(image,(side,side),interpolation=cv.INTER_AREA)
                centre=side/2-.5
                camera=camera_yaw(small,centre,centre,scale)
                self.assertIsNotNone(camera)
                self.assertLess(abs(math.degrees(relative_angle(camera,actual))),2.)

    def test_no_fan(self):
        for value in (0,70,200,255):
            image=np.full((220,220,4),value,dtype=np.uint8)
            self.assertIsNone(camera_yaw(image,109.5,109.5,1.))


if __name__=="__main__":
    unittest.main()
