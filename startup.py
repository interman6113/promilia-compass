"""Per-user startup choice and a consent-based handoff to the same Windows EXE."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

from desktop import kernel, data_folder

INSTANCE = r"Local\StarEggMap_Desktop_1"
RESTART = "--admin-restart"
PREFERENCE = "startup.json"
FAILED = "未能以系統管理員身分啟動，本次維持一般權限。"
CANCELLED = "已取消授權，本次使用一般權限。"
NOT_SAVED = "無法儲存啟動設定，請檢查進度資料夾的寫入權限。"
ERROR_ALREADY_EXISTS = 183
ERROR_CANCELLED = 1223
WAIT_TIMEOUT = 258


def preference(root):
    """None = first run. Never interpret an invalid value as opt-in."""
    if root is None:
        return None
    path = root / PREFERENCE
    try:
        if path.is_symlink() or path.stat().st_size > 128:
            return None
        obj = json.loads(path.read_text("utf-8"))
        if isinstance(obj, dict) and type(obj.get("run_as_admin")) is bool:
            return obj["run_as_admin"]
    except (OSError, ValueError):
        pass
    return None


def remember(root, enabled):
    """Keep this choice separate from both visit history and its undo backup."""
    if root is None or type(enabled) is not bool:
        return False
    temp = root / (PREFERENCE + "." + secrets.token_hex(8))
    try:
        root.mkdir(parents=True, exist_ok=True)
        stream = temp.open("x", encoding="utf-8")
        try:
            with stream:
                json.dump({"run_as_admin": enabled}, stream)
            os.replace(temp, root / PREFERENCE)
        except OSError:
            with suppress(OSError):
                temp.unlink()
            raise
        return True
    except OSError:
        return False


def packaged():
    return bool(getattr(sys, "frozen", False) and Path(sys.executable).suffix.lower() == ".exe")


kernel.GetCurrentProcess.restype = wt.HANDLE
kernel.CloseHandle.argtypes = [wt.HANDLE]
kernel.ReleaseMutex.argtypes = [wt.HANDLE]
kernel.CreateEventW.argtypes = [ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel.CreateEventW.restype = wt.HANDLE
kernel.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel.OpenEventW.restype = wt.HANDLE
kernel.SetEvent.argtypes = [wt.HANDLE]
kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel.WaitForSingleObject.restype = wt.DWORD
security = ct.WinDLL("advapi32", use_last_error=True)
security.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
security.GetTokenInformation.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD)]


def elevated():
    """Inspect only our own access token. Unknown status never triggers runas."""
    token = wt.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 8, ct.byref(token)):  # TOKEN_QUERY
        return None
    try:
        value, length = wt.DWORD(), wt.DWORD()
        if security.GetTokenInformation(token, 20, ct.byref(value), ct.sizeof(value), ct.byref(length)):
            return bool(value.value)  # TokenElevation
        return None
    finally:
        kernel.CloseHandle(token)


def _event_name(token):
    # Another Windows account has a different profile. Don't silently open an
    # empty history if credentials were entered for a different administrator.
    scope = str(data_folder().resolve()).casefold().encode("utf-8")
    return INSTANCE + "_" + hashlib.sha256(scope).hexdigest()[:16] + "_" + token


def acquire_instance(restart=None):
    """Only the invited child may wait for the previous owner's saved state."""
    ct.set_last_error(0)
    lock = kernel.CreateMutexW(None, True, INSTANCE)
    exists = ct.get_last_error() == ERROR_ALREADY_EXISTS
    if not lock:
        return None
    if not exists:
        if restart is None:
            return lock
        release_instance(lock)
        return None
    if (packaged() and restart and re.fullmatch("[0-9a-f]{32}", restart)
            and elevated() is True):
        event = kernel.OpenEventW(2, False, _event_name(restart))  # EVENT_MODIFY_STATE
        if event:
            try:
                # The child already holds a handle, so no third copy can slip
                # in between the old window closing and the new window opening.
                if kernel.SetEvent(event) and kernel.WaitForSingleObject(lock, 30000) in (0, 0x80):
                    return lock
            finally:
                kernel.CloseHandle(event)
    kernel.CloseHandle(lock)
    return None


def release_instance(lock):
    kernel.ReleaseMutex(lock)
    kernel.CloseHandle(lock)


class _ExecuteInfo(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND),
        ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
        ("lpDirectory", wt.LPCWSTR), ("nShow", ct.c_int), ("hInstApp", wt.HINSTANCE),
        ("lpIDList", ct.c_void_p), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY),
        ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE),
    ]


shell = ct.WinDLL("shell32", use_last_error=True)
shell.ShellExecuteExW.argtypes = [ct.POINTER(_ExecuteInfo)]
shell.ShellExecuteExW.restype = wt.BOOL


def _request(hwnd, token):
    # No paths, shell commands or extra arguments from the config or command line.
    exe = Path(sys.executable).resolve(strict=True)
    info = _ExecuteInfo()
    info.cbSize = ct.sizeof(info)
    info.fMask = 0x40 | 0x100 | 0x400  # Keep process handle, sync launch, suppress shell error UI only
    info.hwnd, info.lpVerb, info.lpFile = hwnd, "runas", str(exe)
    info.lpParameters = RESTART + " " + token
    info.lpDirectory, info.nShow = str(exe.parent), 1
    previous = os.environ.get("PYINSTALLER_RESET_ENVIRONMENT")
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    try:
        if not shell.ShellExecuteExW(ct.byref(info)):
            raise ct.WinError(ct.get_last_error())
        return info.hProcess
    finally:
        if previous is None:
            os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
        else:
            os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = previous


def restart_as_admin(parent=None):
    """Return an empty message only after the new copy acknowledges the handoff."""
    if not packaged() or elevated() is not False:
        return FAILED
    token = secrets.token_hex(16)
    ct.set_last_error(0)
    event = kernel.CreateEventW(None, True, False, _event_name(token))
    if not event:
        return FAILED
    process = None
    try:
        if ct.get_last_error() == ERROR_ALREADY_EXISTS:
            return FAILED
        process = _request(int(parent.winId()) if parent else None, token)
        if process and _wait_ready(parent, event, process):
            return ""
    except OSError as exc:
        if getattr(exc, "winerror", None) == ERROR_CANCELLED:
            return CANCELLED
    finally:
        if process:
            kernel.CloseHandle(process)
        kernel.CloseHandle(event)
    return FAILED


def prepare_launch(root, choose):
    """Run before starting capture or loading progress. Return (handed off, note)."""
    if not packaged():
        return False, ""
    enabled = preference(root)
    current = elevated()
    if enabled is None:
        enabled = choose(current)
        if not remember(root, enabled):
            return False, NOT_SAVED
    if not enabled or current is True:
        return False, ""
    if current is None:
        return False, "無法確認目前權限，本次略過管理員啟動。"
    message = restart_as_admin()
    return not message, message


def _wait_ready(parent, event, process):
    from PyQt5.QtCore import QTimer, Qt
    from PyQt5.QtWidgets import QDialog, QVBoxLayout, QLabel
    from ui_theme import STYLE
    class Starting(QDialog):
        def reject(self):
            # Consent was already given. Keep the lock until the child reports
            # readiness or exits, even if Escape is pressed during extraction.
            pass

    notice = Starting(parent, Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
    notice.setStyleSheet(STYLE)
    notice.setWindowTitle("星原尋蛋")
    layout = QVBoxLayout(notice)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.addWidget(QLabel("正在以系統管理員身分啟動星原尋蛋…"))
    until = time.monotonic() + 30
    timer = QTimer(notice)

    def check():
        if kernel.WaitForSingleObject(event, 0) == 0:
            notice.accept()
        elif kernel.WaitForSingleObject(process, 0) != WAIT_TIMEOUT or time.monotonic() >= until:
            notice.done(QDialog.Rejected)

    timer.timeout.connect(check)
    timer.start(80)
    try:
        return notice.exec_() == QDialog.Accepted
    finally:
        timer.stop()
        notice.deleteLater()
