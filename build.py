#!/usr/bin/env python3
"""Build standalone Linux and Windows executables for RigForge PC Building Studio."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / "dist"
DOCS_DIR = ROOT / "docs"
PACKAGING_DIR = ROOT / "packaging"
ICON_PATH = PACKAGING_DIR / "rigforge.ico"
LAUNCHER_CS = PACKAGING_DIR / "RigForgeLauncher.cs"

MONO_CSC_CANDIDATES = [
    "/usr/share/wine/mono/wine-mono-11.3.0/lib/mono/4.5/csc.exe",
]


def _find_wine_mono_csc() -> str | None:
    for p in MONO_CSC_CANDIDATES:
        if os.path.isfile(p):
            return p
    mono_root = Path("/usr/share/wine/mono")
    if mono_root.is_dir():
        matches = sorted(mono_root.glob("*/lib/mono/4.5/csc.exe"), reverse=True)
        if matches:
            return str(matches[0])
    return None


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _render_icon_png(size: int) -> bytes:
    """Render the RigForge chip brand mark as an RGBA PNG (pure stdlib)."""
    bg = (11, 17, 32, 255)
    frame = (226, 232, 240, 255)
    cyan = (56, 189, 248, 255)
    dark_in = (15, 23, 42, 255)
    transparent = (0, 0, 0, 0)

    def in_round_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
        if x < x0 or x > x1 or y < y0 or y > y1:
            return False
        cx = min(max(x, x0 + r), x1 - r)
        cy = min(max(y, y0 + r), y1 - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def sample(px: float, py: float) -> Tuple[int, int, int, int]:
        # Coordinates normalized to 28x28 viewBox matching frontend/index.html
        u = (px / size) * 28.0
        v = (py / size) * 28.0

        if not in_round_rect(u, v, 1.5, 1.5, 26.5, 26.5, 5.5):
            return transparent
        # Outer white border
        if not in_round_rect(u, v, 3.3, 3.3, 24.7, 24.7, 4.0):
            return frame

        # CPU pins
        pin_half = 0.72
        for c in (12.0, 16.0):
            if abs(v - c) <= pin_half and (5.0 <= u <= 8.2 or 19.8 <= u <= 23.0):
                return frame
            if abs(u - c) <= pin_half and (5.0 <= v <= 8.2 or 19.8 <= v <= 23.0):
                return frame

        # Cyan chip border
        if 7.6 <= u <= 20.4 and 8.6 <= v <= 19.4:
            if not (9.3 <= u <= 18.7 and 10.3 <= v <= 17.7):
                return cyan
            # Inner cyan die
            if 11.7 <= u <= 16.3 and 11.7 <= v <= 16.3:
                return cyan
            return dark_in

        return bg

    # 2x2 supersampling for crisp edges
    raw_rows = bytearray()
    for y in range(size):
        raw_rows.append(0)  # filter type 0 (None)
        for x in range(size):
            r = g = b = a = 0
            for sy in (0.25, 0.75):
                for sx in (0.25, 0.75):
                    cr, cg, cb, ca = sample(x + sx, y + sy)
                    r += cr * ca
                    g += cg * ca
                    b += cb * ca
                    a += ca
            if a == 0:
                raw_rows.extend((0, 0, 0, 0))
            else:
                raw_rows.extend((r // a, g // a, b // a, a // 4))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def generate_ico(output_path: Path) -> Path:
    """Write a multi-resolution PNG-in-ICO icon file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 32, 48, 64, 256]
    frames: List[Tuple[int, bytes]] = [(s, _render_icon_png(s)) for s in sizes]

    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries = bytearray()
    blobs = bytearray()
    for s, png in frames:
        dim = 0 if s == 256 else s
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        blobs.extend(png)
        offset += len(png)

    output_path.write_bytes(header + bytes(entries) + bytes(blobs))
    return output_path


def _iter_backend_python_files() -> List[Path]:
    """Return all Python source files under backend/ (including backend/scrapers/ plugins)."""
    files: List[Path] = []
    for py_file in sorted((ROOT / "backend").rglob("*.py")):
        rel_parts = py_file.relative_to(ROOT).parts
        if any(part == "__pycache__" or part.startswith(".") for part in rel_parts):
            continue
        files.append(py_file)
    return files


def build_zipapp(out_pyz: Path, out_linux_bin: Path) -> None:
    """Bundle app.py, backend/ (including backend/scrapers/ plugins), frontend/, and __main__.py into zipapps."""
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    main_stub = (
        "from app import main\n"
        "if __name__ == '__main__':\n"
        "    main(default_open=True)\n"
    )

    backend_files = _iter_backend_python_files()
    scraper_init = ROOT / "backend" / "scrapers" / "__init__.py"
    if scraper_init not in backend_files:
        raise FileNotFoundError(f"Expected modular scraper package at {scraper_init}")

    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
        tmp_zip = Path(tf.name)

    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            zf.writestr("__main__.py", main_stub)
            zf.write(ROOT / "app.py", "app.py")
            for py_file in backend_files:
                arc = py_file.relative_to(ROOT).as_posix()
                zf.write(py_file, arc)
            for asset in sorted((ROOT / "frontend").rglob("*")):
                if asset.is_file():
                    arc = asset.relative_to(ROOT).as_posix()
                    zf.write(asset, arc)

        payload = tmp_zip.read_bytes()
        shebang = b"#!/usr/bin/env python3\n"

        out_pyz.write_bytes(shebang + payload)
        out_pyz.chmod(out_pyz.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        out_linux_bin.write_bytes(shebang + payload)
        out_linux_bin.chmod(out_linux_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    finally:
        if tmp_zip.exists():
            tmp_zip.unlink()


def _find_windows_native_csc() -> str | None:
    """Locate built-in .NET Framework csc.exe when running directly on Windows."""
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    candidates = [
        Path(windir) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
        Path(windir) / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return shutil.which("csc")


def build_windows_exe(pyz_path: Path, ico_path: Path, out_exe: Path) -> bool:
    """Compile dist/RigForge.exe natively on Windows (.NET csc.exe) or via wine-mono on Linux/macOS."""
    if not LAUNCHER_CS.is_file():
        print(f"Skipping Windows .exe build: missing {LAUNCHER_CS}", file=sys.stderr)
        return False

    DIST_DIR.mkdir(parents=True, exist_ok=True)

    if sys.platform == "win32":
        csc = _find_windows_native_csc()
        if not csc:
            print("Skipping Windows .exe build: .NET Framework csc.exe not found.", file=sys.stderr)
            return False
        cmd = [
            csc,
            "/nologo",
            "/optimize+",
            "/target:winexe",
            "/platform:anycpu",
            f"/out:{out_exe}",
            f"/win32icon:{ico_path}",
            f"/resource:{pyz_path},rigforge.pyz",
            "/r:System.dll",
            "/r:System.Core.dll",
            "/r:System.Drawing.dll",
            "/r:System.Windows.Forms.dll",
            str(LAUNCHER_CS),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not out_exe.is_file():
            print("Windows .exe compilation failed:", file=sys.stderr)
            if res.stdout:
                print(res.stdout, file=sys.stderr)
            if res.stderr:
                print(res.stderr, file=sys.stderr)
            return False
        return True

    wine = shutil.which("wine")
    csc = _find_wine_mono_csc()
    if not wine or not csc:
        print("Skipping Windows .exe build: wine or wine-mono csc.exe not found.", file=sys.stderr)
        return False

    mono_lib = os.path.dirname(csc)

    def to_win_path(p: Path | str) -> str:
        return "Z:" + os.path.abspath(str(p)).replace("/", "\\")

    cmd = [
        wine,
        csc,
        "/nologo",
        "/optimize+",
        "/target:winexe",
        "/platform:anycpu",
        f"/out:{to_win_path(out_exe)}",
        f"/win32icon:{to_win_path(ico_path)}",
        f"/resource:{to_win_path(pyz_path)},rigforge.pyz",
        "/r:System.dll",
        "/r:System.Core.dll",
        "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll",
        f"/lib:{to_win_path(mono_lib)}",
        to_win_path(LAUNCHER_CS),
    ]

    with tempfile.TemporaryDirectory(prefix="rigforge_wine_") as wine_prefix:
        xdg_dir = os.path.join(wine_prefix, "xdg")
        os.makedirs(xdg_dir, exist_ok=True)
        env = os.environ.copy()
        env["WINEPREFIX"] = wine_prefix
        env["XDG_RUNTIME_DIR"] = xdg_dir
        env["WINEDEBUG"] = "-all"
        env["WINEARCH"] = "win64"
        env["DISPLAY"] = ""
        mingw_bin = "/usr/x86_64-w64-mingw32/sys-root/mingw/bin"
        if os.path.isdir(mingw_bin):
            env["WINEPATH"] = to_win_path(mingw_bin)
        res = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if res.returncode != 0 or not out_exe.is_file():
            print("Windows .exe compilation failed:", file=sys.stderr)
            if res.stdout:
                print(res.stdout, file=sys.stderr)
            if res.stderr:
                print(res.stderr, file=sys.stderr)
            return False

    return True


def _sanitize_json(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else 0.0
    if isinstance(obj, dict):
        return {k: _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    return obj


def _write_json(path: Path, payload: Any, *, compact: bool = False) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = _sanitize_json(payload)
    if compact:
        text = json.dumps(clean, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=str)
    else:
        text = json.dumps(clean, ensure_ascii=False, allow_nan=False, indent=2, default=str) + "\n"
    raw = text.encode("utf-8")
    path.write_bytes(raw)
    return len(raw)


def _copy_frontend_to_docs(docs_dir: Path) -> None:
    """Copy frontend/ assets into docs/ using relative paths compatible with project subpaths."""
    frontend_dir = ROOT / "frontend"
    if not frontend_dir.is_dir():
        raise FileNotFoundError(f"Missing frontend directory: {frontend_dir}")

    docs_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("css", "js"):
        target_sub = docs_dir / sub
        if target_sub.exists():
            shutil.rmtree(target_sub)
        src_sub = frontend_dir / sub
        if src_sub.is_dir():
            shutil.copytree(src_sub, target_sub)

    index_html = (frontend_dir / "index.html").read_text(encoding="utf-8")
    index_html = re.sub(r'href="/(css/[^"]+)"', r'href="./\1"', index_html)
    index_html = re.sub(r'src="/(js/[^"]+)"', r'src="./\1"', index_html)
    (docs_dir / "index.html").write_text(index_html, encoding="utf-8")
    # Disable Jekyll processing on GitHub Pages
    (docs_dir / ".nojekyll").write_text("", encoding="utf-8")


def export_static_site(
    docs_dir: Path = DOCS_DIR,
    region: str = "IN",
    db_path: Optional[Path] = None,
    skip_sync: bool = False,
    min_parts: int = 0,
) -> int:
    """Run live store sync and export static GitHub Pages site + JSON snapshots into docs/."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    from backend.benchmarks import estimate_part_scores
    from backend.db import CATEGORIES, DESKTOP_CATEGORIES, Database, REGION_CURRENCY, utc_now_iso
    from backend.optimizer import USE_CASE_PROFILES, generate_dynamic_presets
    from backend.scrapers import SyncManager, refresh_fx_rates
    from backend.seed_data import seed_database

    reg = str(region or "IN").upper()
    curr = REGION_CURRENCY.get(reg, "INR")

    tmp_ctx = None
    if db_path is None:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="rigforge_static_")
        active_db_path = Path(tmp_ctx.name) / "rigforge_static.db"
    else:
        active_db_path = db_path

    import socket

    prev_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(12.0)
    db = Database(str(active_db_path))
    try:
        seed_database(db)
        sync_mgr = SyncManager(db, max_workers=9)

        # Keep per-request timeouts bounded so geo-blocked/tarpitted stores fail fast on CI
        for st in db.list_stores():
            cfg = dict(st.get("config") or {})
            cfg.setdefault("timeout", 10.0)
            cfg.setdefault("max_retries", 1)
            st_copy = dict(st)
            st_copy["config"] = cfg
            db.upsert_store(st_copy)

        print("Refreshing live FX rates...", flush=True)
        try:
            fx_res = refresh_fx_rates(db)
            print(f"FX rates: {fx_res.get('status', 'ok')} ({fx_res.get('source', 'default')})", flush=True)
        except Exception as exc:
            print(f"FX refresh fallback kept: {exc}", flush=True)

        if not skip_sync:
            print(f"Running live store sync for region {reg} across active scrapers...", flush=True)
            sync_res = sync_mgr.sync_now(region=reg)
            status = sync_res.get("status") or {}
            print(
                f"Sync complete: {status.get('completed_stores', 0)}/{status.get('total_stores', 0)} stores · "
                f"{status.get('imported_offers', 0)} offers · {status.get('new_parts', 0)} parts",
                flush=True,
            )
            for sid, sres in sorted((status.get("results") or {}).items()):
                if isinstance(sres, dict):
                    print(
                        f"  - {sid}: {sres.get('status')} (imported={sres.get('imported', 0)}"
                        + (f", err={sres.get('error')}" if sres.get("error") else "")
                        + ")",
                        flush=True,
                    )

        total_parts = db.count_parts()
        if total_parts == 0:
            print("ERROR: Live store sync produced 0 parts; refusing to overwrite static snapshot.", file=sys.stderr)
            return 1

        generated_at = utc_now_iso()
        last_synced = sync_mgr.get_last_synced() or generated_at

        # Export all authentic live parts with their live offers (no synthetic data)
        all_rows = db.connect().execute("SELECT * FROM parts ORDER BY category, perf_score DESC, name ASC").fetchall()
        all_part_ids = [str(r["id"]) for r in all_rows]
        offers_by_part = db.get_offers_map(all_part_ids)

        exported_parts: List[Dict[str, Any]] = []
        for r in all_rows:
            part = estimate_part_scores(db._row_to_part(r))
            pid = part["id"]
            raw_offers = offers_by_part.get(pid, [])
            if not raw_offers:
                continue
            compact_offers = []
            for o in raw_offers:
                compact_offers.append(
                    {
                        "store_id": o["store_id"],
                        "store_name": o["store_name"],
                        "region": o["region"],
                        "price_native": float(o["price_native"]),
                        "currency": o["currency"],
                        "mrp_native": float(o.get("mrp_native") or 0.0),
                        "price_usd": float(o.get("price_usd") or 0.0),
                        "in_stock": bool(o.get("in_stock", True)),
                        "stock_text": o.get("stock_text") or ("In Stock" if o.get("in_stock", True) else "Out of Stock"),
                        "shipping_native": float(o.get("shipping_native") or 0.0),
                        "url": o.get("url") or "",
                        "sku": o.get("sku") or "",
                        "last_checked": o.get("last_checked") or last_synced,
                    }
                )
            history, hist_stats = db.get_price_history(pid, region=reg)
            part_entry: Dict[str, Any] = {
                "id": pid,
                "category": part["category"],
                "name": part["name"],
                "brand": part["brand"],
                "model_key": part["model_key"],
                "specs": part.get("specs") or {},
                "perf_score": float(part.get("perf_score") or 0.0),
                "work_score": float(part.get("work_score") or 0.0),
                "tdp_watts": int(part.get("tdp_watts") or 0),
                "color": part.get("color") or "black",
                "has_rgb": bool(part.get("has_rgb", False)),
                "sff_friendly": bool(part.get("sff_friendly", False)),
                "image_url": part.get("image_url") or "",
                "release_year": int(part.get("release_year") or 2025),
                "used_multiplier": float(part.get("used_multiplier") or 0.72),
                "source": part.get("source") or "live_sync",
                "offers": compact_offers,
            }
            if part.get("msrp_usd"):
                part_entry["msrp_usd"] = float(part["msrp_usd"])
            if len(history) > 1:
                part_entry["history"] = [
                    {"recorded_at": h["recorded_at"], "price_native": float(h["price_native"])}
                    for h in history[-30:]
                ]
                part_entry["history_stats"] = hist_stats
            exported_parts.append(part_entry)

        if not exported_parts:
            print("ERROR: Exported parts list is empty after filtering live offers.", file=sys.stderr)
            return 1
        if min_parts > 0 and len(exported_parts) < min_parts:
            print(
                f"ERROR: Exported only {len(exported_parts)} live parts (minimum required: {min_parts}); "
                "refusing to publish degraded static snapshot.",
                file=sys.stderr,
            )
            return 1

        stores_list = db.list_stores()
        scrapers_list = sync_mgr.list_registered_scrapers(include_disabled=False, include_templates=False)
        fx_rates = db.get_fx_rates_with_meta()
        settings = db.get_settings()
        category_counts = db.get_category_counts()

        presets_by_region: Dict[str, Any] = {}
        for r_code, c_code in REGION_CURRENCY.items():
            presets_by_region[r_code] = generate_dynamic_presets(db, region=r_code, currency=c_code)

        default_presets = presets_by_region.get(reg) or generate_dynamic_presets(db, region=reg, currency=curr)

        bootstrap_payload = {
            "static_snapshot": True,
            "generated_at": generated_at,
            "regions": [
                {"code": "IN", "name": "India", "currency": "INR", "symbol": "₹"},
                {"code": "US", "name": "United States", "currency": "USD", "symbol": "$"},
                {"code": "UK", "name": "United Kingdom", "currency": "GBP", "symbol": "£"},
                {"code": "EU", "name": "Europe", "currency": "EUR", "symbol": "€"},
            ],
            "categories": CATEGORIES,
            "desktop_categories": DESKTOP_CATEGORIES,
            "use_cases": [
                {"id": k, "label": v["label"], "resolution": v["resolution"]}
                for k, v in USE_CASE_PROFILES.items()
            ],
            "stores": stores_list,
            "scrapers": scrapers_list,
            "fx_rates": fx_rates,
            "settings": settings,
            "builds": [],
            "presets": default_presets,
            "category_counts": category_counts,
            "total_parts": len(exported_parts),
            "alerts": [],
            "last_synced": last_synced,
            "sync_status": {
                **sync_mgr.get_status(),
                "running": False,
                "last_synced": last_synced,
            },
        }

        stores_payload = {
            "generated_at": generated_at,
            "stores": stores_list,
            "scrapers": scrapers_list,
            "last_synced": last_synced,
        }

        presets_payload = {
            **default_presets,
            "generated_at": generated_at,
            "last_synced": last_synced,
            "by_region": presets_by_region,
        }

        parts_payload = {
            "generated_at": generated_at,
            "last_synced": last_synced,
            "region": reg,
            "total": len(exported_parts),
            "items": exported_parts,
        }

        _copy_frontend_to_docs(docs_dir)
        data_dir = docs_dir / "data"
        b_sz = _write_json(data_dir / "bootstrap.json", bootstrap_payload, compact=False)
        s_sz = _write_json(data_dir / "stores.json", stores_payload, compact=False)
        pr_sz = _write_json(data_dir / "presets.json", presets_payload, compact=False)
        pt_sz = _write_json(data_dir / "parts.json", parts_payload, compact=True)

        total_site_bytes = sum(p.stat().st_size for p in docs_dir.rglob("*") if p.is_file())
        pages_limit_bytes = 1_000_000_000  # GitHub Pages published site limit (1 GB)
        warn_limit_bytes = 50_000_000
        out_label = docs_dir.name or str(docs_dir)
        print(f"Exported static site to {docs_dir}:", flush=True)
        print(f"  - {out_label}/data/bootstrap.json ({b_sz:,} bytes)", flush=True)
        print(f"  - {out_label}/data/stores.json    ({s_sz:,} bytes)", flush=True)
        print(f"  - {out_label}/data/presets.json   ({pr_sz:,} bytes)", flush=True)
        print(f"  - {out_label}/data/parts.json     ({pt_sz:,} bytes, {len(exported_parts)} live parts)", flush=True)
        print(
            f"  - Total static bundle:            {total_site_bytes:,} bytes "
            f"({total_site_bytes / (1024 * 1024):.2f} MiB)",
            flush=True,
        )
        if total_site_bytes > pages_limit_bytes:
            print(
                f"ERROR: Exported static site ({total_site_bytes:,} bytes) exceeds GitHub Pages 1 GB limit.",
                file=sys.stderr,
            )
            return 1
        if total_site_bytes > warn_limit_bytes:
            print(
                f"WARNING: Exported static site ({total_site_bytes / (1024 * 1024):.2f} MiB) exceeds 50 MiB target.",
                file=sys.stderr,
            )
        return 0
    finally:
        socket.setdefaulttimeout(prev_timeout)
        db.close_all()
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build RigForge standalone executables and static site snapshot")
    parser.add_argument("--skip-windows", action="store_true", help="Skip building dist/RigForge.exe")
    parser.add_argument("--skip-linux", action="store_true", help="Skip building Linux zipapp executables")
    parser.add_argument(
        "--export-static",
        action="store_true",
        help="Run live store sync across active scrapers and export static site + JSON snapshots to docs/",
    )
    parser.add_argument(
        "--static-region",
        default="IN",
        help="Region code to sync when running --export-static (default: IN)",
    )
    parser.add_argument(
        "--static-out",
        default=str(DOCS_DIR),
        help="Output directory for --export-static (default: docs/)",
    )
    parser.add_argument(
        "--static-db",
        default="",
        help="Optional SQLite DB path for --export-static (default: clean temporary DB)",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="With --export-static and --static-db, export existing DB without re-scraping",
    )
    parser.add_argument(
        "--min-parts",
        type=int,
        default=0,
        help="Optional minimum live part count required for --export-static (0 disables check)",
    )
    args = parser.parse_args()

    if args.export_static:
        db_opt = Path(args.static_db).resolve() if args.static_db else None
        return export_static_site(
            docs_dir=Path(args.static_out).resolve(),
            region=args.static_region,
            db_path=db_opt,
            skip_sync=args.no_sync and db_opt is not None,
            min_parts=max(0, args.min_parts),
        )

    ico = generate_ico(ICON_PATH)
    print(f"Generated icon: {ico} ({ico.stat().st_size:,} bytes)")

    pyz_path = DIST_DIR / "rigforge.pyz"
    linux_bin = DIST_DIR / "rigforge"
    exe_path = DIST_DIR / "RigForge.exe"

    if not args.skip_linux or not args.skip_windows:
        build_zipapp(pyz_path, linux_bin)
        print(f"Built cross-platform zipapp: {pyz_path} ({pyz_path.stat().st_size:,} bytes)")
        print(f"Built Linux executable:      {linux_bin} ({linux_bin.stat().st_size:,} bytes)")

    if not args.skip_windows:
        ok = build_windows_exe(pyz_path, ico, exe_path)
        if not ok:
            return 1
        print(f"Built Windows executable:    {exe_path} ({exe_path.stat().st_size:,} bytes)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
