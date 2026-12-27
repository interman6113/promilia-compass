"""Guide logic and UI tests. Synthetic records work without the private wiki index."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from atlas import Reading
from feeding import create_reader
from guide_data import (FILE, Feeding, Guide, Slot, guide, code, effects, plain,
                        search_factor, search_pet, skill_text)
import guide_ui
from guide_ui import GuideWindow, FeedingUI, GuideBar, details_html, guide_bounds
from overlay import layout
from progress import Book


def sample():
    pets=[
        dict(id="500001",no=2,n="小風",k="小风",seriesK="風",fromK="大风",
             **{"from":"大風"},fromLv="20",fromMat=[dict(n="石",c=1)],
             work=["澆水"],el=["wind"],desc="左<br>右",traits=[dict(n="光",d="提升")],
             skills=[dict(n="微風",k="fixed",tpl="提高{0}%",lv=[[5],[10],[15],[20],[25]])],
             soul=["101",dict(n="迴響")]),
        dict(id="500002",no=1,n="大風",k="大风",seriesK="風"),
        dict(id="500003",no=3,n="同名"),
        dict(id="500004",no=3,n="同名",nx="A")]
    souls={"101":dict(st=[dict(rows=[],cum=[["攻擊","30"]]) for _ in range(5)],
                      full=[["攻擊","120"]],sk=4,echo=18,tot=[dict(n="錢",c=34000)])}
    factors=[
        dict(g="normal",n="耐力",t="stat",fx=["攻擊10%","攻擊20%","攻擊30%"],fruit="耐力之果"),
        dict(g="innate",n="堅持",t="trig",fx=["攻擊+1","攻擊+2","攻擊+3"],pet=["500001","小風"]),
        dict(g="flash",n="順風",t="trig",fx=["速度加倍"]),
        dict(g="neg",n="慢速",t="stat",fx=["降低速度"],pet=["599999",None]),
        dict(g="innate",n="天才",t="stat",fx=["施放技能"],top=1)]
    return dict(format=1,kibo=pets,souls=souls,factors=factors)


HIT=Feeding("小風","星彩",(Slot(0,"耐力","普通"),Slot(3,"耐力","卓越"),Slot(4,"順風","")))


class DataTests(unittest.TestCase):
    def test_categories_and_matching(self):
        g=Guide(sample())
        self.assertEqual(code(g.pets["500004"]),"3A")
        self.assertEqual([v["n"] for v in g.family(g.pets["500002"])],["小風","大風"])
        for key in ("小風","星彩小風","異色小風","小风","澆水","#2","500001"):
            self.assertTrue(search_pet(g.pets["500001"],key))
        self.assertTrue(search_factor(g.factors["耐力"],"攻擊 20"))
        self.assertTrue(search_factor(g.factors["耐力"],"之果"))
        self.assertTrue(search_factor(g.factors["堅持"],"小風"))
        self.assertFalse(search_factor(g.factors["慢速"],"None"))
        self.assertEqual(effects(g.factors["耐力"])[1],("優良","攻擊20%"))
        self.assertEqual(effects(g.factors["順風"]),(("單一效果","速度加倍"),))
        self.assertEqual(effects(g.factors["天才"])[0][0],"僅卓越")

    def test_markup_and_stages(self):
        g=Guide(sample())
        pet=g.pets["500001"]
        self.assertEqual(skill_text(pet["skills"][0],3),"提高15%")
        self.assertEqual(plain("甲<br/>[[乙|丙]]"),"甲\n丙")
        self.assertIn("34,000",details_html(g,pet,"soul",stage=5))
        self.assertIn("迴響 × 18",details_html(g,pet,"soul",stage=5))
        self.assertIn("Lv. 20",details_html(g,pet,"world"))
        self.assertIn("暫無",details_html(g,g.pets["500002"],"soul"))
        pet["desc"]='<img src="http://example.invalid/"> &lt;script&gt;'
        self.assertNotIn("<img",details_html(g,pet,"overview"))
        self.assertNotIn("<script",details_html(g,pet,"overview"))

    def test_optional_missing_or_invalid_data(self):
        with tempfile.TemporaryDirectory() as temp:
            f=Path(temp)/"unused.json"
            self.assertIsNone(guide(f))
            for i,contents in enumerate((b'{}',b'{"format":1}',b'not json',b'\xff')):
                path=f.with_name(str(i)+".json")
                path.write_bytes(contents)
                self.assertIsNone(guide(path))
        guide.cache_clear()
        obj=sample()
        obj["kibo"][0]["id"]="../path"
        with self.assertRaises(ValueError):
            Guide(obj)
        obj=sample()
        obj["factors"][0]["fx"]=["1","2"]
        with self.assertRaises(ValueError):
            Guide(obj)
        with patch("feeding.guide",return_value=None):
            self.assertIsNone(create_reader())
        with patch("feeding.guide",return_value=Guide(sample())):
            self.assertIsNone(create_reader())

    def test_feeding_resets_position_evidence_and_never_marks_points(self):
        b=Book()
        b.previous=object()
        b.stable=True
        r=Reading("feeding",time.monotonic(),size=(1280,720),feeding=HIT)
        with patch.object(b,"save") as save:
            self.assertFalse(b.ingest(r))
            self.assertIsNone(b.previous)
            self.assertFalse(b.stable)
            self.assertIsNone(layout(r,b))
            self.assertFalse(b.manual_prompt(r))
            save.assert_not_called()

    def test_box_on_scaled_or_secondary_display(self):
        for x,y,w,h,dpi in ((-1920,0,1920,1080,1.25),(100,40,1280,720,1),
                            (0,0,3840,2160,1.5),(5,20,2560,1440,1.25),(0,0,3440,1440,1.5)):
            bar,panel=guide_bounds((x,y,w,h),dpi)
            for left,top,width,height in (bar,panel):
                self.assertGreaterEqual(left,x)
                self.assertGreaterEqual(top,y)
                self.assertLessEqual(left+width,x+w)
                self.assertLessEqual(top+height,y+h)
            self.assertLess(bar[1]+bar[3],y+h/2-777*min(w/3840,h/2160))
            self.assertGreaterEqual(panel[2]/dpi,608)
            self.assertGreaterEqual(panel[3]/dpi,390)

    def test_letterboxed_toolbar_stays_with_stats(self):
        bar,_=guide_bounds((0,0,3440,1440),1.,((2/3)/1440,3000/3440,.5))
        self.assertLessEqual(abs(bar[0]+bar[2]-(3000-166*2/3)),1)
        self.assertEqual(Feeding(),Feeding(anchor=(1/2160,1.,.5)))

    @unittest.skipUnless(FILE.is_file(),"optional guide data")
    def test_private_index_can_render_all_entries(self):
        g=guide()
        self.assertTrue(g)
        self.assertGreater(len(g.pets),200)
        self.assertGreaterEqual(len(g.factors),100)
        for pet in g.pets.values():
            self.assertTrue(g.face(pet["id"]).startswith(b"\x89PNG"))
            for stage in range(6):
                self.assertTrue(details_html(g,pet,"soul",stage=stage))
            for level in range(1,6):
                self.assertNotIn("{0}",details_html(g,pet,"skills",level=level))
            self.assertTrue(details_html(g,pet,"overview"))
            self.assertTrue(details_html(g,pet,"world"))
        m=create_reader()
        self.assertIsNotNone(m)
        self.assertIsNone(m.read(np.zeros((720,1280,4),np.uint8)))
        self.assertIsNone(m.read(np.zeros((150,250,3),np.uint8)))
        # Title only is not enough to display the guide.
        frame=np.zeros((1080,1920,4),np.uint8)
        frame[15:40,94:194,:3]=m.title[:,:,None]
        self.assertIsNone(m.read(frame))
        frame[645:667,1739:1783,:3]=m.potential[:,:,None]
        self.assertEqual(m.read(frame),Feeding())


class GuideInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication(["TestGuide"])

    def setUp(self):
        src=sample()
        src["factors"].extend(dict(g="normal",n=f"測試{i}",t="stat",fx=["甲","乙","丙"])
                              for i in range(20))
        self.data=Guide(src)
        self.window=GuideWindow(self.data)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.resize(655,452)
        self.addCleanup(self.window.close)
        self.window.observe(HIT)
        self.window.choose("factors")
        self.window.show()
        self.app.processEvents()

    def click(self,widget):
        QTest.mouseClick(widget,Qt.LeftButton)
        self.app.processEvents()

    def test_all_qualities_on_open_and_single_effect_spans(self):
        g=self.window
        p=g.factors
        t=p.table
        self.assertEqual(t.rowCount(),len(self.data.factors))
        self.assertEqual([t.horizontalHeaderItem(i).text() for i in range(4)],
                         ["因子","普通","優良","卓越"])
        rows={i["n"]:r for r,i in enumerate(p.entries)}
        r=rows["耐力"]
        self.assertEqual([t.item(r,col).data(Qt.UserRole)[2] for col in range(4)],
                         [True,True,False,True])
        self.assertEqual(t.columnSpan(rows["順風"],1),3)
        self.assertEqual(t.columnSpan(rows["天才"],1),3)
        self.assertIn("僅卓越",t.item(rows["天才"],1).data(Qt.UserRole))
        self.assertEqual(t.horizontalHeader().length(),t.viewport().width())
        self.app.processEvents()  # Qt updates the scrollbar range after the header size.
        self.assertEqual(t.horizontalScrollBar().maximum(),0)
        self.click(p.groups.buttons["flash"])
        self.assertEqual(t.rowCount(),1)
        p.query.setText("找不到")
        self.assertEqual(t.rowCount(),0)
        self.assertTrue(p.empty.isVisible())
        self.click(g.tabs.buttons["pets"])
        self.click(g.tabs.buttons["factors"])
        self.assertEqual(p.query.text(),"")
        self.assertEqual(p.category,"")
        self.assertEqual(t.rowCount(),len(self.data.factors))
        self.assertEqual(t.verticalScrollBar().value(),0)

    def test_new_pet_keeps_filter_and_scroll_but_clears_old_matches(self):
        p=self.window.factors
        self.click(p.groups.buttons["normal"])
        p.query.setText("數值型")
        self.app.processEvents()
        t=p.table
        t.verticalScrollBar().setValue(190)
        self.assertEqual(t.verticalScrollBar().value(),190)
        self.window.observe(Feeding("大風"))
        self.app.processEvents()
        self.assertEqual(t.verticalScrollBar().value(),190)
        self.assertEqual(p.category,"normal")
        self.assertEqual(p.query.text(),"數值型")
        self.assertEqual(t.rowCount(),21)
        self.assertFalse(any(t.item(0,j).data(Qt.UserRole)[2] for j in range(4)))
        self.assertIn("未辨識到因子",self.window.status.text())

    def test_unknown_and_ambiguous_never_pick_random_pet(self):
        g=self.window
        self.click(g.tabs.buttons["pets"])
        p=g.pets
        self.assertEqual(p.selected,"500001")
        g.observe(Feeding("大風"))
        self.assertEqual(p.selected,"500002")
        g.observe(Feeding())
        self.assertFalse(p.selected)
        self.assertTrue(p.query.isVisible())
        g.observe(Feeding("同名"))
        self.assertFalse(p.selected)
        self.assertEqual(p.match_count,2)
        p.query.setText("3A")
        self.assertEqual(p.selected,"500004")
        g.observe(HIT)
        self.assertEqual(p.selected,"500004")
        self.click(p.live)
        self.assertEqual(p.selected,"500001")
        self.click(p.tabs.buttons["skills"])
        self.click(p.levels.buttons[5])
        self.assertIn("提高25%",p.body.toPlainText())
        self.click(p.tabs.buttons["soul"])
        self.click(p.stages.buttons[5])
        self.assertIn("迴響 × 18",p.body.toPlainText())
        QTest.keyClick(g,Qt.Key_Escape)
        self.assertFalse(g.isVisible())

    def test_standalone_guide_can_be_opened_without_capture(self):
        window=GuideWindow(self.data,self.window)
        self.addCleanup(window.close)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        with patch.object(window,"raise_"),patch.object(window,"activateWindow"):
            window.browse()
            self.app.processEvents()
            self.assertEqual(window.page,"factors")
            self.assertEqual(window.factors.table.rowCount(),len(self.data.factors))
            self.assertIsNone(window.observed)
            QTest.keyClick(window,Qt.Key_Escape)
            self.assertFalse(window.isVisible())
            self.assertTrue(self.window.isVisible())

    def test_wiki_is_opt_in_and_only_uses_catalog_id(self):
        g=self.window
        with patch.object(guide_ui.QDesktopServices,"openUrl") as visit:
            g.factors.query.setText("find me")
            g.observe(Feeding())
            g.observe(HIT)
            visit.assert_not_called()
            self.click(g.link)
            self.assertEqual(visit.call_args[0][0].toString(),guide_ui.SITE+"factors/")
            self.click(g.tabs.buttons["pets"])
            self.click(g.link)
            self.assertEqual(visit.call_args[0][0].toString(),guide_ui.SITE+"k/500001/")

    def controller(self):
        b=Book()
        ui=FeedingUI(b)
        ui.window=self.window
        self.window.hide()
        ui.bar=GuideBar(ui.open)
        ui.bar.setAttribute(Qt.WA_DontShowOnScreen)
        # A zero initial height prevents subsequent native resizes from reaching Qt.
        self.assertGreater(ui.bar.height(),0)
        self.addCleanup(ui.close)
        u=Mock()
        u.GetDpiForWindow.return_value=96
        u.GetForegroundWindow.return_value=42
        r=Reading("feeding",time.monotonic(),size=(1920,1080),hwnd=42,feeding=HIT)
        self.enterContext(patch.object(guide_ui,"user",u))
        self.enterContext(patch.object(guide_ui,"game_window",return_value=42))
        self.enterContext(patch.object(guide_ui,"client",return_value=(0,0,1920,1080)))
        self.enterContext(patch.object(guide_ui,"is_visible_game",return_value=True))
        self.enterContext(patch.object(guide_ui,"place_top"))
        self.enterContext(patch.object(self.window,"raise_"))
        self.enterContext(patch.object(self.window,"activateWindow"))
        return b,ui,u,r

    def test_fullscreen_focus_gap_before_and_during_toolbar_click(self):
        _,ui,u,r=self.controller()
        with patch.object(guide_ui,"time") as clock:
            clock.monotonic.return_value=r.stamp
            u.GetForegroundWindow.return_value=None
            ui.tick(r)
            self.assertFalse(ui.bar.isVisible())  # No foreground, no first appearance.
            for key in ("pets","factors"):
                u.GetForegroundWindow.return_value=r.hwnd
                ui.tick(r)
                btn=ui.bar.buttons[key]
                u.GetForegroundWindow.return_value=None
                clock.monotonic.return_value=r.stamp+.085
                ui.tick(r)
                self.assertTrue(ui.bar.isVisible())
                QTest.mousePress(btn,Qt.LeftButton)
                clock.monotonic.return_value=r.stamp+.21
                ui.tick(r)
                QTest.mouseRelease(btn,Qt.LeftButton)
                clock.monotonic.return_value=r.stamp+.54
                ui.tick(r)
                self.assertTrue(ui.window.isVisible())
                self.assertEqual(ui.window.page,key)
                self.assertEqual(ui.window.observed,HIT)
                u.GetForegroundWindow.return_value=int(ui.window.winId())
                ui.tick(r)
                self.assertTrue(ui.window.isVisible())
                ui.window.reject()
                r=replace(r,stamp=r.stamp+.6)
                clock.monotonic.return_value=r.stamp

    def test_focus_gap_expires_and_real_switch_never_waits(self):
        _,ui,u,r=self.controller()
        with patch.object(guide_ui,"time") as clock:
            clock.monotonic.return_value=r.stamp
            ui.tick(r)
            u.GetForegroundWindow.return_value=0
            ui.tick(r)
            self.assertTrue(ui.bar.isVisible())
            clock.monotonic.return_value=r.stamp+1.2
            ui.tick(replace(r,stamp=r.stamp+1.2))
            self.assertFalse(ui.bar.isVisible())
            u.GetForegroundWindow.return_value=r.hwnd
            ui.tick(r)
            self.assertTrue(ui.bar.isVisible())
            u.GetForegroundWindow.return_value=None
            ui.tick(r)
            u.GetForegroundWindow.return_value=101
            ui.tick(r)
            self.assertFalse(ui.bar.isVisible())

    def test_focused_dialog_survives_game_stopping_frames(self):
        _,ui,u,r=self.controller()
        ui.tick(r)
        self.click(ui.bar.buttons["factors"])
        ui.window.factors.query.setText("耐力")
        u.GetForegroundWindow.return_value=int(ui.window.winId())
        for frame in (replace(r,stamp=r.stamp-8),Reading("hidden",r.stamp,hwnd=r.hwnd),
                      Reading("error",r.stamp,hwnd=r.hwnd),Reading("other",r.stamp)):
            ui.tick(frame)
            self.assertTrue(ui.window.isVisible())
            self.assertFalse(ui.bar.isVisible())
        self.assertEqual(ui.window.factors.query.text(),"耐力")
        ui.tick(r)
        self.assertTrue(ui.bar.isVisible())
        self.assertEqual(ui.window.factors.query.text(),"耐力")
        ui.tick(Reading("mini",r.stamp,hwnd=r.hwnd))
        self.assertFalse(ui.window.isVisible())
        self.assertFalse(ui.bar.isVisible())

    def test_controller_only_on_live_game_or_open_guide(self):
        b,ui,u,r=self.controller()
        ui.tick(r)
        self.assertTrue(ui.bar.isVisible())
        self.assertFalse(ui.window.isVisible())
        self.click(ui.bar.buttons["pets"])
        self.assertEqual(ui.window.page,"pets")
        self.assertTrue(ui.window.isVisible())
        self.click(ui.bar.buttons["factors"])
        self.assertEqual(ui.window.page,"factors")
        u.GetForegroundWindow.return_value=int(ui.window.winId())
        ui.tick(replace(r,feeding=Feeding()))
        self.assertTrue(ui.window.isVisible())
        self.assertFalse(ui.window.factors.active)
        u.GetForegroundWindow.return_value=101
        ui.tick(r)
        self.assertFalse(ui.window.isVisible())
        self.assertFalse(ui.bar.isVisible())
        u.GetForegroundWindow.return_value=42
        for key in ("overlay","feeding"):
            b.set(key,False)
            ui.tick(r)
            self.assertFalse(ui.bar.isVisible())
            b.set(key,True)
        ui.tick(r)
        self.assertTrue(ui.bar.isVisible())
        ui.tick(replace(r,stamp=r.stamp-10))
        self.assertFalse(ui.bar.isVisible())
        ui.tick(r)
        ui.tick(Reading("other",time.monotonic()))
        self.assertFalse(ui.bar.isVisible())
        b.set_running(False)
        ui.tick(r)
        self.assertFalse(ui.bar.isVisible())


if __name__=="__main__":
    unittest.main()
