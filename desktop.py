"""Window-only Windows Graphics Capture. No injection, game input or desktop fallback."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import replace
import logging
import os
import sys
from pathlib import Path
import threading
import time

from atlas import Reading

LOG = logging.getLogger("eggmap")
user = ct.WinDLL("user32", use_last_error=True)
dwm = ct.WinDLL("dwmapi", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)
user.GetForegroundWindow.restype = wt.HWND
user.SetForegroundWindow.argtypes = [wt.HWND]
user.RegisterHotKey.argtypes = [wt.HWND, ct.c_int, wt.UINT, wt.UINT]
user.UnregisterHotKey.argtypes = [wt.HWND, ct.c_int]
user.GetAsyncKeyState.argtypes = [ct.c_int]
user.GetAsyncKeyState.restype = wt.SHORT
user.FindWindowW.restype = wt.HWND
user.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user.GetWindowLongW.restype = ct.c_long
user.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, ct.c_uint]
user.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
user.GetClientRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
user.ClientToScreen.argtypes = [wt.HWND, ct.POINTER(wt.POINT)]
user.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
kernel.CreateMutexW.restype = wt.HANDLE
kernel.CreateMutexW.argtypes = [ct.c_void_p, wt.BOOL, wt.LPCWSTR]


def setup_dpi():
    try:
        user.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
    except AttributeError:
        user.SetProcessDPIAware()


def game_window():
    # Exact title + engine class. No browser tab or full-monitor capture.
    return user.FindWindowW("UnityWndClass", "AzurPromilia") or 0


def data_folder():
    return Path(os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or ".") / "StarEggMap"


def client(hwnd):
    rc = wt.RECT()
    origin = wt.POINT(0,0)
    if not user.GetClientRect(hwnd, ct.byref(rc)) or not user.ClientToScreen(hwnd, ct.byref(origin)):
        return None
    return origin.x, origin.y, rc.right, rc.bottom


def crop_client(hwnd, frame):
    h,w = frame.shape[:2]
    rect = client(hwnd)
    if rect is None:
        return None
    left,top,cw,ch = rect
    if min(cw,ch)<300:
        return None
    if abs(w-cw) <= 2 and abs(h-ch) <= 2:
        return frame
    extended = wt.RECT()
    if dwm.DwmGetWindowAttribute(hwnd, 9, ct.byref(extended), ct.sizeof(extended)) != 0:
        user.GetWindowRect(hwnd, ct.byref(extended))
    dx,dy = left - extended.left, top - extended.top
    if -2<=dx<=120 and -2<=dy<=180 and abs(extended.right-extended.left-w)<10 and abs(extended.bottom-extended.top-h)<10:
        dx,dy = max(dx,0),max(dy,0)
        return frame[dy:dy+ch,dx:dx+cw]
    if abs(w/h - cw/ch) < .018:
        return frame
    return None


def is_visible_game(hwnd):
    return bool(hwnd and user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd))


def overlay_style(hwnd):
    # Transparent layered tool window that cannot activate or intercept clicks.
    style = user.GetWindowLongW(hwnd, -20)
    user.SetWindowLongW(hwnd, -20, style | 0x20 | 0x80000 | 0x08000000 | 0x80)


def place_top(hwnd, rect):
    return user.SetWindowPos(hwnd, wt.HWND(-1), *rect, 0x0010 | 0x0040)


def dark_chrome(hwnd):
    on = ct.c_int(1)
    dwm.DwmSetWindowAttribute(hwnd, 20, ct.byref(on), ct.sizeof(on))


class GameFeed(threading.Thread):
    def __init__(self, publish, interval=110):
        super().__init__(name="game-window", daemon=True)
        self.publish = publish
        self.interval = interval
        self.quit_event = threading.Event()
        self.paused = threading.Event()
        self.pairs = True
        self.feeding = True
        self.locator = None
        self.last_stamp = 0.
        self.last_read = 0.
        self.last_status = ""
        self.ready = threading.Event()
        self.hwnd = 0

    def stop(self):
        self.quit_event.set()

    def set_running(self, running):
        if running:
            self.paused.clear()
        else:
            self.paused.set()

    def emit_status(self, mode, text=""):
        if self.last_status != (mode,text):
            self.last_status = mode,text
            self.publish(Reading(mode, time.monotonic(), message=text, hwnd=self.hwnd))

    def run(self):
        try:
            from vision import Locator
            from windows_capture import WindowsCapture
            self.locator = Locator()
        except Exception:
            LOG.exception("Initialization failed")
            self.emit_status("error", "定位元件載入失敗，仍可手動打勾")
            return
        self.ready.set()
        while not self.quit_event.is_set():
            if self.paused.is_set():
                self.last_status = None
                self.quit_event.wait(.1)
                continue
            self.hwnd = game_window()
            if not self.hwnd:
                self.emit_status("waiting")
                self.quit_event.wait(1.1)
                continue
            if not is_visible_game(self.hwnd):
                self.emit_status("hidden")
                self.quit_event.wait(.6)
                continue
            try:
                self._session(WindowsCapture, self.hwnd)
            except Exception:
                if not self.quit_event.is_set():
                    LOG.exception("Game window capture failed")
                    self.emit_status("error", "暫時無法擷取，請用無邊框或視窗模式")
                    self.quit_event.wait(3.)
            self.quit_event.wait(.15)

    def _session(self, capture_type, hwnd):
        ended = threading.Event()
        cap = capture_type(cursor_capture=False, draw_border=False,
                           minimum_update_interval=self.interval, window_hwnd=hwnd)
        self.locator.large.clear()
        self.locator.mini.last = None
        self.last_stamp = time.monotonic()
        self.last_read = 0.
        last_error = [0.]

        @cap.event
        def on_frame_arrived(frame, capture_control):
            now = time.monotonic()
            self.last_stamp = now
            if self.quit_event.is_set() or self.paused.is_set() or ended.is_set():
                ended.set()
                capture_control.stop()
                return
            if now - self.last_read < self.interval*.00070:
                return
            self.last_read = now
            if not is_visible_game(hwnd) or game_window() != hwnd:
                ended.set()
                return
            try:
                # The mapped frame is used only inside this callback and never saved.
                view = crop_client(hwnd, frame.frame_buffer)
                if view is None:
                    self.emit_status("other")
                    return
                result = self.locator.read(view, now, pairs=self.pairs, feeding=self.feeding,
                                           scan_icons=user.GetForegroundWindow()==hwnd)
                if not self.quit_event.is_set() and not self.paused.is_set() and not ended.is_set():
                    self.last_status = None
                    self.publish(replace(result, hwnd=hwnd))
            except Exception:
                if now - last_error[0] > 5:
                    LOG.exception("Frame could not be read")
                    last_error[0] = now
                self.emit_status("error", "此畫面暫時無法定位")

        @cap.event
        def on_closed():
            ended.set()

        worker = cap.start_free_threaded()
        try:
            while not self.quit_event.wait(.24):
                if (self.paused.is_set() or ended.is_set() or worker.is_finished() or not is_visible_game(hwnd)
                        or game_window() != hwnd):
                    break
                if time.monotonic()-self.last_stamp > 5:
                    self.emit_status("error", "等待遊戲更新畫面")
                    break
        finally:
            ended.set()
            if worker.is_finished():
                worker.wait()
            else:
                worker.stop()
