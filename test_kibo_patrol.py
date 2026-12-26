"""Regression tests for coverage, automatic guidance and per-route progress."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from atlas import REGIONS
from kibo_patrol import (PLAN_RADIUS, SCAN_RADIUS, Plan, fingerprint, in_range,
                         load_plan, locations, project, validate)
from layers import Catalog, INDEX, catalog
from overlay import layout
from patrol import Patrol
from progress import Book
from test_layers import reading, sample_index


def square(zone="east"):
    scale = REGIONS[zone].units
    nodes = np.array([[0,0],[360,0],[360,360],[0,360],[0,0]])*scale + 1200
    points = np.array([[22,-89],[140,20],[360,370],[-70,95]])*scale + 1200
    return Plan(fingerprint(points, nodes, scale), nodes, points)


def follow(test, trail, start, radius, step):
    """Verify the whole simulated flight independently of the contact mask."""
    trail.restore([])
    here = np.array(start, dtype=float)
    trace = [here]
    trail.sweep(here, here, radius)
    for _ in range(4000):
        target = trail.aim(tuple(here), radius)
        if target is None:
            break
        delta = target.xy - here
        new = here + delta * min(1., step*trail.units/max(.001, np.linalg.norm(delta)))
        trail.sweep(here, new, radius)
        here = new
        trace.append(here)
    test.assertTrue(trail.done)
    test.assertTrue(trail.contacts.seen.all())
    test.assertEqual(trail.label, "100%")
    test.assertEqual(trail.saved, [[0,len(trail.mask)]])
    a = np.asarray(trace[:-1])
    edge = np.diff(trace, axis=0)
    for points in np.array_split(trail.contacts.points, 10):
        if not len(points):
            continue
        delta = points[:, None] - a
        fraction = np.sum(edge * delta, axis=2) / np.maximum(1e-12, np.sum(edge**2, axis=1))
        diff = delta - np.clip(fraction, 0., 1.)[..., None]*edge
        nearest = np.linalg.norm(diff, axis=2).min(axis=1)
        test.assertLessEqual(nearest.max()/trail.units, SCAN_RADIUS + 1e-7)


class Geometry(unittest.TestCase):
    def test_exact_projection_and_boundary(self):
        nodes = np.array([[0.,0.],[400.,0.],[400.,300.]])
        points = np.array([[220.,100.],[500.,200.],[500.01,250.],[-3.,4.]])
        d2, arc, feet = project(points, nodes)
        np.testing.assert_allclose(np.sqrt(d2), [100.,100.,100.01,5.])
        np.testing.assert_allclose(arc, [.55, 1+2/3, 1+5/6, 0.])
        np.testing.assert_allclose(feet, [[220,0],[400,200],[400,250],[0,0]])
        np.testing.assert_array_equal(in_range(points, nodes[1], nodes[2], 100),
                                      [False, True, False, False])
        self.assertTrue(in_range(points[0], feet[0], feet[0], 100))

    def test_index_and_route_must_match(self):
        p = square()
        scale = REGIONS["east"].units
        record = {"nodes":p.nodes.tolist(),"key":p.key}
        self.assertEqual(validate(record, p.points, scale).key, p.key)
        with self.assertRaises(ValueError):
            validate(record, p.points + 1, scale)
        far = p.points + 2000
        record["key"] = fingerprint(far, p.nodes, scale)
        with self.assertRaises(ValueError):
            validate(record, far, scale)
        record["nodes"] = [[0,0],[0,0],[300,0],[0,0]]
        with self.assertRaises(ValueError):
            validate(record, p.points, scale)
        self.assertIsNone(load_plan("west", Catalog()))
        self.assertFalse(Book(index=sample_index()).patrol["east"].plan_id)

    def test_corner_and_scan_only_progress(self):
        trail = Patrol("east", square())
        pos = trail.nodes[0] + [0., 70*trail.units]
        trail.sweep(pos, pos, 100)
        self.assertTrue(trail.mask[trail.contacts.foot[0]])
        self.assertFalse(trail.contacts.seen[0])
        trail.restore([[0, len(trail.mask)]], scanned="invalid")
        self.assertEqual(trail.label, "100%")
        self.assertEqual(trail.remaining, 0.)
        self.assertTrue(trail.touchup)
        self.assertFalse(trail.done)
        self.assertEqual(trail.aim(tuple(pos),100).title, "補巡外側")
        for point in trail.contacts.points:
            self.assertTrue(trail.sweep(point, point, 100))
        self.assertTrue(trail.done)
        self.assertIsNone(trail.aim(pos, 100))

    def test_closed_seam_and_arbitrary_approach(self):
        trail = Patrol("east", square())
        trail.edit(0, 40, True)
        self.assertTrue(trail.mask[-1] and trail.contacts.seen[0])
        trail.edit(len(trail.mask)-1, 50, False)
        self.assertFalse(trail.mask[0] or trail.contacts.seen[0])
        for radius in (10, 30, 70, 100):
            follow(self, trail, trail.nodes[0] + 70, radius, 12)


class State(unittest.TestCase):
    n = "east"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.index = sample_index()
        fake = patch("progress.load_plan", side_effect=lambda zone, index: square(zone))
        fake.start()
        self.addCleanup(fake.stop)

    def open(self):
        return Book(self.root, self.index)

    def visit(self, b, point, stamp=1.):
        b.ingest(reading(tuple(point), stamp))
        b.ingest(reading(tuple(point), stamp + .15))

    def test_preserve_legacy_progress_and_undo_after_mixed_reset(self):
        old = {"format":1, "settings":{"mode":"all"},
               "zones":{"east":{"patrol_round":4, "swept":[[3,45]]}, "west":{}}}
        (self.root/"progress.json").write_text(json.dumps(old), "utf8")
        b = self.open()
        n = self.n
        self.assertFalse(b.patrol[n].saved)
        self.assertEqual(b.star_data(n)["patrol_round"], 1)
        target = b.catalog.daily(n)[0]
        b.toggle(n,target.key)
        b.toggle(n,REGIONS[n].base[0].key)
        self.visit(b,b.patrol[n].nodes[0])
        before = b.patrol[n].snapshot()
        self.assertTrue(b.patrol[n].contacts.seen.any())
        b.reset(n)
        b.set("kibo_route",False)
        b = self.open()
        self.assertEqual(b.patrol[n].saved, [[3,45]])
        self.assertEqual(b.star_data(n)["patrol_round"], 4)
        self.assertTrue(b.undo(n))
        self.assertEqual(b.count(n)[0], 2)
        self.assertEqual(b.patrol[n].saved, [[3,45]])
        b.set("mode","stars")
        self.assertFalse(b.can_undo(n))
        b.set("kibo_route",True)
        b = self.open()
        self.assertEqual(b.star_data(n)["patrol_round"], 2)
        self.assertFalse(b.patrol[n].contacts.seen.any())
        self.assertTrue(b.undo(n))
        self.assertEqual(b.patrol[n].snapshot(), before)
        self.assertFalse(b.can_undo(n))

    def test_split_eggs_and_stars_then_resume_correct_loop(self):
        b = self.open()
        n = self.n
        self.visit(b,b.patrol[n].nodes[0])
        before = b.patrol[n].snapshot()
        b.toggle(n,REGIONS[n].base[2].key)
        b.reset(n)
        b.set("kibo_route",False)
        self.assertTrue(b.undo(n))
        self.assertEqual(b.count(n)[0], 1)
        self.assertFalse(b.patrol[n].saved)
        b.set("mode","stars")
        b.set("kibo_route",True)
        b = self.open()
        self.assertTrue(b.undo(n))
        self.assertEqual(b.patrol[n].snapshot(), before)
        self.assertFalse(b.can_undo(n))

    def test_undo_an_edit_keeps_new_flight_progress(self):
        b = self.open()
        n = self.n
        b.set("mode","stars")
        self.assertTrue(b.edit_patrol(n, 0, True))
        self.visit(b,b.patrol[n].nodes[2])
        b.save()
        b = self.open()
        p = b.patrol[n]
        self.assertTrue(p.contacts.seen[0] and p.contacts.seen[2])
        self.assertTrue(b.undo(n))
        self.assertFalse(p.contacts.seen[0])
        self.assertTrue(p.contacts.seen[2])
        self.assertFalse(p.mask[0])
        self.assertTrue(p.mask[p.contacts.foot[2]])
        self.assertEqual(self.open().patrol[n].snapshot(), p.snapshot())

    def test_other_exploration_and_teleport_never_scan(self):
        b = self.open()
        n = self.n
        b.select_layers(["d"])
        b.set("kibo_route",False)
        b.set("kibo_route",True)
        self.visit(b,square().nodes[0])
        self.assertNotIn("patrol", b.__dict__)
        b.set("mode","stars")
        p = b.patrol[n]
        b.ingest(reading(tuple(p.nodes[0]),2.))
        b.ingest(reading(tuple(p.nodes[2]),2.12))
        self.assertFalse(p.saved or p.contacts.seen.any())
        b.ingest(reading(tuple(p.nodes[2]),2.24))
        self.assertTrue(p.contacts.seen[2])
        self.assertFalse(p.contacts.seen[0])

    def test_auto_paint_primary_points_then_handoff_and_touchup(self):
        b = self.open()
        n = self.n
        b.set("mode","all")
        p = b.patrol[n]
        self.visit(b,p.nodes[0])
        self.assertTrue(p.contacts.seen[0])
        r = reading(tuple(p.nodes[0]))
        self.assertNotEqual(layout(r,b).guide.kind,"patrol")
        b._check(n,[s.key for s in b.pending(n)])
        self.assertEqual(layout(r,b).guide.kind,"patrol")
        p.restore([[0,len(p.mask)]])
        ui = layout(r,b)
        self.assertEqual(ui.star_count,"100%")
        self.assertEqual(ui.guide.title,"補巡外側")


@unittest.skipUnless(INDEX.is_file(), "requires the optional local map index")
class InstalledCoverage(unittest.TestCase):
    def test_entire_local_distribution_and_real_navigation(self):
        index = catalog()
        for n, region in REGIONS.items():
            p = Book(index=index).patrol[n]
            self.assertTrue(p.plan_id)
            self.assertEqual(len(p.contacts.points),len(locations(index,n)))
            self.assertLess(p.total,Patrol(n).total)
            for spot in index.by_key[n].values():
                if spot.kind in ("kibo","boss"):
                    d2, _, _ = project(np.array([spot.xy]), p.nodes)
                    self.assertLessEqual(np.sqrt(d2[0])/region.units, PLAN_RADIUS)
            for start, radius, step in ((p.nodes[0],100,12), ((2048,2048),10,25)):
                with self.subTest(zone=n,radius=radius,step=step):
                    follow(self,p,start,radius,step)
