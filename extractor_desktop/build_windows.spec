# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec per FatturaSmart Desktop (Windows)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_all


SPEC_DIR = Path(SPECPATH).resolve()


# ---- DATI DA BUNDLARE ----
datas = [
    (str(SPEC_DIR / "templates"), "templates"),
    (str(SPEC_DIR / "static"), "static"),
    (str(SPEC_DIR / "alembic"), "alembic"),
    (str(SPEC_DIR / "alembic.ini"), "."),
]

# Hidden imports (cose che PyInstaller non rileva da solo)
hiddenimports = (
    collect_submodules("sqlalchemy.dialects.sqlite")
    + collect_submodules("alembic.runtime")
    + collect_submodules("alembic.ddl")
    + collect_submodules("chardet")
    + collect_submodules("pdfplumber")
    + collect_submodules("openpyxl")
    + collect_submodules("rapidfuzz")
    + collect_submodules("webview.platforms.edgechromium")
    + [
        "uvicorn.logging",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.protocols.websockets.wsproto_impl",
        "uvicorn.lifespan.on",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "certifi",
    ]
)

# PyMuPDF (fitz) ha binari nativi: collect_all li include
fitz_datas, fitz_binaries, fitz_hiddenimports = collect_all('pymupdf')
datas += fitz_datas
hiddenimports += fitz_hiddenimports

# Data files di altre librerie
datas += collect_data_files("pdfplumber")
datas += collect_data_files("openpyxl")
datas += collect_data_files("certifi")


a = Analysis(
    ["desktop_app.py"],
    pathex=[str(SPEC_DIR)],
    binaries=fitz_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "webview.platforms.gtk",
        "webview.platforms.qt",
        "webview.platforms.cocoa",
        "gi",
        "qtpy",
        "pytest",
        "alembic.testing",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="FatturaSmart",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,             # TEMP per debug — rimettere False dopo
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)