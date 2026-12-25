# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory
here = Path(SPECPATH).resolve()
search = [str(here)]

extra_data,extra_bins=collect_delvewheel_libs_directory('highspy')
a = Analysis([str(here/'main.py')], pathex=search, binaries=extra_bins,
             datas=[(str(here/'assets'),'assets'), (str(here/'licenses'),'licenses')]+extra_data,
             hiddenimports=['windows_capture.windows_capture','highspy._core','_cffi_backend'], hookspath=[],
             hooksconfig={}, runtime_hooks=[],
             excludes=['tkinter','matplotlib','pandas','scipy','PIL','PyQt5.QtWebEngine',
                       'PyQt5.QtWebEngineWidgets','PyQt5.QtNetwork','IPython','pytest',
                       'numba','sklearn','torch','notebook','PySide6','openpyxl',
                       'PyQt5.QtQml','PyQt5.QtQuick','PyQt5.QtMultimedia','PyQt5.QtSql'],
             noarchive=False, optimize=1)
# No video decoding, web engine, Qt Quick, or external image formats are used.
a.binaries = [x for x in a.binaries if 'opencv_videoio_ffmpeg' not in x[0].lower()
              and 'qt5/plugins/imageformats' not in x[0].replace(chr(92),'/').lower()
              and 'qt5/plugins/bearer' not in x[0].replace(chr(92),'/').lower()]
a.datas = [x for x in a.datas if 'qt5/translations' not in x[0].replace(chr(92),'/').lower()]
pyz = PYZ(a.pure)
exe = EXE(pyz,a.scripts,a.binaries,a.datas,[],name='StarEggMap',
    debug=False,bootloader_ignore_signals=False,strip=False,upx=False,console=False,
    disable_windowed_traceback=False,icon=str(here/'assets'/'egg.ico'),
    version=str(here/'win_version.txt'),uac_admin=False)
