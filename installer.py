"""Windows single-file update handoff. No shell commands, elevation or external installer."""
from __future__ import annotations

from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time

from atlas import VERSION
from updates import Release, UpdateError, Cancelled, EXE, download, sha256, version_tuple

LOG=logging.getLogger("eggmap")
HELPER="previous.exe"
PREFIX=".promilia-update-"
ALLOWED=(EXE,HELPER,"request.json","prepared","install","running","complete","cancel","restore.tmp")


def executable():
    return Path(sys.executable).resolve()


def stage_for(target,token):
    if not re.fullmatch("[a-f0-9]{32}",token):
        raise UpdateError("更新識別碼錯誤")
    return target.parent/(PREFIX+token)


def remove_stage(folder):
    """Remove only our named files. A locked helper is retried by the restarted app."""
    if (not re.fullmatch(re.escape(PREFIX)+"[a-f0-9]{32}",folder.name)
            or folder.is_symlink() or folder.is_junction()):
        return False
    try:
        for name in ALLOWED:
            (folder/name).unlink(missing_ok=True)
        folder.rmdir()
        return True
    except OSError:
        return False


def launch(path,*args):
    # A new one-file process needs its own unpacked Python + Qt runtime.
    env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT="1")
    return subprocess.Popen([str(path),*args],cwd=path.parent,env=env,close_fds=True)


def prepare(release,signature,cancel,notify):
    target=executable()
    if not getattr(sys,"frozen",False) or target.suffix.lower()!=".exe":
        raise UpdateError("原始碼模式請使用 Git 更新")
    if shutil.disk_usage(target.parent).free<release.size+2*target.stat().st_size+80*1024**2:
        raise UpdateError("空間不足，請先清出約 500 MB")
    token=secrets.token_hex(16)
    folder=stage_for(target,token)
    try:
        folder.mkdir(mode=0o700)
    except OSError as exc:
        raise UpdateError("無法寫入，請將程式移到可寫入的資料夾再試") from exc
    helper=None
    try:
        download(release,signature,folder/EXE,cancel,notify)
        if cancel.is_set():
            raise Cancelled("已取消下載")
        notify(101)
        req=dict(target=target.name,version=VERSION,release=asdict(release),signature=signature.hex())
        (folder/"request.json").write_text(json.dumps(req),encoding="utf8")
        shutil.copyfile(target,folder/HELPER)
        if sha256(folder/HELPER)!=sha256(target):
            raise UpdateError("舊版備份驗證失敗")
        helper=launch(folder/HELPER,"--apply-update",token)
        until=time.monotonic()+110
        while True:
            if cancel.is_set():
                raise Cancelled("已取消安裝")
            if helper.poll() is not None or time.monotonic()>until:
                raise UpdateError("新版啟動測試失敗，已保留目前版本")
            if (folder/"prepared").is_file():
                return folder,helper
            time.sleep(.15)
    except Exception:
        cancel_prepared(folder,helper)
        raise


def cancel_prepared(folder,helper):
    if helper is not None and helper.poll() is None:
        try:
            (folder/"cancel").touch()
            helper.wait(timeout=8)
        except (OSError,subprocess.TimeoutExpired):
            return
    remove_stage(folder)


def load_request(folder,target_name=None):
    raw=folder/"request.json"
    if raw.is_symlink() or raw.stat().st_size>4096:
        raise UpdateError("更新資訊無效")
    data=json.loads(raw.read_text("utf8"))
    name=data["target"]
    if (not isinstance(name,str) or not name.lower().endswith(".exe") or
            Path(name).name!=name or any(ch in name for ch in "/\\:\0") or
            (target_name is not None and name!=target_name)):
        raise UpdateError("程式路徑無效")
    target=folder.parent/name
    if target.is_symlink() or not target.is_file():
        raise UpdateError("無法確認舊版位置")
    rel=Release(**data["release"])
    rel.verify(bytes.fromhex(data["signature"]))
    return target,data["version"],rel


def replace_when_unlocked(source,target,timeout=24.):
    until=time.monotonic()+timeout
    while True:
        try:
            os.replace(source,target)
            return
        except PermissionError:
            if time.monotonic()>=until:
                raise
            time.sleep(.2)


def start_and_watch(target,folder,token):
    """Once the main window reports a successful start the backup may be removed."""
    child=launch(target,"--finish-update",token)
    until=time.monotonic()+70
    while time.monotonic()<until:
        if (folder/"running").exists():
            return True
        if child.poll() is not None:
            return False
        time.sleep(.2)
    # Never terminate a slow, running app behind the user's back.
    return child.poll() is None


def apply(token):
    """Runs in an independent, byte-for-byte copy of the current app."""
    old=executable()
    folder=old.parent
    if (not getattr(sys,"frozen",False) or old.name!=HELPER or
            folder!=stage_for(folder.parent/"app.exe",token) or folder.is_junction() or folder.is_symlink()):
        return 10
    target,version,rel=load_request(folder)
    if version!=VERSION or version_tuple(rel.version)<=version_tuple(VERSION):
        return 11
    if sha256(target)!=sha256(old):
        return 12
    staged=folder/EXE
    rel.verify_file(staged)
    probe=launch(staged,"--self-test",rel.version)
    deadline=time.monotonic()+80
    while probe.poll() is None:
        if time.monotonic()>deadline or (folder/"cancel").exists():
            # This child is our own offline smoke test, never the game.
            probe.terminate()
            probe.wait(timeout=4)
            return 13
        time.sleep(.12)
    if probe.returncode or (folder/"cancel").exists():
        return 14
    (folder/"prepared").touch(exist_ok=False)
    deadline=time.monotonic()+45
    while not (folder/"install").exists():
        if time.monotonic()>deadline or (folder/"cancel").exists():
            return 15
        time.sleep(.12)
    swapped=False
    try:
        if target.is_symlink() or sha256(target)!=sha256(old):
            raise UpdateError("舊版已被變更")
        rel.verify_file(staged)
        replace_when_unlocked(staged,target)
        swapped=True
        rel.verify_file(target)
        if not start_and_watch(target,folder,token):
            raise UpdateError("新版未正常啟動")
    except Exception:
        LOG.exception("Update failed after handoff")
        if swapped:
            # The helper itself is the unchanged backup of the old version.
            backup=folder/"restore.tmp"
            shutil.copyfile(old,backup)
            if sha256(backup)!=sha256(old):
                raise UpdateError("備份驗證失敗")
            replace_when_unlocked(backup,target)
        if target.is_symlink() or sha256(target)!=sha256(old):
            raise UpdateError("請從原資料夾的備份還原程式")
        launch(target,"--finish-update",token)
    (folder/"complete").touch()
    return 0


def finish(token,panel):
    """Confirm only after the normal window is initialized and the mutex is held."""
    from PyQt5.QtCore import QTimer
    target=executable()
    folder=stage_for(target,token)
    if folder.is_symlink() or folder.is_junction() or not (folder/"install").is_file():
        return
    _,previous,rel=load_request(folder,target.name)
    if VERSION not in (previous,rel.version):
        return
    if VERSION==rel.version:
        rel.verify_file(target)
    elif sha256(target)!=sha256(folder/HELPER):
        return
    (folder/"running").touch()
    success=VERSION==rel.version
    panel.note(f"已更新至 v{VERSION}，進度已保留" if success else "更新未成功，已還原舊版",7)
    deadline=time.monotonic()+120
    completed=False
    def cleanup():
        nonlocal completed
        if not folder.is_dir() or time.monotonic()>deadline:
            return
        # Retain this state if a file or the helper's working directory is
        # briefly locked after the completion marker itself was removed.
        completed=completed or (folder/"complete").exists()
        if completed and remove_stage(folder):
            return
        QTimer.singleShot(900,cleanup)
    QTimer.singleShot(1600,cleanup)
