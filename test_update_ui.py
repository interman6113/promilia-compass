"""Qt update interactions. No network, real game window or profile is used."""
import sys
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

from PyQt5.QtWidgets import QApplication, QWidget

from update_ui import UpdateUI
from updates import Release


class UpdatePanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["TestUpdates"])

    def setUp(self):
        self.window = QWidget()
        self.window.opt = Mock(return_value=True)
        self.window.closing = False
        self.window.book = Mock()
        self.window.pending_update = None
        self.window.close = Mock()
        self.ui = UpdateUI(self.window)
        self.ui.banner.setParent(self.window)
        self.ui.run_worker = Mock()
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.addCleanup(self.window.deleteLater)
        self.release = (Release("3.10.0", 1024**2, "a"*64), b"test")

    def test_background_check_and_later(self):
        self.ui.auto_check()
        self.assertEqual(self.ui.busy, "check")
        self.ui.on_result("check", self.release)
        self.assertFalse(self.ui.banner.isHidden())
        self.assertIn("3.10.0", self.ui.info.text())
        self.assertEqual(self.ui.run_worker.call_count, 1)
        self.ui.dismiss_btn.click()
        self.assertTrue(self.ui.banner.isHidden())
        self.ui.auto_check()
        self.ui.on_result("check", self.release)
        self.assertTrue(self.ui.banner.isHidden())
        self.ui.check_btn.click()
        self.ui.on_result("check", self.release)
        self.assertFalse(self.ui.banner.isHidden())

    def test_auto_check_opt_out(self):
        self.window.opt.return_value = False
        self.ui.auto_check()
        self.ui.run_worker.assert_not_called()
        self.ui.on_result("check", self.release)
        self.assertTrue(self.ui.banner.isHidden())
        self.ui.check_btn.click()
        self.ui.run_worker.assert_called_once()
        self.ui.on_result("check", None)
        self.assertIn("最新", self.ui.status.text())

    def test_source_mode_does_not_offer_install(self):
        with patch.object(sys, "frozen", False):
            self.ui.on_result("check", self.release)
            self.assertTrue(self.ui.banner.isHidden())
            self.assertIn("Git", self.ui.status.text())
            self.ui.install()
            self.ui.run_worker.assert_not_called()

    def test_cancel_download_keeps_window_and_progress(self):
        self.ui.on_result("check", self.release)
        self.ui.install_btn.click()
        self.assertEqual(self.ui.busy, "download")
        self.ui.on_progress(35)
        self.assertIn("35%", self.ui.info.text())
        self.ui.dismiss_btn.click()
        self.assertTrue(self.ui.cancel.is_set())
        self.ui.on_result("failed", "已取消下載")
        self.assertFalse(self.ui.install_btn.isHidden())
        self.window.close.assert_not_called()
        self.window.book.save.assert_not_called()

    def test_failed_save_does_not_restart(self):
        self.ui.on_result("check", self.release)
        self.ui.install()
        self.window.book.save.return_value = False
        with patch("update_ui.threading.Thread") as thread:
            self.ui.on_result("download", (Path("test"), Mock(poll=Mock(return_value=None))))
            thread.return_value.start.assert_called_once()
        self.window.close.assert_not_called()
        self.assertIsNone(self.window.pending_update)
        self.assertIn("保留舊版", self.ui.info.text())

    def test_save_before_handoff(self):
        self.ui.on_result("check", self.release)
        self.ui.install()
        self.window.book.save.return_value = True
        self.ui.on_result("download", (Path("test"), Mock(poll=Mock(return_value=None))))
        self.window.book.save.assert_called_once()
        self.assertEqual(self.window.pending_update, Path("test"))
        self.window.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
