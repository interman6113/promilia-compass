"""Non-modal update controls. All network and installation work stays off Qt's GUI thread."""
from __future__ import annotations

import logging
import sys
import threading
from urllib.error import URLError

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QWidget,QHBoxLayout,QLabel,QPushButton,QSizePolicy

import installer
import updates

LOG=logging.getLogger("eggmap")


class UpdateUI(QObject):
    progress=pyqtSignal(int)
    result=pyqtSignal(str,object)

    def __init__(self,window):
        super().__init__(window)
        self.window=window
        self.cancel=threading.Event()
        self.busy=""
        self.available=None
        self.dismissed=None
        self.close_requested=False
        self.manual=False
        self.timer=QTimer(self)
        self.timer.setInterval(6*60*60*1000)
        self.timer.timeout.connect(self.auto_check)
        self.progress.connect(self.on_progress)
        self.result.connect(self.on_result)
        self.banner=QWidget()
        self.banner.setObjectName("updates")
        self.banner.setStyleSheet("#updates {background:#223c38;border-bottom:1px solid #487267;}")
        bar=QHBoxLayout(self.banner)
        bar.setContentsMargins(14,6,14,6)
        bar.setSpacing(6)
        self.info=QLabel()
        self.info.setStyleSheet("color:#b9f5dc;font-weight:600;font-size:13px;")
        self.info.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.info.setWordWrap(True)
        bar.addWidget(self.info,1)
        self.install_btn=QPushButton("安裝更新並重開")
        self.install_btn.setObjectName("reset")
        self.install_btn.clicked.connect(self.install)
        self.dismiss_btn=QPushButton("稍後")
        self.dismiss_btn.clicked.connect(self.dismiss)
        for b in (self.install_btn,self.dismiss_btn):
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(32)
            bar.addWidget(b)
        self.banner.hide()
        self.status=QLabel("啟動時在背景檢查正式版" if window.opt("update_check") else "已關閉自動檢查，仍可手動查詢")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        self.check_btn=QPushButton("立即檢查")
        self.check_btn.setCursor(Qt.PointingHandCursor)
        self.check_btn.clicked.connect(lambda:self.check(True))

    def start(self):
        self.timer.start()
        QTimer.singleShot(1400,self.auto_check)

    def auto_check(self):
        if self.window.opt("update_check") and not self.available:
            self.check(False)

    def check(self,manual=False):
        if self.busy or self.window.closing:
            return
        self.manual=manual
        self.busy="check"
        self.check_btn.setEnabled(False)
        self.status.setText("正在檢查 GitHub 正式版…")
        self.run_worker("check",updates.check)

    def run_worker(self,kind,fn):
        def work():
            try:
                data=fn()
            except updates.UpdateError as error:
                self.result.emit("failed",str(error))
            except (URLError,TimeoutError,ConnectionError):
                self.result.emit("failed","連不上 GitHub，請稍後再試")
            except Exception as error:
                LOG.warning("Update %s failed (%s)",kind,type(error).__name__)
                self.result.emit("failed","更新失敗，請檢查網路或檔案權限")
            else:
                self.result.emit(kind,data)
        threading.Thread(target=work,name="release-"+kind,daemon=True).start()

    def dismiss(self):
        if self.busy=="download":
            self.cancel.set()
            self.dismiss_btn.setEnabled(False)
            self.info.setText("正在取消更新…")
            return
        if self.available:
            self.dismissed=self.available[0].version
            self.available=None
        self.banner.hide()

    def show_release(self):
        rel=self.available[0]
        self.info.setText(f"新版 v{rel.version}  ·  {rel.size/1024**2:.0f} MB")
        self.info.setToolTip("")
        self.install_btn.setVisible(bool(getattr(sys,"frozen",False)))
        self.dismiss_btn.setText("稍後")
        self.dismiss_btn.setEnabled(True)
        self.banner.show()

    def install(self):
        if not self.available or self.busy or self.window.closing or not getattr(sys,"frozen",False):
            return
        self.busy="download"
        self.check_btn.setEnabled(False)
        self.cancel.clear()
        rel,signature=self.available
        self.install_btn.hide()
        self.dismiss_btn.setText("取消")
        self.status.setText("驗證成功後會儲存進度並重開工具")
        self.info.setText(f"下載 v{rel.version}…")
        self.run_worker("download",lambda:installer.prepare(rel,signature,self.cancel,self.progress.emit))

    def on_progress(self,percent):
        if self.busy=="download" and not self.cancel.is_set():
            self.info.setText(f"正在下載更新　{percent}%" if percent<=100 else "正在驗證檔案與測試新版啟動…")

    def on_result(self,kind,data):
        previous=self.busy
        self.busy=""
        self.check_btn.setEnabled(True)
        if kind=="download":
            folder,helper=data
            if (not self.close_requested and not self.cancel.is_set() and not self.window.closing
                    and helper.poll() is None and self.window.book.save()):
                self.window.pending_update=folder
                self.window.close()
                return
            # Allow this cleanup to finish if the user closes the panel.
            threading.Thread(target=installer.cancel_prepared,args=(folder,helper),daemon=False).start()
            kind="failed"
            data="已取消安裝" if self.cancel.is_set() else "無法準備更新或儲存進度，已保留舊版"
        if self.close_requested:
            self.window.close()
            return
        if self.window.closing:
            return
        if kind=="failed":
            self.status.setText(data)
            if previous=="download":
                self.show_release()
                self.info.setText(data)
                self.info.setToolTip(data)
            return
        if not self.manual and not self.window.opt("update_check"):
            self.status.setText("已關閉自動檢查")
            return
        if not data:
            self.available=None
            self.banner.hide()
            self.status.setText("已是最新正式版")
            return
        rel=data[0]
        if not getattr(sys,"frozen",False):
            self.status.setText(f"有新版 v{rel.version}，原始碼請用 Git 更新")
            return
        self.status.setText(f"最新正式版 v{rel.version}")
        if self.manual or self.dismissed!=rel.version:
            self.available=data
            self.show_release()
