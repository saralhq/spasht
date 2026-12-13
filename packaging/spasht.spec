# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one-folder build, not single-file.

Folder mode is deliberate.  A single-file exe unpacks itself into a temporary
folder on every start, which antivirus software and SmartScreen treat with far
more suspicion than a plain folder of files.

    pyinstaller packaging/spasht.spec
"""
import os

from PyInstaller.utils.hooks import collect_all

PROJECT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas, binaries, hiddenimports = [], [], []
for package in ("indra_ocr", "onnxruntime", "cv2", "pypdfium2", "docx",
                "huggingface_hub", "supertonic", "soundfile", "lameenc"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

hiddenimports += ["wx"]

# What's New is a file the app reads at run time, not a string in the code.
datas += [(os.path.join(PROJECT, "whatsnew.md"), ".")]
datas += [(os.path.join(PROJECT, "pdf_to_accessible_docx", "data", "languages.json"),
           os.path.join("pdf_to_accessible_docx", "data"))]

a = Analysis(
    [os.path.join(PROJECT, "app.py")],
    pathex=[PROJECT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PyQt5", "PyQt6", "PySide2", "PySide6",
              "pytest", "IPython", "notebook"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Spasht",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Spasht",
)
