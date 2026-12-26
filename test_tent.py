"""Regression checks for tent badges along the way and overlapping rewards."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import cv2 as cv
import numpy as np

from atlas import Pose, REGIONS, Reading, Spot, TENT_LAYERS, IconObservation
from layers import Catalog
from overlay import layout
from progress import Book
from tent import checked_offset, find_checked_tent


def sample_tile(tent=True, badge="tick", offset=(0,0)):
    """Independent geometric test card. No game sprites or screenshots."""
    tile = np.full((84,84,3),(37,78,44),np.uint8)
    white = (240,244,241)
    if tent:
        cv.line(tile,(42,20),(42,32),white,2)
        cv.fillConvexPoly(tile,np.int32([(42,20),(50,22),(50,28),(42,26)]),white)
        for x in (23,42,61):
            cv.line(tile,(42,30),(x,44),white,3)
        cv.line(tile,(27,45),(56,45),white,3)
        cv.line(tile,(35,46),(34,60),white,5)
        cv.line(tile,(27,58),(44,62),white,3)
    if badge:
        x,y = 55+offset[0],58+offset[1]
        green=(124,224,104)
        cv.circle(tile,(x,y),9,(38,50,37),-1)
        cv.circle(tile,(x,y),8,(65,135,58),1)
        if badge=="tick":
            cv.polylines(tile,[np.int32([(x-4,y),(x-1,y+3),(x+5,y-3)])],False,green,2)
        elif badge=="solid":
            cv.circle(tile,(x,y),7,green,-1)
        elif badge=="dot":
            cv.circle(tile,(x,y),4,green,-1)
    return tile


class TentVision(unittest.TestCase):
    def test_flag_and_its_own_green_check_are_both_required(self):
        self.assertIsNotNone(checked_offset(sample_tile()))
        for card in (sample_tile(False),sample_tile(True,None),sample_tile(True,"dot"),
                     sample_tile(True,"solid"),sample_tile(True,"ring"),
                     sample_tile(True,"tick",(8,-3)),np.full((84,84,3),250,np.uint8)):
            self.assertIsNone(checked_offset(card))

    def test_position_scale_alpha_channel_and_map_confidence(self):
        p = (44.,72.)
        spot = Spot("guard",74.,92.,"challenge","守衛寶箱","hg")
        for hud in (1/3,.5,2/3,1.):
            with self.subTest(hud=hud):
                pose = Pose("east",1.75*hud,100*hud,90*hud)
                frame = np.zeros((480,620,4),np.uint8)
                side = round(84*hud)
                x,y = (round(a-side/2+.5) for a in pose.screen(*spot.xy))
                frame[y:y+side,x:x+side,:3] = cv.resize(sample_tile(),(side,side),
                                                        interpolation=cv.INTER_AREA)
                def read(target=spot,zone="east",pos=p,fix=pose):
                    return find_checked_tent(frame,fix,hud,pos,(zone,target))
                result = read()
                self.assertIsNotNone(result)
                self.assertEqual(result.key,spot.key)
                self.assertIsNone(read(replace(spot,x=spot.x+15)))
                self.assertIsNone(read(replace(spot,layer="wu")))
                self.assertIsNone(read(zone="west"))
                self.assertIsNone(read(pos=(0.,0.)))
                self.assertIsNone(read(fix=replace(pose,quality=.32)))
                self.assertIsNone(read(fix=replace(pose,dx=-spot.x*pose.scale)))

    def test_category_names_keep_their_meaning(self):
        for key in ("hg","cr","ck","h35","hc","h28","hm"):
            self.assertEqual(Spot("test",0,0,layer=key).icon_kind,"tent")
        for key in ("rp","wu","pl","daily",""):
            self.assertNotIn(key,TENT_LAYERS)


def sample_index():
    rows = [["hg",0,0,"guard"],["cr",6,0,"reward"],["ck",72,0,"treasure"],
            ["box",10,0,"chest"],["leaf",0,0,"herb"]]
    return Catalog({"format":1,"kinds":{"hg":["challenge","守衛寶箱"],
                    "cr":["chest","挑戰獎勵寶箱"],"ck":["chest","奇波寶物"],
                    "box":["chest","一般寶箱"],"leaf":["herb","藥材"]},
                    "zones":{n:rows for n in REGIONS}})


class TentVisits(unittest.TestCase):
    def setUp(self):
        self.index = sample_index()
        self.book = Book(index=self.index)
        self.guard,self.reward,self.treasure,self.box,self.leaf = self.index.by_key["east"].values()
        self.book.select_layers(["hg","cr","ck"])
        self.r = Reading("mini",1.,Pose("east",1.7,290.-2048*1.7,246.-2048*1.7),
                         self.guard.xy,(3840,2160),1.,hwnd=44)
        self.time = 1.

    def step(self,spot=None,dt=.11,at=None,**kwargs):
        self.time += dt
        icons = (IconObservation(spot.key,"checked",at or spot.xy),) if spot else ()
        r = replace(self.r,stamp=self.time,icons=kwargs.pop("icons",icons),**kwargs)
        return self.book.ingest(r)

    def lock(self):
        self.assertFalse(self.step())
        self.assertFalse(self.step())
        self.assertEqual(self.book.confirmable(self.book.previous),self.guard)

    def test_three_consecutive_frames_record_each_distinct_matched_stop(self):
        self.lock()
        b = self.book
        plan = layout(b.previous,b)
        self.assertEqual(plan.guide.kind,"tent")
        self.assertIn("綠勾",plan.mark_mode)
        self.assertIn("完成請按 O",plan.toast)
        self.assertIn(self.guard.key,[p.key for p in plan.pins if p.kind=="tent" and p.anchor])
        self.assertFalse(self.step(self.guard))
        self.assertIn("正在確認",b.manual_prompt(b.previous))
        self.assertFalse(self.step(self.guard))
        self.assertFalse(self.step())
        self.assertIn("完成請按 O",b.manual_prompt(b.previous))
        self.assertFalse(self.step(self.guard))
        self.assertFalse(self.step(self.guard))
        self.assertEqual(self.step(self.guard),[self.guard.key])
        self.assertFalse(b.confirm_manual(b.previous))
        self.assertFalse(self.step())
        self.assertEqual(b.locked,self.reward)
        for i in range(2):
            self.assertFalse(self.step(self.reward,at=self.guard.xy))
        self.assertEqual(self.step(self.reward,at=self.guard.xy),[self.reward.key])
        self.assertFalse(b.confirm_manual(b.previous))
        self.assertEqual(b.count("east"),(2,3))
        self.assertFalse(self.step())
        self.assertFalse(self.step(self.treasure))
        self.assertFalse(self.step(self.treasure))
        self.assertEqual(self.step(self.treasure),[self.treasure.key])
        self.assertEqual(b.count("east"),(3,3))

    def test_cannot_spend_stale_interrupted_or_foreign_evidence(self):
        self.lock()
        for i in range(4):
            self.assertFalse(self.step(self.reward))
            self.assertFalse(self.step(self.guard,at=self.treasure.xy))
            self.assertFalse(self.step(self.guard,pose=replace(self.r.pose,quality=.36)))
        for kwargs in (dict(dt=.42),dict(mode="map"),dict(hwnd=77),dict(mode="mini_lost",pose=None),
                       dict(size=(1280,720)),dict(player=(1352.,2022.))):
            self.assertFalse(self.step())
            self.assertFalse(self.step(self.guard))
            self.assertFalse(self.step(self.guard))
            self.assertFalse(self.step(self.guard,**kwargs))
            self.assertFalse(self.step(self.guard))
        self.assertEqual(self.book.count("east"),(0,3))

    def test_cannot_confirm_on_frozen_timestamps_or_short_burst(self):
        self.lock()
        for dt in (.02,.02,.02,0.,.02,.02,.02):
            self.assertFalse(self.step(self.guard,dt=dt))
        self.assertEqual(self.book.count("east"),(0,3))

    def test_pause_switch_and_unselected_targets(self):
        self.lock()
        self.step(self.guard)
        self.step(self.guard)
        self.book.set_running(False)
        self.assertFalse(self.step(self.guard))
        self.book.set_running(True)
        self.assertFalse(self.step(self.guard))
        self.assertFalse(self.step(self.guard))
        self.book.select_layers(["box"])
        for i in range(5):
            self.assertFalse(self.step(self.guard))
            self.assertFalse(self.step(self.box))
        self.assertEqual(self.book.locked,self.box)
        self.assertFalse(self.step(self.guard))
        self.assertFalse(self.step(self.guard))
        self.assertEqual(self.step(self.guard),[self.guard.key])
        self.assertEqual(self.book.confirmable(self.book.previous),self.box)
        self.assertEqual(self.book.confirm_manual(self.book.previous),self.box)
        self.assertIn(self.guard.key,self.book.zones["east"]["checked"])

    def test_one_tent_checks_both_even_while_patrolling_stars(self):
        b = self.book
        b.set("mode","stars")
        self.step()
        marks = tuple(IconObservation(s.key,"checked",self.guard.xy) for s in
                      (self.guard,self.guard,self.reward,self.box,self.treasure))
        self.assertFalse(self.step(icons=marks))
        self.assertFalse(self.step(icons=marks))
        self.assertEqual(self.step(icons=marks),[self.guard.key,self.reward.key])
        self.assertFalse(self.step(icons=marks))
        self.assertEqual(set(b.zones["east"]["checked"]),{self.guard.key,self.reward.key})
        self.assertEqual(b.settings["mode"],"stars")
        self.assertIsNone(b.locked)

    def test_automatic_gathering_continues_but_cannot_undo_a_checked_tent(self):
        b = self.book
        b.select_layers(["hg","leaf"])
        self.step()
        self.assertEqual(self.step(),[self.leaf.key])
        self.step(self.guard)
        self.step(self.guard)
        self.assertEqual(self.step(self.guard),[self.guard.key])
        b.undo("east")
        b.reset("east")
        self.assertEqual(b.locked_in_layer("east","hg"),{self.guard.key})
        self.assertFalse(b.locked_in_layer("west","hg"))
        self.assertTrue(b.reset_layer("east","hg",{self.guard.key}))
        for i in range(7):
            self.step(self.guard)
        self.assertFalse(b.locked_in_layer("east","hg"))
        self.step(player=(2200.,2048.))
        self.step(player=(2200.,2048.))
        self.step()
        self.step()
        for i in range(3):
            self.step(self.guard)
        self.assertEqual(b.locked_in_layer("east","hg"),{self.guard.key})

    def test_confirmed_guard_survives_reload_without_saving_camera_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.book = Book(root,self.index)
            self.book.select_layers(["hg"])
            self.lock()
            for i in range(3):
                self.step(self.guard)
            b = Book(root,self.index)
            self.assertEqual(b.locked_in_layer("east","hg"),{self.guard.key})
            self.assertIsNone(b.previous)
            self.assertFalse(b.undo("east"))
            self.assertFalse(set(p.name for p in root.iterdir())-{"progress.json","previous.json"})
