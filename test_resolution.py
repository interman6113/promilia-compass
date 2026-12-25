"""Offline scale and display-transition checks, using no game or progress data."""
from dataclasses import replace
import unittest

import cv2 as cv
import numpy as np

from atlas import Pose,Reading,REGIONS
from hudscale import Labels
from overlay import layout
from progress import Book


class Resolution(unittest.TestCase):
    def setUp(self):
        self.labels=Labels()
        self.img=np.full((484,690,3),48,np.uint8)
        for ref,cx,_ in self.labels.refs:
            stamp=cv.resize(ref,(2*ref.shape[1],36))
            xy=2*cx-ref.shape[1]
            self.img[147:183,xy:xy+stamp.shape[1]]=np.maximum(48,stamp)[:,:,None]

    def test_independent_interface_size(self):
        for width,height in [(1280,720),(1366,768),(1920,1080),(2560,1440),(3840,2160),
                             (1920,1200),(3440,1440)]:
            for gain in (.8,.9,1.,1.12,1.25):
                with self.subTest(size=(width,height),gain=gain):
                    s=min(width/3840.,height/2160.)
                    expected=s*gain
                    crop=cv.resize(self.img,None,fx=expected,fy=expected,interpolation=cv.INTER_AREA)
                    frame=np.zeros((height,width,3),np.uint8)
                    frame[:len(crop),:crop.shape[1]]=crop
                    scale=self.labels.locate(frame,[s],True)
                    self.assertIsNotNone(scale)
                    self.assertLess(abs(scale/expected-1),.012)

    def test_single_label_rejected(self):
        frame=np.zeros((1080,1920,3),np.uint8)
        frame[:242,:345]=cv.resize(self.img,(345,242))
        frame[:,170:]=0
        self.assertIsNone(self.labels.locate(frame,[.5],True))
        self.assertIsNone(self.labels.locate(np.zeros_like(frame),[.5],True))

    def test_no_path_across_display_change(self):
        b=Book()
        n="east"
        pt=REGIONS[n].base[4]
        r=Reading("mini",10.,Pose(n,1.,0.,0.),pt.xy,(3840,2160),1.)
        self.assertFalse(b.ingest(r))
        r=replace(r,size=(1280,720),hud=1/3,stamp=10.14)
        self.assertFalse(b.ingest(r))
        r=replace(r,hud=.4,stamp=10.28)
        self.assertFalse(b.ingest(r))
        self.assertEqual(b.ingest(replace(r,stamp=10.42)),[pt.key])
        self.assertEqual(b.count(n)[0],1)

    def test_hd_text_does_not_change_coordinates(self):
        n="east"
        b=Book()
        pt=REGIONS[n].base[4]
        pos=(pt.x+42.,pt.y)
        results=[]
        for width,height in ((1280,720),(1920,1080),(3840,2160)):
            scale=width/3840.
            pose=Pose(n,1.76*scale,(290-1.76*pos[0])*scale,(246-1.76*pos[1])*scale)
            r=Reading("mini",1.,pose,pos,(width,height),scale)
            plan=layout(r,b)
            if width==1280:
                self.assertGreater(plan.label_scale,1.3)
            else:
                self.assertEqual(plan.label_scale,1.)
            results.append((plan.pins,plan.guide))
        self.assertTrue(results[0][0])
        self.assertEqual(results[0],results[1])
        self.assertEqual(results[1],results[2])


if __name__=="__main__":
    unittest.main()
