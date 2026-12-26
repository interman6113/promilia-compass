"""Startup preference, consent, fallback and same-profile handoff. No real UAC."""
import ctypes as ct
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog

import main
import startup
from panel import StartupDialog, Window
from progress import Book


class Launch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(startup, "packaged", return_value=True))
        self.level = self.enterContext(patch.object(startup, "elevated", return_value=False))
        self.prompt = Mock(return_value=False)

    def test_first_choice_once_switch_changes_and_progress_untouched(self):
        progress = self.root / "progress.json"
        progress.write_bytes(b"saved visits")
        with patch.object(startup, "restart_as_admin", return_value="") as consent:
            for _ in range(2):
                self.assertEqual(startup.prepare_launch(self.root,self.prompt),(False,""))
            self.prompt.assert_called_once_with(False)
            consent.assert_not_called()
            self.assertTrue(startup.remember(self.root,True))
            self.assertEqual(startup.prepare_launch(self.root,self.prompt),(True,""))
            self.assertTrue(startup.remember(self.root,False))
            self.assertEqual(startup.prepare_launch(self.root,self.prompt),(False,""))
            consent.assert_called_once()
        self.assertEqual(progress.read_bytes(),b"saved visits")

    def test_admin_choice_immediate_cancel_regular_then_skip_if_already_elevated(self):
        self.prompt.return_value=True
        with patch.object(startup,"restart_as_admin",return_value=startup.CANCELLED) as consent:
            self.assertEqual(startup.prepare_launch(self.root,self.prompt),(False,startup.CANCELLED))
            self.assertIs(startup.preference(self.root),True)
            self.level.return_value=True
            self.assertEqual(startup.prepare_launch(self.root,self.prompt),(False,""))
            self.level.return_value=None
            self.assertFalse(startup.prepare_launch(self.root,self.prompt)[0])
            consent.assert_called_once()
            self.prompt.assert_called_once()

    def test_bad_settings_cannot_opt_in_and_failed_save_does_not_prompt_uac(self):
        path=self.root/startup.PREFERENCE
        for content in ('bad','{}','null','{"run_as_admin":1}','{"run_as_admin":"true"}',
                        '{"run_as_admin":true}'+' '*150):
            path.write_text(content,"utf-8")
            self.assertIsNone(startup.preference(self.root))
        self.prompt.return_value=True
        with patch.object(startup,"restart_as_admin") as consent:
            self.assertEqual(startup.prepare_launch(path,self.prompt),(False,startup.NOT_SAVED))
            consent.assert_not_called()

    def test_source_mode_never_prompts_or_elevates_python(self):
        with patch.object(startup,"packaged",return_value=False),patch.object(startup,"_request") as ask:
            self.assertEqual(startup.prepare_launch(self.root,self.prompt),(False,""))
            self.assertTrue(startup.restart_as_admin())
            self.prompt.assert_not_called()
            ask.assert_not_called()
            self.assertFalse(list(self.root.iterdir()))

    def test_request_uses_only_the_current_exe_and_internal_arguments(self):
        token=secrets.token_hex(16)
        original=os.environ.get("PYINSTALLER_RESET_ENVIRONMENT")
        def inspect(info):
            call=info._obj
            self.assertEqual(call.lpFile,str(Path(sys.executable).resolve()))
            self.assertEqual(call.lpParameters,"--admin-restart "+token)
            self.assertEqual(call.lpVerb,"runas")
            self.assertEqual(call.hwnd,2)
            self.assertEqual(os.environ["PYINSTALLER_RESET_ENVIRONMENT"],"1")
            ct.set_last_error(startup.ERROR_CANCELLED)
            return False
        with patch.object(startup.shell,"ShellExecuteExW",side_effect=inspect), \
             patch.object(sys,"argv",["app","--apply-update","no"]), \
             patch.object(startup.secrets,"token_hex",return_value=token):
            self.assertEqual(startup.restart_as_admin(Mock(winId=lambda:2)),startup.CANCELLED)
        self.assertEqual(os.environ.get("PYINSTALLER_RESET_ENVIRONMENT"),original)

    def test_failed_or_exited_child_leaves_original_app_open(self):
        with patch.object(startup,"_request",side_effect=ct.WinError(5)):
            self.assertEqual(startup.restart_as_admin(),startup.FAILED)
        done=startup.kernel.CreateEventW(None,True,True,None)
        with patch.object(startup,"_request",return_value=done):
            self.assertEqual(startup.restart_as_admin(),startup.FAILED)

    def test_duplicate_rejected_and_only_invited_child_waits_for_saved_state(self):
        self.enterContext(patch.object(startup,"INSTANCE",r"Local\CompassTest_"+secrets.token_hex(16)))
        self.enterContext(patch.object(startup,"data_folder",return_value=self.root))
        token=secrets.token_hex(16)
        self.assertIsNone(startup.acquire_instance(token))
        lock=startup.acquire_instance()
        self.assertTrue(lock)
        try:
            self.assertIsNone(startup.acquire_instance())
            self.level.return_value=True
            self.assertIsNone(startup.acquire_instance("bad"))
            self.assertIsNone(startup.acquire_instance(token))
            self.level.return_value=False
            handed=threading.Event()
            def child():
                with patch.object(startup,"elevated",return_value=True):
                    mutex=startup.acquire_instance(token)
                    if mutex:
                        handed.set()
                        startup.release_instance(mutex)
            thread=threading.Thread(target=child,daemon=True)
            def invite(hwnd,code):
                self.assertEqual(code,token)
                with patch.object(startup,"data_folder",return_value=self.root/"another"):
                    self.level.return_value=True
                    self.assertIsNone(startup.acquire_instance(token))
                    self.level.return_value=False
                thread.start()
                return startup.kernel.CreateEventW(None,True,False,None)
            with patch.object(startup,"_request",side_effect=invite), \
                 patch.object(startup.secrets,"token_hex",return_value=token):
                self.assertEqual(startup.restart_as_admin(),"")
            self.assertFalse(handed.is_set())
        finally:
            startup.release_instance(lock)
        thread.join(2)
        self.assertTrue(handed.is_set())

    def test_internal_child_never_opens_an_uninvited_window(self):
        with patch.object(startup,"acquire_instance",return_value=None), \
             patch.object(main,"show_window") as show, \
             patch.object(sys,"argv",["exe",startup.RESTART,"abc"]):
            self.assertNotEqual(main.run(),0)
            show.assert_not_called()

    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication(["TestStartup"])

    def test_dialog_only_explicit_admin_button_opts_in(self):
        for action,expected in (("admin",True),("regular",False),("close",False),
                                (Qt.Key_Escape,False),(Qt.Key_Return,False)):
            with self.subTest(action=action):
                dialog=StartupDialog(False)
                dialog.setAttribute(Qt.WA_DontShowOnScreen,True)
                def select():
                    if isinstance(action,int):
                        QTest.keyClick(dialog,action)
                    elif action=="close":
                        dialog.close()
                    else:
                        getattr(dialog,action).click()
                QTimer.singleShot(0,select)
                self.assertEqual(dialog.exec_()==QDialog.Accepted,expected)

    def window(self):
        win=Window(Book(self.root),live=False)
        self.addCleanup(win.close)
        win.ticker.stop()
        win.layer.timer.stop()
        win.setAttribute(Qt.WA_DontShowOnScreen,True)
        win.settings()
        win.show()
        self.app.processEvents()
        return win

    def test_switch_persists_and_separates_current_from_future(self):
        win=self.window()
        with patch.object(startup,"restart_as_admin") as restart:
            win.admin_switch.click()
            self.assertTrue(startup.preference(self.root))
            self.assertTrue(win.restart_btn.isVisible())
            self.assertIn("一般權限",win.current_permission.text())
            win.restore_parameters()
            self.assertTrue(startup.preference(self.root))
            win.close()
            self.level.return_value=True
            win=self.window()
            self.assertTrue(win.admin_switch.isChecked())
            self.assertFalse(win.restart_btn.isVisible())
            win.admin_switch.click()
            self.assertIs(startup.preference(self.root),False)
            self.assertIn("系統管理員",win.current_permission.text())
            self.assertIn("本次權限不變",win.admin_note.text())
            restart.assert_not_called()

    def test_restart_only_closes_after_save_and_child_acknowledgement(self):
        win=self.window()
        with patch.object(startup,"remember",return_value=False):
            win.admin_switch.click()
            self.assertFalse(win.admin_switch.isChecked())
            self.assertIn("無法儲存",win.admin_note.text())
        win.admin_switch.click()
        with patch.object(startup,"restart_as_admin",return_value=startup.CANCELLED) as restart:
            win.updates.busy="download"
            win.restart_btn.click()
            win.updates.busy=""
            with patch.object(win.book,"save",return_value=False):
                win.restart_btn.click()
            restart.assert_not_called()
            win.restart_btn.click()
            self.assertFalse(win.closing)
            self.assertIn("已取消授權",win.admin_note.text())
            restart.return_value=""
            win.restart_btn.click()
            self.assertTrue(win.closing)
            self.assertEqual(restart.call_count,2)
