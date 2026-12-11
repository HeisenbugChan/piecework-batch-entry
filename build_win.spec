# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build spec for Windows 10/11 portable bundle."""

from pathlib import Path
import shutil

from PyInstaller.utils.hooks import collect_all, collect_submodules

pydantic_datas, pydantic_binaries, pydantic_hidden = collect_all("pydantic")
pydantic_core_datas, pydantic_core_binaries, pydantic_core_hidden = collect_all("pydantic_core")

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("starlette")
    + collect_submodules("fastapi")
    + collect_submodules("httpx")
    + collect_submodules("anyio")
    + pydantic_hidden
    + pydantic_core_hidden
    + ["pydantic_core._pydantic_core", "openpyxl", "segno", "multipart"]
)

a = Analysis(
    ["run.py"],
    pathex=["."],
    binaries=pydantic_binaries + pydantic_core_binaries,
    datas=[("app/static", "app/static")] + pydantic_datas + pydantic_core_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "_pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="计件批量录入助手",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="计件批量录入助手",
)

# Copy user manual directly beside the .exe inside dist/计件批量录入助手/
_manual_src = Path("使用手册.txt")
_dist_dir = Path("dist") / "计件批量录入助手"
if _manual_src.exists() and _dist_dir.exists():
    shutil.copy2(_manual_src, _dist_dir / "使用手册.txt")
