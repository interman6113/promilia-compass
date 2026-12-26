"""Solver, special-board isolation and template-free image recognition."""
from collections import deque
from copy import deepcopy
from dataclasses import replace
import random
import unittest

import cv2 as cv
import numpy as np

from atlas import Pose, Reading
from linkup import Board, COLS, ROWS, PairReader, geometry, paths, recommend, solve
from overlay import layout
from progress import Book
from test_layers import sample_index


# Only the equivalence classes of a full layout; no artwork or screenshots.
FULL = ((0,58,80,86),(1,69,79,87),(2,18,33,51),(3,56,67,78),
        (4,10,24,30),(6,14,48,85),(7,12,35,73),(8,42,77,83),
        (9,29,34,81),(13,23,37,75),(19,40,52,68),(20,53,57,62),
        (25,47,63,74),(31,36,44,54),(39,41,45,46),(43,50,64,84))


def can_link(a,b,occupied,cols=COLS,rows=ROWS):
    """Independent ray search. At most three straight segments."""
    target=divmod(b,cols)
    todo=deque([(divmod(a,cols),0)])
    seen=set()
    while todo:
        (r,c),cost=todo.popleft()
        if cost==3 or (r,c) in seen:
            continue
        seen.add((r,c))
        for dr,dc in ((0,1),(0,-1),(1,0),(-1,0)):
            y,x=r+dr,c+dc
            while -1<=y<=rows and -1<=x<=cols:
                if (y,x)==target:
                    return True
                if 0<=y<rows and 0<=x<cols and y*cols+x in occupied:
                    break
                todo.append(((y,x),cost+1))
                y,x=y+dr,x+dc
    return False


def fixture(cols=COLS,rows=ROWS,sparse=False):
    # UI anchors and coloured geometric test shapes only.
    a=np.zeros((1080,1920,3),np.uint8)
    a[175:895,516:1405]=(120,173,202)
    a[129:173,776:1144]=(100,166,241)
    a[136:164,896:1018]=255
    cards=[(rows-2,cols-1,2),(rows-1,cols-1,2)]
    if not sparse:
        cards+=[(0,0,0),(0,4,0),(2,0,1),(2,2,1)]
    for r,c,j in cards:
        x=round(567.5+(c+(COLS-cols)*.5)*78.25)
        y=round(261.5+(r+(ROWS-rows)*.5)*78.25)
        face=a[y-35:y+35,x-35:x+35]
        face[:]=(158,207,115) if r==c==0 else (245,255,255)
        if not j:
            cv.circle(face,(35,35),17,(32,37,47),-1)
        elif j==1:
            cv.rectangle(face,(14,28),(56,42),(30,42,110),-1)
        else:
            cv.rectangle(face,(28,14),(42,56),(25,75,67),-1)
    return a


class Connect(unittest.TestCase):
    def test_clearance_matches_three_segment_search(self):
        rng=random.Random(203)
        for _ in range(500):
            cols,rows=rng.choice((10,11)),rng.choice((7,8))
            points=rng.sample(range(rows*cols),rng.randrange(2,rows*cols+1))
            a,b=points[:2]
            mask=sum(1<<i for i in points)
            possible=[m for m in paths(a,b,cols,rows) if not m.clearance & mask]
            self.assertEqual(bool(possible),can_link(a,b,set(points),cols,rows))
            for m in possible:
                self.assertLessEqual(m.turns,2)
                self.assertEqual(m.points[0],divmod(a,cols))
                self.assertEqual(m.points[-1],divmod(b,cols))
                for (r,c),(y,x) in zip(m.points,m.points[1:]):
                    self.assertNotEqual(r==y,c==x)

    def test_only_the_outside_lane_is_free(self):
        board=((0,4),(1,),(2,),(3,),(11,),(15,))
        moves,full=recommend(board)
        self.assertFalse(full)
        self.assertEqual(len(moves),1)
        self.assertEqual(moves[0].points,((0,0),(-1,0),(-1,4),(0,4)))

    def test_solve_and_display_only_independent_pairs(self):
        left={i for g in FULL for i in g}
        order=solve(FULL)
        self.assertEqual(len(order),32)
        for m in order:
            self.assertTrue(any(set(m.pair)<=set(g) for g in FULL))
            self.assertTrue(can_link(*m.pair,left))
            left.difference_update(m.pair)
        self.assertFalse(left)
        # Follow the third hint first, then always take the last of up to three.
        groups,previous=FULL,()
        while groups:
            moves,full=recommend(groups,previous)
            self.assertTrue(full)
            self.assertTrue(1<=len(moves)<=3)
            self.assertEqual(len({i for m in moves for i in m.pair}),2*len(moves))
            left={i for g in groups for i in g}
            for m in moves:
                self.assertTrue(can_link(*m.pair,left))
            previous=tuple(m.pair for m in moves)
            groups=tuple(tuple(i for i in g if i not in moves[-1].pair) for g in groups)
            groups=tuple(g for g in groups if g)

    def test_no_pair_through_blocked_cells(self):
        board=((12,14),)+tuple((i,) for i in (1,11,13,23))
        self.assertEqual(recommend(board),((),False))

    def test_clock_rails_and_selection_at_multiple_scales(self):
        f=fixture()
        reader=PairReader()
        for w in (1280,1920,3840):
            a=cv.resize(f,(w,w*9//16))
            a=cv.cvtColor(a,cv.COLOR_BGR2BGRA)
            self.assertIsNotNone(geometry(a))
            reader.clear()
            self.assertFalse(reader.read(a,2.).moves)
            b=reader.read(a,2.11)
            self.assertTrue(b.complete)
            self.assertEqual(b.count,6)
            self.assertEqual({m.pair for m in b.moves},{(0,4),(22,24),(76,87)})
            self.assertIsNone(reader.read(np.zeros_like(a),2.22))
        f[175:895]=0
        self.assertIsNone(geometry(f))

    def test_removed_faces_are_no_longer_suggested(self):
        reader=PairReader()
        f=fixture()
        reader.read(f,1.)
        self.assertEqual(reader.read(f,1.11).count,6)
        f[216:310,521:925]=(120,173,202)
        for cx in (568,881):
            cv.circle(f,(cx,261),34,(101,215,255),-1)
            cv.circle(f,(cx,261),24,(250,254,255),-1)
        for t in (1.22,1.33):
            b=reader.read(f,t)
            self.assertEqual(b.count,4)
            self.assertEqual({m.pair for m in b.moves},{(22,24),(76,87)})

    def test_half_pitch_shift_and_last_pair_after_level_change(self):
        reader=PairReader()
        stamp=0.
        for w in (1280,1920,3840):
            scale=w/1920
            for cols,rows in ((11,8),(10,8),(11,7),(10,7)):
                for sparse in (False,True):
                    with self.subTest(width=w,cols=cols,rows=rows,sparse=sparse):
                        a=cv.resize(fixture(cols,rows,sparse),(w,w*9//16))
                        stamp+=.25
                        b=reader.read(a,stamp)
                        if not sparse:
                            self.assertFalse(b.moves)
                        b=reader.read(a,stamp+.11)
                        self.assertEqual((b.cols,b.rows),(cols,rows))
                        self.assertAlmostEqual(b.left/scale,567.5+(COLS-cols)*39.125,delta=2.5)
                        self.assertAlmostEqual(b.top/scale,261.5+(ROWS-rows)*39.125,delta=2.5)
                        self.assertEqual(b.count,2 if sparse else 6)
                        self.assertTrue(b.complete)
                        self.assertEqual(len(b.moves),1 if sparse else 3)
                        self.assertIn(((rows-2,cols-1),(rows-1,cols-1)),[m.points for m in b.moves])

    def test_right_edge_path_uses_current_grid_width(self):
        # IDs 9 and 29 are on the rightmost column of a ten-column board.
        groups=((9,29),(8,),(19,),(28,))
        moves,_=recommend(groups,cols=10,rows=8)
        self.assertEqual(moves[0].points,((0,9),(0,10),(2,10),(2,9)))

    def test_pairing_never_changes_map_progress(self):
        book=Book(index=sample_index())
        book.select_layers(["a"])
        spot=book.pending("east")[0]
        mini=Reading("mini",1.,Pose("east",1.,0.,0.),spot.xy,(1920,1080),.5)
        book.ingest(mini)
        book.ingest(replace(mini,stamp=1.13))
        self.assertTrue(book.locked)
        before=deepcopy(book.zones)
        moves,_=recommend(FULL)
        board=Board(567,261,78.25,64,moves,True,True)
        r=Reading("pairs",2.,size=(1920,1080),board=board)
        self.assertFalse(book.ingest(r))
        self.assertFalse(book.previous or book.stable or book.confirmable(r))
        self.assertEqual(before,book.zones)
        plan=layout(r,book)
        self.assertEqual(plan.board,board)
        self.assertFalse(plan.pins or plan.guide or plan.front or plan.patrol)
        for key in ("pairs","overlay"):
            book.set(key,False)
            self.assertIsNone(layout(r,book))
            book.set(key,True)
        book.set_running(False)
        self.assertIsNone(layout(r,book))
        book.set_running(True)
        self.assertFalse(book.ingest(replace(mini,stamp=2.1)))
        self.assertFalse(book.stable)
        self.assertEqual(before,book.zones)


if __name__=="__main__":
    unittest.main()
