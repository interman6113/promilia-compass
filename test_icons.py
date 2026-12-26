"""Offline tests for passing puzzle icons. No real progress or game assets."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import cv2 as cv
import numpy as np

from atlas import ELEMENT_LAYERS, FACE_LAYERS, IconObservation, Pose, Reading, REGIONS
from layers import Catalog, DAILY
from map_icons import MiniIcons, face_state, observe_face
from overlay import layout
from progress import Book
from test_tent import sample_tile


def terrain():
    y,x=np.indices((72,72))
    t=np.empty((72,72,3),np.uint8)
    t[:]=(52,92,38)
    t[:,:,1]=80+(x+y)//3
    return t


def face(layer):
    """Independent schematic white faces on textured terrain."""
    t=terrain()
    white=(240,245,238)
    if layer=="wu":
        cv.rectangle(t,(24,29),(47,52),white,-1)
        for a in (24,47):
            cv.fillConvexPoly(t,np.int32([(a,16),(a,36),(35,31)]),white)
    else:
        cv.circle(t,(36,42),15,white,-1)
        for a in (30,42):
            cv.ellipse(t,(a,25),(6,9),-38 if a<36 else 38,0,360,white,-1)
    for a in (30,42):
        cv.circle(t,(a,38 if layer=="wu" else 42),3,(47,83,39),-1)
    return t


def index():
    kinds={"wu":["puzzle","烏咪"],"pw":["puzzle","木屬性解謎"],
           "h3":["challenge","淨化蘇亞化污染源"],"cr":["chest","挑戰獎勵寶箱"],
           "h31":["challenge","深藏器中・烏咪"],"box":["chest","一般寶箱"],
           DAILY:["chest","每日寶箱"]}
    rows=[["wu",80,0,"long"],["pw",-80,0,"round"],["h3",0,96,"tent"],
          ["cr",6,96,"reward"],["h31",0,-96,"jar"],["box",0,0,"ordinary"],
          [DAILY,0,0,"day"]]
    return Catalog({"format":1,"kinds":kinds,"zones":{n:rows for n in REGIONS}})


def reading(hud=1.,zone="east"):
    s=hud*1.75
    return Reading("mini",1.,Pose(zone,s,hud*289.5-2048*s,hud*245.5-2048*s),
                   (2048.,2048.),(round(3840*hud),round(2160*hud)),hud,hwnd=32)


def place(frame,r,spot,tile):
    side=round(len(tile)*r.hud)
    x,y=(round(d-side/2+.5) for d in r.pose.screen(*spot.xy))
    frame[y:y+side,x:x+side,:3]=cv.resize(tile,(side,side),interpolation=cv.INTER_AREA)


class FaceVision(unittest.TestCase):
    def test_shape_or_clear_terrain_all_scales(self):
        self.assertEqual(len(ELEMENT_LAYERS),9)
        for layer in FACE_LAYERS:
            for side in (24,36,48,72):
                for tile,expected in ((face(layer),"visible"),(terrain(),"clear")):
                    at_scale=cv.resize(tile,(side,side),interpolation=cv.INTER_AREA)
                    self.assertEqual(face_state(cv.resize(at_scale,(72,72)),layer),expected)

    def test_unknown_pixels_cannot_be_treated_as_absence(self):
        for layer in ("wu","pw"):
            fragment=terrain()
            fragment[32:46,24:35]=228
            for tile in (fragment,face("wu" if layer=="pw" else "pw"),
                         np.full_like(fragment,87),terrain()//5,terrain()+114,
                         cv.resize(sample_tile(),(72,72))):
                self.assertNotEqual(face_state(tile,layer),"clear")

    def test_nearby_outlines_do_not_mask_clear_ground_or_excuse_central_obstructions(self):
        # The outside edges of a marker above and another below the target
        # can enter the crop without touching the face's actual location.
        for layer in ("pw","wu"):
            ground=terrain()
            half=terrain()
            half[36:]=face(layer)[36:]
            fragment=terrain()
            fragment[36:40,32:36]=240
            colour=terrain()
            colour[31:40,31:40]=(88,251,250)
            flat=np.full_like(ground,(39,85,51))
            samples=[(ground,"clear"),(face(layer),"visible"),(half,None),
                     (fragment,None),(colour,None),(flat,None)]
            for tile,expected in samples:
                tile[9:14,9:26]=240
                tile[55:61,49:62]=240
                for side in (24,36,48,72):
                    with self.subTest(layer=layer,expected=expected,side=side):
                        small=cv.resize(tile,(side,side),interpolation=cv.INTER_AREA)
                        self.assertEqual(face_state(cv.resize(small,(72,72)),layer),expected)

    def test_partial_face_still_blocks_completion_after_small_projection_errors(self):
        for layer in ("wu","pw"):
            for dx,dy in ((-7,5),(6,-6),(0,0)):
                shifted=np.roll(face(layer),(dy,dx),axis=(0,1))
                for side in (24,36,48,72):
                    for half in (np.s_[:36],np.s_[36:],np.s_[:,:36],np.s_[:,36:]):
                        tile=terrain()
                        tile[half]=shifted[half]
                        small=cv.resize(tile,(side,side),interpolation=cv.INTER_AREA)
                        self.assertNotEqual(face_state(cv.resize(small,(72,72)),layer),"clear")

    def test_missing_catalog_offscreen_and_arrow_are_not_clear_ground(self):
        r=reading()
        frame=np.tile(terrain(),(7,9,1))
        spot=index().by_layer["east"]["wu"][0]
        self.assertFalse(MiniIcons(Catalog()).read(frame,r.pose,r.hud,r.player))
        self.assertIsNone(observe_face(frame,r.pose,r.hud,spot.xy,spot))
        self.assertIsNone(observe_face(frame[:180],r.pose,r.hud,r.player,spot))
        self.assertIsNone(observe_face(frame,replace(r.pose,quality=.48),r.hud,r.player,spot))
        self.assertIsNone(observe_face(frame,r.pose,r.hud,(2000.,2048.),spot))
        self.assertIsNone(observe_face(frame,r.pose,r.hud,(2019.,2048.),spot))

    def test_multiple_projected_crops_independent_of_selection(self):
        idx=index()
        reader=MiniIcons(idx)
        for region in REGIONS:
            umi,wood,challenge,reward,jar,box,_=idx.by_key[region].values()
            for hud in (1/3,.5,2/3,1.):
                with self.subTest(region=region,hud=hud):
                    r=reading(hud,region)
                    frame=np.zeros((500,660,4),np.uint8)
                    place(frame,r,umi,face("wu"))
                    place(frame,r,wood,terrain())
                    place(frame,r,challenge,sample_tile())
                    place(frame,r,jar,sample_tile(True,None))
                    obs=reader.read(frame,r.pose,r.hud,r.player)
                    self.assertEqual({o.key:o.state for o in obs},{
                        umi.key:"visible",wood.key:"clear",challenge.key:"checked",reward.key:"checked"})
                    self.assertTrue(all(not m.xy or REGIONS[region].metres(m.xy,challenge.xy)<2 for m in obs))


class IconProgress(unittest.TestCase):
    def setUp(self):
        self.idx=index()
        self.book=Book(index=self.idx)
        self.book.set("mode","stars")
        self.r=reading()
        self.t=1.
        self.umi,self.wood,self.tent,self.reward,self.jar,self.box,self.day=self.idx.by_key["east"].values()
        self.absent=IconObservation(self.umi.key,"clear")
        self.visible=IconObservation(self.umi.key,"visible")
        self.clear_wood=IconObservation(self.wood.key,"clear")
        self.checked=IconObservation(self.tent.key,"checked",self.tent.xy)

    def step(self,*obs,dt=.13,**changes):
        self.t+=dt
        return self.book.ingest(replace(self.r,icons=obs,stamp=self.t,**changes))

    def repeat(self,n,*obs,**changes):
        return [key for _ in range(n) for key in self.step(*obs,**changes)]

    def test_visible_then_disappears_or_already_clear_on_arrival(self):
        self.assertEqual(self.repeat(12,self.visible,self.clear_wood),[self.wood.key])
        self.assertEqual(self.repeat(4,self.absent),[])
        self.assertEqual(self.repeat(8,self.visible),[])
        self.assertEqual(self.repeat(6,self.absent),[self.umi.key])
        self.assertEqual(self.repeat(12,self.absent,self.clear_wood),[])
        self.assertFalse(self.book.locked)
        self.assertEqual(self.book.settings["mode"],"stars")
        self.assertEqual(self.book.zones["west"]["checked"],[])

    def test_requires_full_sustained_evidence_no_duplicates_or_jitter(self):
        self.step()
        self.assertFalse(self.repeat(10,self.absent,self.absent,dt=.04))
        self.assertFalse(self.step(self.visible))
        self.assertFalse(self.repeat(5,self.absent,dt=.25))
        self.assertFalse(self.step(self.absent,dt=.4))
        self.assertFalse(self.repeat(4,self.absent))
        self.assertEqual(self.step(self.absent),[self.umi.key])

    def test_uncertain_or_interrupted_sequences_never_count(self):
        self.step()
        for changes in (dict(mode="mini_lost",pose=None),dict(mode="map"),
                        dict(pose=replace(self.r.pose,quality=.49)),dict(size=(1920,1080)),
                        dict(hud=.8),dict(player=self.umi.xy),dict(hwnd=99),dict(dt=0.)):
            self.assertFalse(self.step())
            self.assertFalse(self.repeat(5,self.absent))
            self.assertFalse(self.step(self.absent,**changes))
            self.assertFalse(self.repeat(4,self.absent))
        self.book.set_running(False)
        self.assertFalse(self.repeat(16,self.absent))
        self.book.set_running(True)
        self.assertFalse(self.repeat(5,self.absent))
        self.assertFalse(self.repeat(10))
        self.assertEqual(self.book.zones["east"]["checked"],[])

    def test_jar_ordinary_chest_and_wrong_signal_never_marked(self):
        fake=(IconObservation(self.jar.key,"clear"),IconObservation(self.box.key,"clear"),
              IconObservation("w:missing","clear"),IconObservation(self.wood.key,"checked",self.wood.xy))
        self.assertFalse(self.repeat(12,*fake))

    def test_automatic_point_does_not_steal_unrelated_manual_target(self):
        b=self.book
        b.select_layers(["box"])
        self.assertEqual(self.repeat(12,self.absent,self.checked),[self.tent.key,self.umi.key])
        self.assertEqual(b.confirmable(b.previous),self.box)
        self.assertEqual(b.count("east"),(0,1))
        self.assertEqual(b.confirm_manual(b.previous),self.box)
        self.assertEqual(b.count("east"),(1,1))

    def test_manual_confirmation_works_before_or_during_evidence(self):
        b=self.book
        b.select_layers(["wu","pw"])
        self.repeat(3,self.visible)
        spot=b.confirmable(b.previous)
        self.assertIn(spot,(self.umi,self.wood))
        self.assertIn("圖示消失",layout(b.previous,b).mark_mode)
        self.assertIn("完成請按 O",b.manual_prompt(b.previous))
        mark=IconObservation(spot.key,"clear")
        self.assertFalse(self.repeat(5,mark))
        self.assertIn("正在確認",b.manual_prompt(b.previous))
        self.assertEqual(b.confirm_manual(b.previous),spot)
        self.assertIsNone(b.confirm_manual(b.previous))
        self.assertFalse(self.repeat(8,mark))
        self.assertEqual(b.count("east"),(1,2))

    def test_uncertain_crop_stops_counting_but_keeps_manual_key_available(self):
        b=self.book
        b.select_layers(["pw"])
        frame=np.zeros((500,660,4),np.uint8)
        tile=terrain()
        tile[32:45,30:45]=233
        place(frame,self.r,self.wood,tile)
        blocked=observe_face(frame,self.r.pose,self.r.hud,self.r.player,self.wood)
        self.assertEqual(blocked.state,"uncertain")
        self.assertFalse(self.repeat(6,self.clear_wood))
        self.assertFalse(self.repeat(10,blocked))
        self.assertIn("圖示不清",layout(b.previous,b).toast)
        for key in ("O","Ctrl + F10"):
            b.confirm_key=key
            self.assertIn(key,b.manual_prompt(b.previous))
        self.assertFalse(self.repeat(5,self.clear_wood))
        self.assertEqual(b.confirm_manual(b.previous),self.wood)
        self.assertFalse(self.repeat(9,self.clear_wood))
        self.assertEqual(b.count("east"),(1,1))

    def test_side_markers_allow_unselected_wood_to_finish_only_after_repeated_clear_views(self):
        reader=MiniIcons(self.idx)
        frame=np.zeros((500,660,4),np.uint8)
        tile=terrain()
        cv.circle(tile,(12,8),9,(248,249,244),2)
        cv.line(tile,(15,63),(52,63),(224,244,241),3)
        place(frame,self.r,self.wood,tile)
        place(frame,self.r,self.umi,face("wu"))
        obs=reader.read(frame,self.r.pose,self.r.hud,self.r.player)
        self.assertEqual({o.key:o.state for o in obs},{self.wood.key:"clear",self.umi.key:"visible"})
        self.assertFalse(self.repeat(6,*obs))
        self.assertEqual(self.repeat(6,*obs),[self.wood.key])
        self.assertEqual(self.book.settings["mode"],"stars")
        self.assertTrue(self.book.select_layers(["pw","wu"]))
        self.assertEqual(self.book.pending("east"),[self.umi])

    def test_daily_automatic_and_unselected_one_time_are_saved_separately(self):
        self.book.set("mode","daily")
        self.assertEqual(self.repeat(8,self.absent),[self.day.key,self.umi.key])
        self.assertEqual(self.book.count("east"),(1,1))
        self.book.undo("east")
        self.assertEqual(self.book.count("east"),(0,1))
        self.book.reset("east")
        self.assertEqual(self.book.zones["east"]["checked"],[self.umi.key])

    def test_nearby_explicit_reset_survives_reload_until_leaving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            b=self.book=Book(root,self.idx)
            b.set("mode","stars")
            self.assertEqual(set(self.repeat(10,self.absent,self.clear_wood)),{self.umi.key,self.wood.key})
            self.assertTrue(b.reset_layer("east","wu",{self.umi.key}))
            b=self.book=Book(root,self.idx)
            self.assertFalse(self.repeat(12,self.absent))
            self.assertEqual(b.zones["east"]["checked"],[self.wood.key])
            self.repeat(3,player=(1720.,2048.))
            self.assertEqual(self.repeat(12,self.absent),[self.umi.key])
            self.assertEqual(Book(root,self.idx).locked_in_layer("east","wu"),{self.umi.key})
