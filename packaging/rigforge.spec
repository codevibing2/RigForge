# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec to build a standalone zero-Python RigForge.exe on Windows."""

from pathlib import Path

ROOT = Path(SPECPATH).parent


def _collect_scraper_submodules():
    """Auto-collect backend.scrapers and every plugin module inside backend/scrapers/."""
    modules = ["backend.scrapers"]
    scrapers_dir = ROOT / "backend" / "scrapers"
    if scrapers_dir.is_dir():
        for py_file in sorted(scrapers_dir.rglob("*.py")):
            rel_parts = py_file.relative_to(ROOT).parts
            if any(p == "__pycache__" or p.startswith(".") for p in rel_parts):
                continue
            if py_file.name == "__init__.py":
                mod = ".".join(py_file.parent.relative_to(ROOT).parts)
            else:
                mod = ".".join(py_file.relative_to(ROOT).with_suffix("").parts)
            if mod not in modules:
                modules.append(mod)
    return modules


a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "frontend"), "frontend")],
    hiddenimports=[
        "backend.benchmarks",
        "backend.compatibility",
        "backend.db",
        "backend.exports",
        "backend.optimizer",
        "backend.seed_data",
        "backend.spec_parser",
        *_collect_scraper_submodules(),
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="RigForge-Standalone",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    icon=str(ROOT / "packaging" / "rigforge.ico"),
)
