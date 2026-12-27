"""Star Egg Map entry point."""
from __future__ import annotations
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

from desktop import setup_dpi, user, data_folder
import startup


def configure():
    setup_dpi()
    os.environ.setdefault("OPENBLAS_NUM_THREADS","1")
    os.environ.setdefault("OMP_NUM_THREADS","1")
    folder=data_folder()
    try:
        folder.mkdir(parents=True,exist_ok=True)
        handler=RotatingFileHandler(folder/"diagnostic.log",maxBytes=128_000,backupCount=1,encoding="utf-8")
        logging.basicConfig(level=logging.WARNING,handlers=[handler],
                            format="%(asctime)s %(levelname)s %(message)s")
    except OSError:
        logging.basicConfig(handlers=[logging.NullHandler()])
    return folder


def report(exc_type,value,trace):
    logging.getLogger("eggmap").error("Unhandled exception",exc_info=(exc_type,value,trace))


def self_test():
    """No desktop capture, window, hotkeys, or user progress in the smoke test."""
    import numpy as np
    import windows_capture
    from PyQt5.QtGui import QImage,QPainter
    from PyQt5.QtWidgets import QApplication
    from atlas import REGIONS,Pose,Reading,IconObservation
    from overlay import layout,render
    from progress import Book
    from route import problem,optimize
    from vision import Locator
    from heading import camera_yaw
    setup_dpi()
    app=QApplication(sys.argv[:1])
    loc=Locator()
    book=Book()
    n="east"
    origin=REGIONS[n].to_world(331.,217.)
    choices=book.pending(n)[:10]
    book.route=optimize(n,origin,choices,*problem(n,origin,choices),False)
    if book.route.status!="shortest" or len(set(book.route.stops))!=len(choices):
        return 2
    if camera_yaw(np.zeros((220,220,4),np.uint8),109.5,109.5,1.) is not None:
        return 3
    pose=Pose(n,1.,145-origin[0],123-origin[1])
    from dataclasses import replace
    r=Reading("mini",1.,pose,origin,(1920,1080),.5)
    image=QImage(1920,1080,QImage.Format_ARGB32_Premultiplied)
    for angle in (0.,1.4):
        reading=replace(r,heading=book.target(r).angle+angle)
        plan=layout(reading,book)
        if not plan.front or not plan.tally:
            return 4
        image.fill(0)
        p=QPainter(image)
        render(p,plan,1920,1080)
        p.end()
    from canvas import terrain
    for zone in REGIONS:
        if terrain(zone,True).isNull() or terrain(zone,False).isNull():
            return 5
    book.set("mode","stars")
    trail=book.patrol[n]
    pos=tuple(trail.nodes[0])
    pose=Pose(n,1.,145-pos[0],123-pos[1])
    r=replace(r,pose=pose,player=pos)
    book.ingest(r)
    book.ingest(replace(r,stamp=1.16))
    plan=layout(r,book)
    if not trail.saved or not plan.patrol or not plan.guide or plan.guide.kind!="patrol":
        return 6
    for mode in ("mini","map"):
        p=QPainter(image)
        render(p,layout(replace(r,mode=mode),book),1920,1080)
        p.end()
    from layers import DAILY, INDEX
    if INDEX.is_file():
        if book.catalog.groups.get("kibo") and any(
                not path.plan_id or path.contacts is None for path in book.patrol.values()):
            return 16
        from layer_picker import LayerPicker
        picker=LayerPicker(book)
        picker.load(n)
        if not {"puzzle","chest","gather","kibo"} <= picker.parents.keys():
            return 7
        if not book.select_layers(book.catalog.groups["puzzle"]) or not book.pending(n):
            return 8
        spot=book.pending(n)[0]
        player=(spot.x-45.,spot.y)
        r=replace(r,pose=Pose(n,1.,145-player[0],123-player[1]),player=player)
        plan=layout(r,book)
        if (book.show_eggs or book.show_stars or plan.patrol or plan.star_count or
                not plan.guide or not plan.guide.title or plan.guide.kind!="puzzle"):
            return 9
        # Exercise fixed rules and the scoped reset in the actual packaged
        # program. All state in this smoke test lives only in memory.
        if spot.layer not in picker.reset_buttons or "auto" in book.settings:
            return 17
        nearby=replace(r,player=spot.xy,stamp=2.)
        stable=replace(nearby,stamp=2.15)
        if book.ingest(nearby) or book.ingest(stable) or book.confirm_manual(stable)!=spot:
            return 18
        book.reset(n)
        if book.undo(n) or book.locked_in_layer(n,spot.layer)!={spot.key}:
            return 19
        if not book.reset_layer(n,spot.layer,{spot.key}) or book.count(n)[0]:
            return 20
        guards=book.catalog.by_layer[n].get("hg")
        if guards:
            sample=Book(index=book.catalog)
            sample.select_layers(["hg"])
            guard=guards[0]
            x,y=guard.xy
            probe=replace(r,pose=Pose(n,1.,145-x,123-y),player=guard.xy)
            if guard.icon_kind!="tent" or picker.items["hg"].icon(0).isNull():
                return 22
            mark=IconObservation(guard.key,"checked",guard.xy)
            for i in range(5):
                ids=sample.ingest(replace(probe,stamp=3.+i*.11,icons=(mark,) if i>=2 else ()))
                if ids!=([guard.key] if i==4 else []):
                    return 23
        faces=book.catalog.by_layer[n].get("wu")
        if faces:
            sample=Book(index=book.catalog)
            sample.set("mode","stars")
            umi=faces[0]
            player=(umi.x-36,umi.y)
            probe=replace(r,pose=Pose(n,1.,145-player[0],123-player[1]),player=player)
            if picker.items["wu"].icon(0).isNull():
                return 24
            for i in range(10):
                face=IconObservation(umi.key,"visible" if i<3 else "clear")
                ids=sample.ingest(replace(probe,stamp=4.+i*.13,icons=(face,)))
                if ids!=([umi.key] if i==8 else []) or sample.locked:
                    return 25
        p=QPainter(image)
        render(p,plan,1920,1080)
        p.end()
        book.set("mode",book.settings["return_mode"])
        if not book.show_stars or book.show_eggs or book.has_layers:
            return 10
        if DAILY in book.catalog.names:
            book.set("mode","all")
            plan=layout(r,book)
            if not (plan.count and plan.daily_count and plan.star_count) or DAILY in picker.items:
                return 11
            sample=Book(index=book.catalog)
            sample.set("mode","daily")
            chest=sample.spots(n)[0]
            at=replace(r,player=chest.xy,stamp=3.)
            sample.ingest(at)
            if chest.key not in sample.ingest(replace(at,stamp=3.15)) or sample.locked:
                return 21
            p=QPainter(image)
            render(p,plan,1920,1080)
            p.end()
        if book.catalog.traits:
            from ink import portrait_pixmap
            if not all(portrait_pixmap(book.catalog.portraits[key]) is not None
                       for key in book.catalog.groups["kibo"]):
                return 12
            picker.parents["kibo"].setExpanded(True)
            picker.filters.elements["water"].click()
            picker.filters.jobs["澆水"].click()
            if not any(not picker.items[key].isHidden() for key in book.catalog.groups["kibo"]):
                return 13
    from linkup import Board,recommend
    moves,complete=recommend(((0,1),(11,13),(38,49)))
    if not complete or len(moves)!=3:
        return 14
    board=Board(567.,261.,78.25,6,moves,complete,True)
    plan=layout(Reading("pairs",2.,size=(1920,1080),board=board),book)
    if not plan or plan.board!=board or plan.guide or plan.pins:
        return 15
    p=QPainter(image)
    render(p,plan,1920,1080)
    p.end()
    from guide_data import FILE, Feeding, guide
    if FILE.is_file():
        from guide_ui import GuideWindow
        data=guide()
        if not data or not loc.feeding_reader or not data.factors or "500602" not in data.pets:
            return 16
        guide_window=GuideWindow(data)
        guide_window.observe(Feeding(data.pets["500602"]["n"]))
        guide_window.choose("pets")
        if not guide_window.pets.selected or guide_window.pets.face.pixmap().isNull():
            return 17
        guide_window.choose("factors")
        if guide_window.factors.table.rowCount()!=len(data.factors):
            return 18
        guide_window.close()
    return 0


def run():
    if sys.argv[1:2]==["--apply-update"]:
        if len(sys.argv)!=3 or not getattr(sys,"frozen",False):
            return 10
        configure()
        try:
            import installer
            return installer.apply(sys.argv[2])
        except Exception:
            logging.getLogger("eggmap").exception("Update handoff failed")
            return 11
    if "--self-test" in sys.argv:
        try:
            from atlas import VERSION
            if sys.argv[1:] not in (["--self-test"],["--self-test",VERSION]):
                return 9
            import update_ui
            return self_test()
        except Exception:
            if sys.stderr:
                import traceback
                traceback.print_exc()
            return 10
    restart=None
    if sys.argv[1:2]==[startup.RESTART]:
        if len(sys.argv)!=3 or not startup.packaged():
            return 10
        restart=sys.argv[2]
    mutex=startup.acquire_instance(restart)
    if not mutex:
        if restart is not None:
            return 12
        hwnd=user.FindWindowW(None,"星原尋蛋") or user.FindWindowW(None,"星原尋蛋 · 啟動權限")
        if hwnd:
            user.ShowWindow(hwnd,9)
            user.SetForegroundWindow(hwnd)
        else:
            user.MessageBoxW(0,"星原尋蛋已在執行中，請查看工作列。","星原尋蛋",0x40)
        return 0
    try:
        code,folder=show_window()
    finally:
        startup.release_instance(mutex)
    if folder:
        try:
            # The profile is saved and the single-instance lock is released.
            os.replace(folder/"prepared",folder/"install")
        except OSError:
            logging.getLogger("eggmap").exception("Update could not be committed")
            import installer
            installer.launch(installer.executable())
    return code


def show_window():
    root=configure()
    sys.excepthook=report
    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtWidgets import QApplication
    from PyQt5.QtGui import QIcon
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling,True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps,True)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app=QApplication(sys.argv[:1])
    app.setApplicationName("星原尋蛋")
    app.setStyle("Fusion")
    from panel import Window, StartupDialog
    from ink import app_mark
    app.setWindowIcon(QIcon(app_mark()))
    message=""
    # Update handoffs, the invited child and self-tests must never prompt again.
    if len(sys.argv)==1:
        app.setQuitOnLastWindowClosed(False)
        handed_off,message=startup.prepare_launch(root,StartupDialog.choose)
        if handed_off:
            return 0,None
        app.setQuitOnLastWindowClosed(True)
    panel=Window()
    if message:
        panel.note(message,8)
    screen=app.primaryScreen()
    # Prefer a regular-height non-game display when one is available.
    from desktop import game_window,client
    game=game_window()
    rectangle=client(game) if game else None
    if rectangle:
        for candidate in app.screens():
            g=candidate.availableGeometry()
            if (g.x()!=rectangle[0] or g.y()!=rectangle[1]) and g.height()>=800 and candidate!=screen:
                screen=candidate
                break
    g=screen.availableGeometry()
    panel.windowHandle().setScreen(screen)
    def arrange():
        panel.resize(min(560,g.width()-60),min(806,g.height()-75))
        panel.move(g.x()+max(10,g.width()-panel.width()-44),g.y()+max(32,(g.height()-panel.height())//2-15))
    arrange()
    panel.setAttribute(Qt.WA_ShowWithoutActivating,True)
    app.aboutToQuit.connect(panel.shutdown)
    panel.show()
    QTimer.singleShot(140,arrange)
    if len(sys.argv)==3 and sys.argv[1]=="--finish-update" and getattr(sys,"frozen",False):
        import installer
        QTimer.singleShot(250,lambda:installer.finish(sys.argv[2],panel))
    return app.exec_(),panel.pending_update


if __name__=="__main__":
    try:
        sys.exit(run())
    except Exception:
        logging.getLogger("eggmap").exception("Could not start")
        if sys.argv[1:2]==["--finish-update"]:
            # Let the waiting helper roll back without a blocking dialog.
            sys.exit(12)
        user.MessageBoxW(0,"星原尋蛋啟動失敗。錯誤紀錄在 %LOCALAPPDATA%\\StarEggMap\\diagnostic.log","星原尋蛋",0x10)
        raise
