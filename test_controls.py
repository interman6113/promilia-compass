"""Settings scroll and keyboard regressions. Never interact with the live game."""
from copy import deepcopy
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import replace
import time
import unittest
from unittest.mock import patch, Mock

from PyQt5.QtCore import QPoint, QPointF, Qt, QTimer
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox, QScrollArea, QShortcut

from atlas import REGIONS, IconObservation
from layers import Catalog, DAILY
from overlay import layout
from panel import HOTKEYS, CONFIRM_O, CONFIRM_F10, SHOW_PANEL, Window
from progress import Book, PARAMETERS
from test_layers import reading, sample_index


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["TestControls"])

    def setUp(self):
        self.window=Window(Book(),live=False)
        self.addCleanup(self.window.close)
        self.window.ticker.stop()
        self.window.layer.timer.stop()
        self.window.setAttribute(Qt.WA_DontShowOnScreen,True)
        self.window.resize(552,642)
        self.window.show()
        self.window.settings()
        self.app.processEvents()

    def test_wheel_scrolls_page_without_changing_or_saving_parameters(self):
        win=self.window
        page=win.stack.currentWidget().findChild(QScrollArea)
        bar=page.verticalScrollBar()
        values=deepcopy(win.book.settings)
        self.assertEqual(set(win.sliders),set(PARAMETERS))
        with patch.object(win.book,"save") as save:
            for name,slider in win.sliders.items():
                for delta in (-120,120):
                    with self.subTest(name=name,delta=delta):
                        if delta>0:
                            slider.setFocus()
                        else:
                            win.defaults_btn.setFocus()
                        bar.setValue(slider.geometry().center().y()-page.viewport().height()//2)
                        self.app.processEvents()
                        before=bar.value()
                        at=slider.rect().center()
                        wheel=QWheelEvent(QPointF(at),QPointF(slider.mapToGlobal(at)),
                                          QPoint(),QPoint(0,delta),Qt.NoButton,Qt.NoModifier,
                                          Qt.NoScrollPhase,False)
                        self.app.sendEvent(slider,wheel)
                        self.app.processEvents()
                        self.assertGreater((before-bar.value())*delta,0)
                        self.assertEqual(slider.value(),values[name])
                        self.assertEqual(win.book.settings,values)
            save.assert_not_called()

    def test_slider_accepts_deliberate_changes(self):
        win=self.window
        slider=win.sliders["radius"]
        value=slider.value()
        QTest.keyClick(slider,Qt.Key_Right)
        self.assertEqual(win.opt("radius"),value+1)
        QTest.mouseClick(slider,Qt.LeftButton,pos=QPoint(slider.width()-5,slider.height()//2))
        self.assertGreater(win.opt("radius"),value+1)
        QTest.mouseClick(win.defaults_btn,Qt.LeftButton)
        self.assertEqual(win.opt("radius"),value)

    def test_region_tabs_preview_only_while_the_panel_has_focus(self):
        win=self.window
        win.back()
        self.app.processEvents()
        self.assertFalse(hasattr(win,"follow"))
        self.assertLessEqual(abs(win.buttons["east"].width()-win.buttons["west"].width()),1)
        west=REGIONS["west"].base[0]
        win.book.set("mode","eggs")
        with patch.object(win,"isActiveWindow",return_value=True) as active:
            win.accept(reading(west.xy,1.,zone="west"))
            self.assertEqual(win.zone,"west")
            QTest.mouseClick(win.buttons["east"],Qt.LeftButton)
            win.accept(reading(west.xy,1.1,zone="west"))
            self.assertEqual(win.canvas.zone,"east")
            self.assertTrue(win.buttons["east"].isChecked())
            self.assertIn(west.key,win.book.zones["west"]["checked"])
            self.assertFalse(win.book.zones["east"]["checked"])
            active.return_value=False
            win.accept(reading(west.xy,1.2,zone="west"))
            self.assertEqual(win.zone,"west")
            self.assertEqual(win.canvas.zone,"west")
            self.assertTrue(win.buttons["west"].isChecked())
            active.return_value=True
            win.accept(reading(REGIONS["east"].base[0].xy,1.3,zone="east"))
            self.assertEqual(win.zone,"east")
            self.assertTrue(win.buttons["east"].isChecked())

    def test_region_tabs_work_before_alignment_and_resume_on_first_fix(self):
        win=self.window
        win.back()
        win.choose("west")
        self.assertTrue(win.buttons["west"].isChecked())
        win.toggle_running(False)
        east=reading(REGIONS["east"].base[0].xy,1.,zone="east")
        win.accept(east)
        self.assertEqual(win.zone,"west")
        win.toggle_running(True)
        win.accept(east)
        self.assertEqual(win.zone,"east")

    def test_f9_only_toggles_front_and_no_duplicate_local_shortcuts(self):
        win=self.window
        keys={s.key().toString():s for s in win.findChildren(QShortcut)}
        self.assertIn(9,HOTKEYS)
        self.assertNotIn(7,HOTKEYS)
        self.assertNotIn("Ctrl+F7",keys)
        self.assertNotIn("auto",win.book.settings)
        self.assertTrue({10,11}.isdisjoint(HOTKEYS))
        self.assertNotIn("Ctrl+F11",keys)
        self.assertNotIn("Ctrl+F10",keys)
        labels=[v.text() for v in win.stack.currentWidget().findChildren(QLabel)]
        self.assertEqual(labels.count("Ctrl + F9"),1)
        self.assertEqual(labels.count("Ctrl + F10"),1)
        self.assertEqual(labels.count("Ctrl + F11"),1)
        original=deepcopy(win.book.settings)
        progress=deepcopy(win.book.zones)
        keys["Ctrl+F9"].activated.emit()
        self.assertEqual(win.book.settings,{**original,"front":not original["front"]})
        keys["Ctrl+F9"].activated.emit()
        self.assertEqual(win.book.settings,original)
        self.assertEqual(win.book.zones,progress)

    def test_one_time_dialog_defaults_to_cancel_and_only_resets_its_layer(self):
        book=Book(index=sample_index())
        book.select_layers(["a","b"])
        for zone in ("east","west"):
            book.toggle(zone,"w:p")
        book.toggle("east","w:box")
        win=Window(book,live=False)
        self.addCleanup(win.close)
        win.setAttribute(Qt.WA_DontShowOnScreen,True)
        win.ticker.stop()
        win.layer.timer.stop()
        win.change_zone("east")
        win.show()
        win.reset_btn.click()
        self.app.processEvents()
        picker=win.picker
        self.assertTrue(picker.parents["puzzle"].isExpanded())
        self.assertEqual(set(picker.reset_buttons),{"a","b"})
        self.assertFalse(win.undo_btn.isEnabled())
        original=deepcopy(book.zones)
        run=QMessageBox.exec_
        for action in ("Enter","Escape","確認重置"):
            info=[]
            def respond(box):
                info.append((box.text(),box.informativeText(),box.defaultButton().text()))
                if action=="確認重置":
                    next(b for b in box.buttons() if b.text()==action).click()
                else:
                    QTest.keyClick(box,Qt.Key_Return if action=="Enter" else Qt.Key_Escape)
            def execute(box):
                box.setAttribute(Qt.WA_DontShowOnScreen,True)
                QTimer.singleShot(0,lambda:respond(box))
                QTimer.singleShot(2000,box.reject)
                return run(box)
            with patch.object(QMessageBox,"exec_",execute):
                picker.reset_buttons["a"].click()
            self.assertIn(REGIONS["east"].name,info[0][0])
            self.assertIn("火屬性解謎",info[0][0])
            self.assertIn("1 筆",info[0][1])
            self.assertEqual(info[0][2],"取消")
            if action!="確認重置":
                self.assertEqual(book.zones,original)
        self.assertFalse(picker.reset_buttons["a"].isEnabled())
        self.assertEqual(book.zones["east"]["checked"],["w:box"])
        self.assertEqual(book.zones["west"],original["west"])


class ManualConfirmation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication(["ManualConfirmation"])

    def setUp(self):
        rows=[["box",0,0,"one"],["box",400,0,"two"],[DAILY,0,0,"daily_1"],["hg",0,0,"guard"]]
        index=Catalog({"format":1,"kinds":{"box":["chest","一般寶箱"],DAILY:["chest","每日寶箱"],
                                         "hg":["challenge","守衛寶箱"]},
                       "zones":{"east":rows,"west":rows}})
        self.book=Book(index=index)
        self.book.select_layers(["box"])
        self.spot=self.book.spots("east")[0]
        self.down=set()
        self.api=Mock()
        self.api.GetForegroundWindow.return_value=501
        self.api.RegisterHotKey.return_value=True
        self.api.GetAsyncKeyState.side_effect=lambda vk: 0x8000 if vk in self.down else 0
        win=self.win=Window(self.book,live=False)
        win.elevated=True
        win.setAttribute(Qt.WA_DontShowOnScreen,True)
        win.ticker.stop()
        win.layer.timer.stop()
        for mock in (patch("panel.user",self.api),patch("panel.game_window",return_value=501),
                     patch.object(win,"live",True),patch.object(win.layer,"tick")):
            mock.start()
            self.addCleanup(mock.stop)
        self.addCleanup(win.close)
        win.bind_keys(True)

    def move(self,metres):
        position=self.spot.x+metres*REGIONS["east"].units,self.spot.y
        # Both simulated readings must have been captured after a mode change.
        now=max(time.monotonic(),self.win.mode_since+.13)
        for stamp in (now-.12,now):
            r=replace(reading(position,stamp),hwnd=501)
            self.win.accept(r)
        return r

    def test_one_time_chest_one_mark_per_press(self):
        for metres in (16,35):
            r=self.move(metres)
            plan=layout(r,self.book)
            self.assertEqual(plan.mark_mode,"完成後手動確認")
            self.assertIn("完成請按 O",plan.toast)
            self.assertIn(CONFIRM_O,self.win.shortcuts)
        self.down.update({0x10,ord("O")})  # Shift held while travelling
        self.win.poll_confirm()
        self.assertEqual(self.book.count("east"),(1,2))
        self.assertIn("1 / 2",self.win.msg)
        self.assertFalse(self.win.o_timer.isActive())
        self.move(35)
        self.assertNotIn(CONFIRM_O,self.win.shortcuts)
        self.win.poll_confirm()
        self.assertEqual(self.book.count("east"),(1,2))
        self.down.clear()
        self.win.poll_confirm()
        self.assertIn(CONFIRM_O,self.win.shortcuts)
        self.down.add(ord("O"))
        self.win.poll_confirm()
        self.assertEqual(self.book.count("east"),(2,2))
        self.assertFalse(self.book.locked)

    def recall(self):
        msg=wt.MSG()
        msg.message=0x0312
        msg.wParam=SHOW_PANEL
        self.assertEqual(self.win.nativeEvent(b"windows_generic_MSG",ct.addressof(msg)),(True,0))

    def test_unselected_tent_while_navigating_stops_counting_on_focus_loss(self):
        win=self.win
        r=self.move(10)
        guard=self.book.catalog.by_layer["east"]["hg"][0]
        self.assertFalse(win.picker.items["hg"].icon(0).isNull())
        mark=IconObservation(guard.key,"checked",guard.xy)
        def frame(i):
            win.accept(replace(r,stamp=r.stamp+i*.11,icons=(mark,)))
        frame(1)
        frame(2)
        self.api.GetForegroundWindow.return_value=999
        frame(3)
        self.assertFalse(win.current.icons)
        self.assertFalse(self.book.locked_in_layer("east","hg"))
        self.api.GetForegroundWindow.return_value=501
        frame(4)
        frame(5)
        self.assertFalse(self.book.locked_in_layer("east","hg"))
        frame(6)
        self.assertEqual(self.book.count("east"),(0,2))
        self.assertEqual(self.book.locked_in_layer("east","hg"),{guard.key})
        self.assertIn("綠勾已確認",win.msg)
        self.assertNotIn("0 / 2",win.msg)
        self.assertEqual(self.book.confirmable(win.current),self.spot)
        self.assertIn(CONFIRM_O,win.shortcuts)

    def test_checked_tent_completes_active_target_and_releases_key(self):
        win=self.win
        win.apply_layers(["hg"])
        r=self.move(10)
        guard=self.book.confirmable(r)
        mark=IconObservation(guard.key,"checked",guard.xy)
        for i in (1,2,3):
            win.accept(replace(r,stamp=r.stamp+i*.11,icons=(mark,)))
        self.assertEqual(self.book.count("east"),(1,1))
        self.assertIn("綠勾已確認",win.msg)
        self.assertIn("1 / 1",win.msg)
        self.assertNotIn(CONFIRM_O,win.shortcuts)

    def test_tent_search_does_not_select_every_item_in_the_section(self):
        self.win.open_layers()
        picker=self.win.picker
        original=picker.chosen()
        for needle in ("帳篷"," 遊樂園 ","綠勾","帳棚"):
            picker.search.setText(needle)
            self.assertEqual([key for key,item in picker.items.items() if not item.isHidden()],["hg"])
            self.assertTrue(picker.parents["chest"].isHidden())
            self.assertEqual(picker.chosen(),original)
        picker.search.clear()
        self.assertFalse(picker.parents["chest"].isHidden())

    def test_o_held_at_automatic_completion_cannot_check_the_next_target(self):
        win=self.win
        win.apply_layers(["hg","box"])
        # Start on the guard even if two markers share coordinates.
        guard=self.book.catalog.by_layer["east"]["hg"][0]
        self.book.locked,self.book.lock_zone=guard,"east"
        r=self.move(10)
        self.assertEqual(self.book.confirmable(r),guard)
        mark=IconObservation(guard.key,"checked",guard.xy)
        for i in (1,2):
            win.accept(replace(r,stamp=r.stamp+i*.11,icons=(mark,)))
        self.down.add(ord("O"))
        win.accept(replace(r,stamp=r.stamp+.33,icons=(mark,)))
        win.confirm_station()
        self.assertEqual(self.book.count("east"),(1,3))
        win.accept(replace(r,stamp=r.stamp+.44))
        self.assertEqual(self.book.confirmable(win.current),self.spot)
        win.poll_confirm()
        self.assertNotIn(CONFIRM_O,win.shortcuts)
        self.assertEqual(self.book.count("east"),(1,3))
        self.down.clear()
        win.poll_confirm()
        self.down.add(ord("O"))
        win.poll_confirm()
        self.assertEqual(self.book.count("east"),(2,3))

    def test_recall_from_game_never_confirms_or_changes_page(self):
        win=self.win
        win.elevated=False
        win.bind_panel_key()
        win.bind_panel_key()
        win.settings()
        win.setAttribute(Qt.WA_ShowWithoutActivating,True)
        win.showMinimized()
        page=win.stack.currentWidget()
        self.move(10)
        self.assertIn(CONFIRM_F10,win.shortcuts)
        self.assertNotIn(SHOW_PANEL,win.shortcuts)
        self.assertEqual([c.args for c in self.api.RegisterHotKey.call_args_list
                          if c.args[1]==SHOW_PANEL],[(int(win.winId()),SHOW_PANEL,0x4002,0x7A)])
        self.recall()
        self.assertFalse(win.isMinimized())
        self.assertTrue(win.isVisible())
        self.assertTrue(win.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertIs(page,win.stack.currentWidget())
        self.assertTrue(win.panel_key_bound)
        self.assertFalse(win.shortcuts)
        self.assertFalse(win.o_timer.isActive())
        self.assertEqual(self.book.locked,self.spot)
        self.assertEqual(self.book.count("east"),(0,2))
        self.api.SetForegroundWindow.assert_called_once_with(int(win.winId()))

    def test_recall_works_while_hidden_paused_or_outside_game_and_releases_on_exit(self):
        win=self.win
        win.bind_panel_key()
        win.bind_keys(False)
        self.api.GetForegroundWindow.return_value=999
        self.book.set_running(False)
        win.hide()
        self.recall()
        self.assertTrue(win.isVisible())
        win.showMaximized()
        win.setWindowState(win.windowState() | Qt.WindowMinimized)
        self.recall()
        self.recall()
        self.assertFalse(win.isMinimized())
        self.assertTrue(win.isMaximized())
        self.assertFalse(self.book.running)
        self.assertFalse(win.shortcuts)
        self.assertEqual(self.api.SetForegroundWindow.call_count,3)
        hwnd=int(win.winId())
        win.shutdown()
        self.api.UnregisterHotKey.assert_any_call(hwnd,SHOW_PANEL)
        self.assertFalse(win.panel_key_bound)

    def test_recall_respects_pending_confirmation_dialog(self):
        win=self.win
        win.bind_panel_key()
        dialog=QMessageBox(win)
        dialog.setAttribute(Qt.WA_DontShowOnScreen,True)
        dialog.setStandardButtons(QMessageBox.Cancel|QMessageBox.Yes)
        dialog.open()
        self.addCleanup(dialog.close)
        self.assertIs(QApplication.activeModalWidget(),dialog)
        self.recall()
        self.assertTrue(dialog.isVisible())
        self.api.SetForegroundWindow.assert_called_once_with(int(dialog.winId()))

    def test_panel_conflict_survives_game_focus_changes_without_blocking_confirmation(self):
        win=self.win
        win.elevated=False
        self.api.RegisterHotKey.side_effect=lambda hwnd,key,*args:key!=SHOW_PANEL
        win.bind_panel_key()
        win.bind_keys(False)
        win.bind_keys(True)
        self.move(10)
        self.assertFalse(win.panel_key_bound)
        self.assertIn("Ctrl+F11",win.keynote.text())
        self.f10_message()
        self.assertEqual(self.book.count("east"),(1,2))

    def f10_message(self):
        msg=wt.MSG()
        msg.message=0x0312
        msg.wParam=CONFIRM_F10
        self.assertIn(CONFIRM_F10,self.win.shortcuts)
        self.win.nativeEvent(b"windows_generic_MSG",ct.addressof(msg))

    def test_regular_ctrl_f10_prompts_and_marks_one_locked_chest(self):
        self.win.elevated=False
        r=self.move(35)
        self.api.RegisterHotKey.assert_any_call(int(self.win.winId()),CONFIRM_F10,0x4002,0x79)
        self.assertIn(CONFIRM_O,self.win.shortcuts)
        self.assertIn("完成請按 Ctrl + F10",layout(r,self.book).toast)
        self.assertIn("Ctrl + F10",self.win.hint.text())
        self.api.GetForegroundWindow.return_value=502
        self.f10_message()
        self.assertEqual(self.book.count("east"),(0,2))
        self.api.GetForegroundWindow.return_value=501
        self.down.update((0x11,0x79))
        self.f10_message()
        self.assertEqual(self.book.count("east"),(1,2))
        self.assertNotIn(CONFIRM_O,self.win.shortcuts)
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.move(35)
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.down.clear()
        self.win.sync_confirm_key()
        self.f10_message()
        self.assertEqual(self.book.count("east"),(2,2))
        self.assertFalse(self.win.o_timer.isActive())
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)

    def test_regular_ctrl_f10_respects_loss_of_position_mode_and_pause(self):
        self.win.elevated=False
        r=self.move(35)
        self.win.current=replace(r,stamp=time.monotonic()-2.)
        self.f10_message()
        self.assertEqual(self.book.count("east"),(0,2))
        self.win.sync_confirm_key()
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.move(35)
        self.win.choose_mode("daily")
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.win.apply_layers(["box"])
        self.move(35)
        self.win.toggle_running(False)
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.assertEqual(self.book.count("east"),(0,2))

    def test_elevated_profile_leaves_ctrl_f10_free(self):
        r=self.move(16)
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.assertIn("完成請按 O",layout(r,self.book).toast)

    def test_conflict_never_promises_ctrl_f10_and_o_still_works(self):
        self.win.elevated=False
        self.api.RegisterHotKey.side_effect=lambda hwnd,key,*args:key!=CONFIRM_F10
        r=self.move(16)
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)
        self.assertIn("Ctrl+F10",self.win.keynote.text())
        self.assertIn("完成請按 O",layout(r,self.book).toast)
        self.down.add(ord("O"))
        self.win.poll_confirm()
        self.assertEqual(self.book.count("east"),(1,2))

    def test_unavailable_registration_and_foreground_switch(self):
        self.api.RegisterHotKey.return_value=False
        self.move(35)
        self.assertNotIn(CONFIRM_O,self.win.shortcuts)
        self.assertTrue(self.win.o_timer.isActive())
        self.api.GetForegroundWindow.return_value=502
        self.down.add(ord("O"))
        self.api.GetAsyncKeyState.reset_mock()
        self.win.poll_confirm()
        self.api.GetAsyncKeyState.assert_not_called()
        self.assertFalse(self.win.o_timer.isActive())
        self.api.GetForegroundWindow.return_value=501
        self.move(35)
        self.win.poll_confirm()
        self.assertEqual(self.book.count("east"),(0,2))
        self.down.clear()
        self.win.poll_confirm()
        self.down.add(ord("O"))
        self.win.poll_confirm()
        self.assertEqual(self.book.count("east"),(1,2))

    def test_no_mark_on_other_shortcuts_stale_fix_pause_or_auto(self):
        r=self.move(35)
        for modifier in (0x11,0x12,0x5b,0x5c):  # Ctrl/Alt/Windows
            self.down.update({modifier,ord("O")})
            self.win.poll_confirm()
            self.down.clear()
            self.win.poll_confirm()
        self.down.add(ord("O"))
        self.win.current=replace(r,stamp=time.monotonic()-1.)
        self.win.poll_confirm()
        self.assertFalse(self.win.o_timer.isActive())
        self.down.clear()
        self.move(35)
        self.win.toggle_running(False)
        self.assertFalse(self.win.o_timer.isActive())
        self.assertNotIn(CONFIRM_O,self.win.shortcuts)
        self.win.toggle_running(True)
        self.assertEqual(self.book.count("east"),(0,2))
        self.win.choose_mode("daily")
        r=self.move(35)
        self.assertEqual(layout(r,self.book).mark_mode,"經過自動打勾")
        self.assertFalse(self.win.o_timer.isActive())
        self.assertEqual(self.book.daily_count("east"),(0,1))
        self.move(0)
        self.assertEqual(self.book.daily_count("east"),(1,1))
        self.assertNotIn(CONFIRM_O,self.win.shortcuts)
        self.assertNotIn(CONFIRM_F10,self.win.shortcuts)


if __name__=="__main__":
    unittest.main()
