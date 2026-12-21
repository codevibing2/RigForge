#!/usr/bin/env python3
"""RigForge PC Building Studio — Zero-dependency HTTP server & REST API."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import mimetypes
import os
import posixpath
import re
import signal
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import zipfile
import zipimport
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple


def _find_zip_archive(path: str) -> Optional[str]:
    """Return the enclosing zip/pyz archive path if `path` resides inside one."""
    cur = os.path.abspath(path)
    while True:
        if os.path.isfile(cur) and zipfile.is_zipfile(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _detect_runtime() -> Tuple[str, Optional[str], bool]:
    """Return (base_dir, zip_archive_path, is_packaged)."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
        return meipass, None, True
    loader = globals().get("__loader__")
    if isinstance(loader, zipimport.zipimporter):
        archive = os.path.abspath(loader.archive)
        return archive, archive, True
    archive = _find_zip_archive(__file__)
    if archive:
        return archive, archive, True
    return os.path.dirname(os.path.abspath(__file__)), None, False


def get_default_db_path(is_packaged: bool, base_dir: str) -> str:
    """Resolve the default SQLite path for source vs standalone executable runs."""
    if not is_packaged:
        return os.path.join(base_dir, "data", "rigforge.db")
    if sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(root, "RigForge", "rigforge.db")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "RigForge", "rigforge.db")
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(xdg, "rigforge", "rigforge.db")


BASE_DIR, ARCHIVE_PATH, IS_PACKAGED = _detect_runtime()
if not ARCHIVE_PATH and BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from backend.benchmarks import (
    analyze_performance,
    estimate_part_scores,
    generate_upgrade_advisor,
    recommend_monitors_and_peripherals,
)
from backend.compatibility import analyze_compatibility
from backend.db import (
    CATEGORIES,
    CURRENCY_SYMBOLS,
    DESKTOP_CATEGORIES,
    Database,
    REGION_CURRENCY,
    slugify_id,
)
from backend.exports import (
    export_csv,
    export_markdown,
    generate_dynamic_checklist,
    optimize_cart,
)
from backend.optimizer import USE_CASE_PROFILES, generate_builds, generate_dynamic_presets
from backend.scrapers import SyncManager, import_product_url, refresh_fx_rates
from backend.seed_data import seed_database
from backend.spec_parser import parse_product

FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
DEFAULT_DB_PATH = get_default_db_path(IS_PACKAGED, BASE_DIR)


class StaticAssetLoader:
    """Serves frontend assets from either a filesystem directory or a zipapp archive."""

    def __init__(self, frontend_dir: str, archive_path: Optional[str] = None, archive_prefix: str = "frontend") -> None:
        self.frontend_dir = os.path.normpath(frontend_dir)
        self.archive_path = archive_path
        self.archive_prefix = archive_prefix.strip("/")
        self._lock = threading.Lock()
        self._zip: Optional[zipfile.ZipFile] = None
        self._zip_names: Optional[set[str]] = None

    def _ensure_zip(self) -> Tuple[zipfile.ZipFile, set[str]]:
        if self._zip is None or self._zip_names is None:
            zf = zipfile.ZipFile(self.archive_path, "r")  # type: ignore[arg-type]
            self._zip = zf
            self._zip_names = set(zf.namelist())
        return self._zip, self._zip_names

    def close(self) -> None:
        with self._lock:
            if self._zip is not None:
                self._zip.close()
                self._zip = None
                self._zip_names = None

    @staticmethod
    def _guess_mime(name: str) -> str:
        mime, _ = mimetypes.guess_type(name)
        if name.endswith(".js"):
            return "application/javascript; charset=utf-8"
        if name.endswith(".css"):
            return "text/css; charset=utf-8"
        if name.endswith(".html"):
            return "text/html; charset=utf-8"
        return mime or "application/octet-stream"

    def read(self, rel_path: str) -> Tuple[Optional[bytes], str, int]:
        """Return (content_bytes, mime_type, http_status)."""
        raw_clean = urllib.parse.unquote(rel_path).replace("\\", "/").lstrip("/")
        if not raw_clean:
            raw_clean = "index.html"

        if self.archive_path:
            # Normalize POSIX path and reject traversal outside archive_prefix
            if "\x00" in raw_clean:
                return None, "application/json; charset=utf-8", 403
            norm = posixpath.normpath("/" + raw_clean).lstrip("/")
            if norm.startswith("..") or raw_clean.startswith("..") or "/../" in f"/{raw_clean}/":
                return None, "application/json; charset=utf-8", 403
            candidate = f"{self.archive_prefix}/{norm}" if norm else f"{self.archive_prefix}/index.html"
            with self._lock:
                zf, names = self._ensure_zip()
                if candidate not in names:
                    index_candidate = f"{candidate.rstrip('/')}/index.html"
                    if index_candidate in names:
                        candidate = index_candidate
                    elif not rel_path.startswith("/api/"):
                        candidate = f"{self.archive_prefix}/index.html"
                    else:
                        return None, "application/json; charset=utf-8", 404
                if candidate not in names:
                    return None, "application/json; charset=utf-8", 404
                data = zf.read(candidate)
            return data, self._guess_mime(candidate), 200

        if "\x00" in raw_clean:
            return None, "application/json; charset=utf-8", 403
        full_path = os.path.normpath(os.path.join(self.frontend_dir, raw_clean))
        try:
            common = os.path.commonpath([full_path, self.frontend_dir])
        except ValueError:
            return None, "application/json; charset=utf-8", 403
        if common != self.frontend_dir:
            return None, "application/json; charset=utf-8", 403
        if os.path.isdir(full_path):
            full_path = os.path.join(full_path, "index.html")
        if not os.path.isfile(full_path):
            if not rel_path.startswith("/api/"):
                full_path = os.path.join(self.frontend_dir, "index.html")
            else:
                return None, "application/json; charset=utf-8", 404
        if not os.path.isfile(full_path):
            return None, "application/json; charset=utf-8", 404
        with open(full_path, "rb") as f:
            data = f.read()
        return data, self._guess_mime(full_path), 200

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")


def resolve_build_parts(
    db: Database,
    parts_spec: Dict[str, Any],
    region: str,
    currency: str,
    used_mode: bool = False,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], float]:
    """Resolve build slots JSON into rich part dicts + resolved item list + subtotal."""
    all_pids: List[str] = []
    for slot, val in (parts_spec or {}).items():
        if slot == "extra_storage" and isinstance(val, list):
            for entry in val:
                if isinstance(entry, dict) and entry.get("part_id"):
                    all_pids.append(entry["part_id"])
                elif isinstance(entry, str):
                    all_pids.append(entry)
        elif isinstance(val, dict) and val.get("part_id"):
            all_pids.append(val["part_id"])
        elif isinstance(val, str):
            all_pids.append(val)

    parts_map = db.get_parts_map(all_pids)
    offers_map = db.get_offers_map(all_pids, region=region)

    resolved_dict: Dict[str, Any] = {}
    resolved_items: List[Dict[str, Any]] = []
    subtotal = 0.0

    def _humanize_part_id(pid: str) -> str:
        clean = re.sub(r"[-_]+", " ", str(pid or "")).strip()
        return clean.title() if clean else "Unavailable Part"

    def build_item(slot: str, entry: Any) -> Optional[Dict[str, Any]]:
        if isinstance(entry, str):
            pid = entry
            store_pref = ""
            locked = False
            custom_price = None
            saved_name = ""
        elif isinstance(entry, dict):
            pid = str(entry.get("part_id", ""))
            store_pref = str(entry.get("store_id", "") or "")
            locked = bool(entry.get("locked", False))
            custom_price = entry.get("custom_price")
            saved_name = str(entry.get("name", "") or "")
        else:
            return None
        if not pid:
            return None
        part = parts_map.get(pid)
        if not part:
            # Resilient placeholder for saved builds whose part_id was purged from catalog
            placeholder_part = {
                "id": pid,
                "category": "storage" if slot == "extra_storage" else slot,
                "name": saved_name or _humanize_part_id(pid),
                "brand": "Unavailable",
                "model_key": f"{slot}:{pid}",
                "specs": {},
                "perf_score": 0.0,
                "work_score": 0.0,
                "gaming_score": 0.0,
                "productivity_score": 0.0,
                "tdp_watts": 0,
                "tdp_w": 0,
                "color": "black",
                "has_rgb": False,
                "sff_friendly": False,
                "image_url": "",
                "missing_from_catalog": True,
            }
            return {
                "slot": slot,
                "part": placeholder_part,
                "locked": locked,
                "selected_store_id": "",
                "selected_store_name": "No live listing",
                "new_price": 0.0,
                "effective_price": 0.0,
                "currency": currency,
                "in_stock": False,
                "no_live_listing": True,
                "missing_from_catalog": True,
                "url": "",
                "last_synced": None,
                "store_urls": [],
                "shipping_display": 0.0,
                "offers": [],
                "is_converted": False,
            }

        part = estimate_part_scores(part)

        reg_offers = offers_map.get(pid, [])
        chosen_offer = None
        if store_pref:
            chosen_offer = next((o for o in reg_offers if o["store_id"] == store_pref), None)
        if not chosen_offer and reg_offers:
            chosen_offer = next((o for o in reg_offers if o["in_stock"]), reg_offers[0])
        is_converted = False
        if not chosen_offer:
            chosen_offer = db.get_best_offer(pid, region, in_stock_only=False, fallback_cross_region=True)
            is_converted = bool(chosen_offer and chosen_offer.get("is_converted"))

        no_live_listing = False
        if custom_price is not None and float(custom_price) >= 0:
            new_price = float(custom_price)
            effective_price = new_price
            store_id = "custom"
            store_name = "Custom Price"
            in_stock = True
            url = ""
            ship_disp = 0.0
            last_synced = None
        elif chosen_offer:
            new_price = db.convert_price(chosen_offer["price_native"], chosen_offer["currency"], currency)
            effective_price = new_price * float(part.get("used_multiplier", 0.72)) if used_mode else new_price
            if currency == "INR":
                effective_price = float(round(effective_price))
            else:
                effective_price = round(effective_price, 2)
            store_id = chosen_offer["store_id"]
            store_name = chosen_offer["store_name"] + (" (FX est.)" if is_converted else "")
            in_stock = bool(chosen_offer.get("in_stock", True))
            url = chosen_offer.get("url", "")
            ship_disp = db.convert_price(chosen_offer.get("shipping_native", 0), chosen_offer["currency"], currency)
            last_synced = chosen_offer.get("last_checked") or None
        else:
            new_price = 0.0
            effective_price = 0.0
            store_id = ""
            store_name = "No live listing"
            in_stock = False
            no_live_listing = True
            url = ""
            ship_disp = 0.0
            last_synced = None

        # Enrich available offers for inline store switcher dropdown
        formatted_offers = []
        for o in reg_offers:
            p_disp = db.convert_price(o["price_native"], o["currency"], currency)
            if used_mode:
                p_disp = p_disp * float(part.get("used_multiplier", 0.72))
            p_disp = float(round(p_disp)) if currency == "INR" else round(p_disp, 2)
            formatted_offers.append(
                {
                    "store_id": o["store_id"],
                    "store_name": o["store_name"],
                    "price": p_disp,
                    "currency": currency,
                    "in_stock": bool(o["in_stock"]),
                    "url": o.get("url", ""),
                    "last_synced": o.get("last_checked") or None,
                }
            )

        return {
            "slot": slot,
            "part": part,
            "locked": locked,
            "selected_store_id": store_id,
            "selected_store_name": store_name,
            "new_price": new_price,
            "effective_price": effective_price,
            "currency": currency,
            "in_stock": in_stock,
            "no_live_listing": no_live_listing,
            "missing_from_catalog": False,
            "url": url,
            "last_synced": last_synced,
            "store_urls": [o for o in formatted_offers if o.get("url")],
            "shipping_display": ship_disp,
            "offers": formatted_offers,
            "is_converted": is_converted,
        }

    ordered_slots = [
        "cpu", "gpu", "motherboard", "ram", "storage",
        "psu", "case", "cooler", "monitor", "keyboard", "mouse", "headset",
    ]
    for sl in ordered_slots:
        if sl in (parts_spec or {}) and parts_spec[sl]:
            item = build_item(sl, parts_spec[sl])
            if item:
                if not item.get("missing_from_catalog"):
                    resolved_dict[sl] = item["part"]
                resolved_items.append(item)
                subtotal += float(item["effective_price"])

    extras = (parts_spec or {}).get("extra_storage") or []
    if isinstance(extras, list) and extras:
        resolved_dict["extra_storage"] = []
        for idx, entry in enumerate(extras):
            item = build_item("extra_storage", entry)
            if item:
                item["extra_index"] = idx
                if not item.get("missing_from_catalog"):
                    resolved_dict["extra_storage"].append(item["part"])
                resolved_items.append(item)
                subtotal += float(item["effective_price"])

    return resolved_dict, resolved_items, round(subtotal, 2)


def run_full_analysis(
    db: Database,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    parts_spec = payload.get("parts") or {}
    region = str(payload.get("region") or "IN").upper()
    if region not in REGION_CURRENCY:
        region = "IN"
    currency = str(payload.get("currency") or REGION_CURRENCY[region]).upper()
    if currency not in CURRENCY_SYMBOLS:
        currency = REGION_CURRENCY[region]
    resolution = str(payload.get("resolution") or "1440p")
    upscaling = str(payload.get("upscaling") or "off")
    frame_gen = bool(payload.get("frame_gen", False))
    used_mode = bool(payload.get("used_mode", False))
    tax_pct = float(payload.get("tax_pct", 0.0) or 0.0)
    combo_pct = float(payload.get("combo_pct", 0.0) or 0.0)

    resolved_dict, resolved_items, subtotal = resolve_build_parts(
        db, parts_spec, region, currency, used_mode=used_mode
    )
    compat = analyze_compatibility(resolved_dict, used_mode=used_mode)
    perf = analyze_performance(
        resolved_dict,
        total_cost_display=subtotal,
        resolution=resolution,
        upscaling=upscaling,
        frame_gen=frame_gen,
    )
    cart = optimize_cart(
        resolved_items,
        db=db,
        region=region,
        currency=currency,
        tax_pct=tax_pct,
        combo_discount_pct=combo_pct,
        used_mode=used_mode,
    )
    monitors = recommend_monitors_and_peripherals(resolved_dict, perf, db, region, currency)
    upgrades = generate_upgrade_advisor(resolved_dict, compat, perf, db, region, currency, used_mode=used_mode)
    checklist = generate_dynamic_checklist(resolved_dict, compat)

    return {
        "region": region,
        "currency": currency,
        "used_mode": used_mode,
        "subtotal": subtotal,
        "last_synced": db.get_last_synced(),
        "resolved_items": resolved_items,
        "compatibility": compat,
        "performance": perf,
        "cart": cart,
        "monitor_matches": monitors,
        "upgrades": upgrades,
        "checklist": checklist,
    }


def _sanitize_json_value(obj: Any) -> Any:
    """Recursively replace non-finite floats (NaN/Inf) so JSON is always browser-safe."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else 0.0
    if isinstance(obj, dict):
        return {k: _sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json_value(v) for v in obj]
    if isinstance(obj, tuple):
        return [_sanitize_json_value(v) for v in obj]
    return obj


def _encode_json_bytes(data: Any) -> bytes:
    """Encode payload to valid UTF-8 JSON bytes without ever emitting NaN/Infinity."""
    try:
        return json.dumps(data, ensure_ascii=False, allow_nan=False, default=str).encode("utf-8")
    except ValueError:
        return json.dumps(_sanitize_json_value(data), ensure_ascii=False, allow_nan=False, default=str).encode("utf-8")


def _normalize_bind_host(host: str) -> str:
    """Normalize 'localhost' to explicit IPv4 '127.0.0.1' to prevent IPv4/IPv6 ::1 mismatches."""
    clean = (host or "127.0.0.1").strip()
    if not clean or clean.lower() == "localhost":
        return "127.0.0.1"
    return clean


class RigForgeHTTPServer(ThreadingHTTPServer):
    """Multi-threaded HTTP server tuned for concurrent SPA requests and clean restarts."""

    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False
    request_queue_size = 64


class RigForgeIPv6HTTPServer(RigForgeHTTPServer):
    """IPv6 variant used only when an explicit IPv6 bind address is requested."""

    address_family = socket.AF_INET6


def make_handler(db: Database, sync_mgr: SyncManager, asset_loader: Optional[StaticAssetLoader] = None):
    loader = asset_loader or StaticAssetLoader(FRONTEND_DIR, ARCHIVE_PATH)

    class RigForgeHandler(BaseHTTPRequestHandler):
        _response_started: bool = False

        def log_message(self, format: str, *args: Any) -> None:
            # Keep logs concise
            if os.environ.get("RIGFORGE_QUIET") == "1":
                return
            sys.stderr.write(f"[RigForge] {format % args}\n")

        def send_response(self, code: int, message: Optional[str] = None) -> None:
            self._response_started = True
            super().send_response(code, message)

        def finish(self) -> None:
            try:
                super().finish()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                db.close_thread_connection()

        def _send_cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Authorization")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")

        def _client_accepts_gzip(self) -> bool:
            accept_enc = self.headers.get("Accept-Encoding", "") if self.headers else ""
            return "gzip" in accept_enc.lower()

        def _write_body(self, body: bytes) -> None:
            try:
                self.wfile.write(body)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def _send_json(self, data: Any, status: int = 200) -> None:
            raw_body = _encode_json_bytes(data)
            use_gzip = len(raw_body) >= 4096 and self._client_accepts_gzip()
            body = gzip.compress(raw_body, compresslevel=5) if use_gzip else raw_body
            self.send_response(status)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if use_gzip:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self._write_body(body)

        def _send_error_json(self, message: str, status: int = 400) -> None:
            self._send_json({"error": str(message or f"HTTP {status}"), "status": status}, status=status)

        def _safe_send_error(self, message: str, status: int = 500) -> None:
            if self._response_started:
                return
            try:
                self._send_error_json(message, status=status)
            except Exception:
                try:
                    fallback = b'{"error":"Internal server error","status":500}'
                    self.send_response(status)
                    self._send_cors_headers()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(fallback)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self._write_body(fallback)
                except Exception:
                    pass

        def _read_json_body(self) -> Dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0") if self.headers else "0"
            try:
                length = int(raw_len or 0)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length <= 0:
                return {}
            if length > 20 * 1024 * 1024:
                raise ValueError("Request body too large")
            raw = self.rfile.read(length)
            if not raw:
                return {}
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid JSON request body: {exc}") from exc
            if not isinstance(parsed, dict):
                raise ValueError("JSON request body must be an object")
            return parsed

        def _serve_static(self, rel_path: str) -> None:
            data, mime, status = loader.read(rel_path)
            if status == 403:
                self._send_error_json("Forbidden", 403)
                return
            if status == 404 or data is None:
                self._send_error_json("Not found", 404)
                return
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self._write_body(data)

        def do_OPTIONS(self) -> None:
            self._response_started = False
            try:
                self._send_json({"ok": True}, status=200)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except Exception as exc:
                self._safe_send_error(str(exc), 500)

        def do_GET(self) -> None:
            self._response_started = False
            try:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)

                def q_one(key: str, default: str = "") -> str:
                    vals = qs.get(key)
                    return vals[0] if vals else default

                if path == "/api/health":
                    self._send_json(
                        {
                            "status": "ok",
                            "service": "rigforge",
                            "parts": db.count_parts(),
                            "last_synced": sync_mgr.get_last_synced(),
                        }
                    )
                    return

                if path == "/api/bootstrap":
                    settings = db.get_settings()
                    boot_reg = str(q_one("region") or settings.get("region") or "IN").upper()
                    boot_curr = str(q_one("currency") or REGION_CURRENCY.get(boot_reg, "INR")).upper()
                    self._send_json(
                        {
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
                            "stores": db.list_stores(),
                            "scrapers": sync_mgr.list_registered_scrapers(
                                include_disabled=False, include_templates=False
                            ),
                            "fx_rates": db.get_fx_rates_with_meta(),
                            "settings": settings,
                            "builds": db.list_builds(),
                            "presets": generate_dynamic_presets(db, region=boot_reg, currency=boot_curr),
                            "category_counts": db.get_category_counts(),
                            "total_parts": db.count_parts(),
                            "alerts": db.list_alerts(),
                            "last_synced": sync_mgr.get_last_synced(),
                            "sync_status": sync_mgr.get_status(),
                        }
                    )
                    return

                if path == "/api/presets":
                    region = q_one("region", "IN").upper()
                    currency = q_one("currency", REGION_CURRENCY.get(region, "INR")).upper()
                    used_mode = q_one("used_mode") in ("1", "true", "yes")
                    self._send_json(generate_dynamic_presets(db, region=region, currency=currency, used_mode=used_mode))
                    return

                if path == "/api/parts":
                    region = q_one("region", "IN").upper()
                    currency = q_one("currency", REGION_CURRENCY.get(region, "INR")).upper()
                    min_p = float(q_one("min_price")) if q_one("min_price") else None
                    max_p = float(q_one("max_price")) if q_one("max_price") else None
                    res = db.list_parts_with_offers(
                        category=q_one("category", "all"),
                        q=q_one("q", ""),
                        region=region,
                        currency=currency,
                        in_stock=q_one("in_stock") in ("1", "true", "yes"),
                        deals_only=q_one("deals_only") in ("1", "true", "yes"),
                        color=q_one("color", "any"),
                        brand=q_one("brand", "any"),
                        socket=q_one("socket", "any"),
                        ddr_type=q_one("ddr_type", "any"),
                        form_factor=q_one("form_factor", "any"),
                        min_price=min_p,
                        max_price=max_p,
                        used_mode=q_one("used_mode") in ("1", "true", "yes"),
                        sort=q_one("sort", "value"),
                        page=max(1, int(q_one("page", "1") or 1)),
                        limit=min(200, max(1, int(q_one("limit", "60") or 60))),
                        include_laptops=q_one("include_laptops") in ("1", "true", "yes"),
                    )
                    # Optional live compatibility filtering against passed build_parts JSON
                    compat_build_raw = q_one("compat_parts")
                    compat_cat = q_one("category", "all")
                    if compat_build_raw and compat_cat not in ("all", "laptop"):
                        try:
                            b_spec = json.loads(compat_build_raw)
                            base_dict, _, _ = resolve_build_parts(db, b_spec, region, currency)
                            compatible_items = []
                            for it in res["items"]:
                                trial = dict(base_dict)
                                trial[compat_cat] = it
                                c = analyze_compatibility(trial)
                                if c["error_count"] == 0:
                                    it["compat_ok"] = True
                                    compatible_items.append(it)
                            res["items"] = compatible_items
                            res["total"] = len(compatible_items)
                        except Exception:
                            pass
                    if q_one("compact") in ("1", "true", "yes"):
                        for it in res.get("items", []):
                            it.pop("offers", None)
                    res["last_synced"] = sync_mgr.get_last_synced()
                    self._send_json(res)
                    return

                m_part = re.match(r"^/api/parts/([^/]+)$", path)
                if m_part:
                    pid = urllib.parse.unquote(m_part.group(1))
                    part = db.get_part(pid)
                    if not part:
                        self._send_error_json("Part not found", 404)
                        return
                    region = q_one("region", "IN").upper()
                    offers_reg = db.get_offers_for_part(pid, region=region)
                    offers_all = db.get_offers_for_part(pid)
                    for offer in offers_reg:
                        offer["last_synced"] = offer.get("last_checked") or None
                    for offer in offers_all:
                        offer["last_synced"] = offer.get("last_checked") or None
                    part_last_synced = max(
                        (str(o.get("last_checked") or "") for o in (offers_reg or offers_all) if o.get("last_checked")),
                        default="",
                    ) or None
                    store_urls = [
                        {
                            "store_id": o["store_id"],
                            "store_name": o["store_name"],
                            "url": o.get("url", ""),
                            "price_native": float(o["price_native"]),
                            "currency": o["currency"],
                            "in_stock": bool(o["in_stock"]),
                            "last_synced": o.get("last_checked") or None,
                        }
                        for o in offers_reg
                        if o.get("url")
                    ]
                    history, stats = db.get_price_history(pid, region=region)
                    alerts = [a for a in db.list_alerts() if a["part_id"] == pid]
                    self._send_json(
                        {
                            "part": part,
                            "region": region,
                            "offers": offers_reg,
                            "all_offers": offers_all,
                            "store_urls": store_urls,
                            "last_synced": part_last_synced,
                            "global_last_synced": sync_mgr.get_last_synced(),
                            "history": history,
                            "history_stats": stats,
                            "alerts": alerts,
                        }
                    )
                    return

                if path == "/api/builds":
                    self._send_json({"builds": db.list_builds()})
                    return

                m_build = re.match(r"^/api/builds/([^/]+)$", path)
                if m_build:
                    b = db.get_build(urllib.parse.unquote(m_build.group(1)))
                    if not b:
                        self._send_error_json("Build not found", 404)
                        return
                    self._send_json(b)
                    return

                if path == "/api/stores":
                    reg_filter = q_one("region") or None
                    self._send_json(
                        {
                            "stores": db.list_stores(reg_filter),
                            "scrapers": sync_mgr.list_registered_scrapers(
                                include_disabled=q_one("include_disabled") in ("1", "true", "yes"),
                                include_templates=q_one("include_templates") in ("1", "true", "yes"),
                                region=reg_filter,
                            ),
                            "last_synced": sync_mgr.get_last_synced(),
                        }
                    )
                    return

                if path == "/api/sync/status":
                    self._send_json(sync_mgr.get_status())
                    return

                if path == "/api/sync/scrapers":
                    self._send_json(
                        {
                            "scrapers": sync_mgr.list_registered_scrapers(
                                include_disabled=q_one("include_disabled") in ("1", "true", "yes"),
                                include_templates=q_one("include_templates") in ("1", "true", "yes"),
                                region=q_one("region") or None,
                            ),
                            "last_synced": sync_mgr.get_last_synced(),
                            "discovery_errors": sync_mgr.registry.discovery_errors,
                        }
                    )
                    return

                if path == "/api/alerts":
                    self._send_json({"alerts": db.list_alerts()})
                    return

                if path.startswith("/api/"):
                    self._send_error_json("API endpoint not found", 404)
                    return

                self._serve_static(path)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except ValueError as exc:
                self._safe_send_error(str(exc), 400)
            except Exception as exc:
                self._safe_send_error(str(exc), 500)

        def do_POST(self) -> None:
            self._response_started = False
            try:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                body = self._read_json_body()

                if path == "/api/analyze":
                    self._send_json(run_full_analysis(db, body))
                    return

                if path == "/api/autobuild":
                    region = str(body.get("region") or "IN").upper()
                    currency = str(body.get("currency") or REGION_CURRENCY.get(region, "INR")).upper()
                    budget = float(body.get("budget") or (120000 if currency == "INR" else 1400))
                    use_case = str(body.get("use_case") or "1440p_gaming")
                    priorities = body.get("priorities") or {}
                    constraints = body.get("constraints") or {}
                    self._send_json(
                        generate_builds(
                            db=db,
                            budget_native=budget,
                            region=region,
                            currency=currency,
                            use_case=use_case,
                            priorities=priorities,
                            constraints=constraints,
                        )
                    )
                    return

                if path == "/api/builds":
                    saved = db.save_build(body)
                    self._send_json(saved, status=201)
                    return

                if path == "/api/compare":
                    build_ids = body.get("build_ids") or []
                    region = str(body.get("region") or "IN").upper()
                    currency = str(body.get("currency") or REGION_CURRENCY.get(region, "INR")).upper()
                    resolution = str(body.get("resolution") or "1440p")
                    compared = []
                    for bid in build_ids[:4]:
                        b = db.get_build(bid)
                        if not b:
                            continue
                        analysis = run_full_analysis(
                            db,
                            {
                                "parts": b["parts"],
                                "region": region,
                                "currency": currency,
                                "resolution": resolution,
                                "used_mode": b.get("used_mode", False),
                            },
                        )
                        compared.append({"build": b, "analysis": analysis})
                    self._send_json({"compared": compared, "currency": currency, "resolution": resolution})
                    return

                if path == "/api/export":
                    fmt = str(body.get("format") or "markdown").lower()
                    build_name = str(body.get("name") or "RigForge Custom Build")
                    region = str(body.get("region") or "IN").upper()
                    currency = str(body.get("currency") or REGION_CURRENCY.get(region, "INR")).upper()
                    analysis = run_full_analysis(
                        db,
                        {
                            "parts": body.get("parts") or {},
                            "region": region,
                            "currency": currency,
                            "used_mode": bool(body.get("used_mode", False)),
                            "tax_pct": float(body.get("tax_pct", 0) or 0),
                            "combo_pct": float(body.get("combo_pct", 0) or 0),
                        },
                    )
                    if fmt == "csv":
                        content = export_csv(analysis["resolved_items"], currency)
                    elif fmt == "json":
                        content = json.dumps(
                            {
                                "name": build_name,
                                "region": region,
                                "currency": currency,
                                "parts": body.get("parts") or {},
                                "total": analysis["cart"]["split"]["total"],
                            },
                            indent=2,
                        )
                    else:
                        content = export_markdown(build_name, analysis["resolved_items"], analysis, currency)
                    self._send_json({"format": fmt, "content": content})
                    return

                if path == "/api/parts/custom":
                    name = str(body.get("name", "")).strip()
                    category = str(body.get("category", "gpu")).strip().lower()
                    price = float(body.get("price", 0) or 0)
                    region = str(body.get("region", "IN")).upper()
                    currency = str(body.get("currency", REGION_CURRENCY.get(region, "INR"))).upper()
                    store_name = str(body.get("store_name", "Custom Store")).strip() or "Custom Store"
                    url = str(body.get("url", "")).strip()
                    if not name or price <= 0:
                        self._send_error_json("Name and positive price are required", 400)
                        return
                    price_usd = db.convert_price(price, currency, "USD")
                    parsed = parse_product(
                        title=name,
                        category_hint=category,
                        vendor=str(body.get("brand", "")),
                        price_usd=price_usd,
                        source="manual",
                    ) or {
                        "category": category,
                        "name": name,
                        "brand": str(body.get("brand", "Custom")) or "Custom",
                        "model_key": f"{category}:{slugify_id('', name)}",
                        "specs": body.get("specs") or {},
                        "perf_score": float(body.get("perf_score", 400)),
                        "work_score": float(body.get("work_score", 400)),
                        "tdp_watts": int(body.get("tdp_watts", 0)),
                        "color": str(body.get("color", "black")),
                        "has_rgb": bool(body.get("has_rgb", False)),
                        "sff_friendly": False,
                        "image_url": "",
                        "release_year": 2025,
                        "used_multiplier": 0.72,
                        "source": "manual",
                    }
                    if isinstance(body.get("specs"), dict):
                        parsed["specs"].update(body["specs"])
                    offer = {
                        "store_id": slugify_id("custom", store_name),
                        "store_name": store_name,
                        "region": region,
                        "price_native": price,
                        "currency": currency,
                        "mrp_native": 0.0,
                        "price_usd": round(price_usd, 2),
                        "in_stock": bool(body.get("in_stock", True)),
                        "stock_text": "In Stock" if body.get("in_stock", True) else "Out of Stock",
                        "shipping_native": 0.0,
                        "url": url,
                        "sku": "",
                    }
                    pid, _ = db.upsert_part_and_offer(parsed, offer)
                    self._send_json({"part_id": pid, "part": db.get_part(pid)}, status=201)
                    return

                if path == "/api/import-url":
                    url = str(body.get("url", "")).strip()
                    region = str(body.get("region", "IN")).upper()
                    cat_hint = str(body.get("category_hint", "")).strip()
                    save = bool(body.get("save", True))
                    if not url:
                        self._send_error_json("URL is required", 400)
                        return
                    res = import_product_url(db, url, region=region, category_hint=cat_hint, save_to_db=save)
                    self._send_json(res)
                    return

                if path == "/api/stores":
                    name = str(body.get("name", "")).strip()
                    base_url = str(body.get("base_url", "")).strip().rstrip("/")
                    platform = str(body.get("platform", "shopify")).strip().lower()
                    region = str(body.get("region", "IN")).upper()
                    currency = str(body.get("currency", REGION_CURRENCY.get(region, "INR"))).upper()
                    if not name or not base_url.startswith("http"):
                        self._send_error_json("Valid store name and http(s) base_url are required", 400)
                        return
                    sid = slugify_id("store", name)
                    store = {
                        "id": sid,
                        "name": name,
                        "region": region,
                        "currency": currency,
                        "platform": platform if platform in ("shopify", "woocommerce", "html_jsonld", "manual") else "shopify",
                        "base_url": base_url,
                        "config": {"shipping_fee": float(body.get("shipping_fee", 0) or 0), "max_pages": 2},
                        "enabled": True,
                    }
                    db.upsert_store(store)
                    self._send_json({"store": db.get_store(sid)}, status=201)
                    return

                if path == "/api/sync/start":
                    store_ids = body.get("store_ids")
                    region = body.get("region")
                    include_dataset = bool(body.get("include_dataset", False))
                    categories = body.get("categories")
                    plugins_only = bool(body.get("plugins_only", False))
                    self._send_json(
                        sync_mgr.start_sync(
                            store_ids=store_ids,
                            region=region,
                            include_dataset=include_dataset,
                            categories=categories,
                            plugins_only=plugins_only,
                        )
                    )
                    return

                if path in ("/api/sync/run", "/api/sync/manual"):
                    store_ids = body.get("store_ids")
                    region = body.get("region")
                    include_dataset = bool(body.get("include_dataset", False))
                    categories = body.get("categories")
                    plugins_only = bool(body.get("plugins_only", False))
                    background = bool(body.get("background", False))
                    if background:
                        res = sync_mgr.start_sync(
                            store_ids=store_ids,
                            region=region,
                            include_dataset=include_dataset,
                            categories=categories,
                            plugins_only=plugins_only,
                        )
                    else:
                        res = sync_mgr.sync_now(
                            store_ids=store_ids,
                            region=region,
                            include_dataset=include_dataset,
                            categories=categories,
                            plugins_only=plugins_only,
                        )
                    self._send_json(res)
                    return

                if path == "/api/sync/background":
                    enabled = bool(body.get("enabled", True))
                    interval_seconds = int(body.get("interval_seconds", 3600) or 3600)
                    region = body.get("region")
                    plugins_only = bool(body.get("plugins_only", False))
                    cfg = sync_mgr.configure_background_sync(
                        enabled=enabled,
                        interval_seconds=interval_seconds,
                        region=region,
                        plugins_only=plugins_only,
                    )
                    self._send_json({"background_sync": cfg, "status": sync_mgr.get_status()})
                    return

                m_sync_store = re.match(r"^/api/sync/store/([^/]+)$", path)
                if m_sync_store:
                    sid = urllib.parse.unquote(m_sync_store.group(1))
                    categories = body.get("categories")
                    background = bool(body.get("background", False))
                    if background:
                        res = sync_mgr.start_sync(store_ids=[sid], categories=categories)
                    else:
                        res = sync_mgr.sync_now(store_ids=[sid], categories=categories)
                    self._send_json(res)
                    return

                if path == "/api/fx/refresh":
                    self._send_json(refresh_fx_rates(db))
                    return

                if path == "/api/alerts":
                    part_id = str(body.get("part_id", "")).strip()
                    region = str(body.get("region", "IN")).upper()
                    target = float(body.get("target_price", 0) or 0)
                    currency = str(body.get("currency", REGION_CURRENCY.get(region, "INR"))).upper()
                    if not part_id or target <= 0:
                        self._send_error_json("part_id and positive target_price required", 400)
                        return
                    alert = db.create_alert(part_id, region, target, currency)
                    self._send_json({"alert": alert}, status=201)
                    return

                if path == "/api/settings":
                    for k, v in body.items():
                        db.set_setting(k, v)
                    self._send_json({"settings": db.get_settings()})
                    return

                self._send_error_json("API endpoint not found", 404)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except ValueError as exc:
                self._safe_send_error(str(exc), 400)
            except Exception as exc:
                self._safe_send_error(str(exc), 500)

        def do_PUT(self) -> None:
            self._response_started = False
            try:
                parsed = urllib.parse.urlparse(self.path)
                m_build = re.match(r"^/api/builds/([^/]+)$", parsed.path)
                if m_build:
                    bid = urllib.parse.unquote(m_build.group(1))
                    body = self._read_json_body()
                    body["id"] = bid
                    saved = db.save_build(body)
                    self._send_json(saved)
                    return
                self._send_error_json("API endpoint not found", 404)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except ValueError as exc:
                self._safe_send_error(str(exc), 400)
            except Exception as exc:
                self._safe_send_error(str(exc), 500)

        def do_DELETE(self) -> None:
            self._response_started = False
            try:
                parsed = urllib.parse.urlparse(self.path)
                m_build = re.match(r"^/api/builds/([^/]+)$", parsed.path)
                if m_build:
                    ok = db.delete_build(urllib.parse.unquote(m_build.group(1)))
                    self._send_json({"deleted": ok}, status=200 if ok else 404)
                    return
                m_store = re.match(r"^/api/stores/([^/]+)$", parsed.path)
                if m_store:
                    ok = db.delete_store(urllib.parse.unquote(m_store.group(1)))
                    self._send_json({"deleted": ok}, status=200 if ok else 404)
                    return
                m_alert = re.match(r"^/api/alerts/(\d+)$", parsed.path)
                if m_alert:
                    ok = db.delete_alert(int(m_alert.group(1)))
                    self._send_json({"deleted": ok}, status=200 if ok else 404)
                    return
                self._send_error_json("API endpoint not found", 404)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except ValueError as exc:
                self._safe_send_error(str(exc), 400)
            except Exception as exc:
                self._safe_send_error(str(exc), 500)

    return RigForgeHandler


def _bind_server(
    host: str,
    port: int,
    handler_cls: type[BaseHTTPRequestHandler],
    fallback_ports: bool = False,
) -> ThreadingHTTPServer:
    bind_host = _normalize_bind_host(host)
    server_cls = RigForgeIPv6HTTPServer if ":" in bind_host else RigForgeHTTPServer
    if not fallback_ports:
        return server_cls((bind_host, port), handler_cls)
    candidates = list(range(port, port + 16)) + [0]
    last_exc: Optional[OSError] = None
    for cand in candidates:
        try:
            return server_cls((bind_host, cand), handler_cls)
        except OSError as exc:
            last_exc = exc
            if getattr(exc, "errno", None) not in (48, 98, 10048):
                raise
    raise last_exc or OSError("Unable to bind an available port")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: str = DEFAULT_DB_PATH,
    fallback_ports: bool = False,
) -> Tuple[ThreadingHTTPServer, Database, SyncManager]:
    db = Database(db_path)
    seed_database(db)
    sync_mgr = SyncManager(db)
    asset_loader = StaticAssetLoader(FRONTEND_DIR, ARCHIVE_PATH)
    server = _bind_server(host, port, make_handler(db, sync_mgr, asset_loader), fallback_ports=fallback_ports)
    server._rigforge_assets = asset_loader  # type: ignore[attr-defined]
    return server, db, sync_mgr


def main(default_open: bool = False) -> None:
    # Avoid UnicodeEncodeError on Windows cp1252 consoles (currency symbols, paths, etc.)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    parser = argparse.ArgumentParser(description="RigForge PC Building Studio")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Port number (default 8765 with auto-fallback)")
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="SQLite database file path")
    parser.add_argument("--open", dest="open_browser", action="store_true", default=default_open, help="Open browser automatically")
    parser.add_argument("--no-open", dest="open_browser", action="store_false", help="Do not open browser automatically")
    args = parser.parse_args()

    requested_port = 8765 if args.port is None else args.port
    fallback = args.port is None
    server, db, sync_mgr = create_server(
        host=args.host,
        port=requested_port,
        db_path=args.db,
        fallback_ports=fallback,
    )
    bound_host, bound_port = server.server_address[:2]
    display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "", "localhost") else bound_host
    if ":" in display_host and not display_host.startswith("["):
        display_host = f"[{display_host}]"
    url = f"http://{display_host}:{bound_port}"
    print(f"RigForge Studio running at {url} ({db.count_parts()} parts loaded)", flush=True)
    print(f"Database: {os.path.abspath(args.db)}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)

    def _request_shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig_name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _request_shutdown)
            except (ValueError, OSError):
                pass

    stop_open = threading.Event()
    if args.open_browser:
        def _wait_and_open() -> None:
            health_url = f"{url}/api/health"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + 15.0
            while not stop_open.is_set() and time.monotonic() < deadline:
                try:
                    with opener.open(health_url, timeout=1.5) as resp:
                        if resp.status == 200:
                            break
                except Exception:
                    stop_open.wait(0.15)
            if not stop_open.is_set():
                try:
                    webbrowser.open(url)
                except Exception:
                    pass

        threading.Thread(target=_wait_and_open, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down RigForge Studio...", flush=True)
    finally:
        stop_open.set()
        sync_mgr.stop_background_sync()
        asset_loader = getattr(server, "_rigforge_assets", None)
        if asset_loader is not None:
            asset_loader.close()
        db.close_all()
        server.server_close()


if __name__ == "__main__":
    main(default_open=bool(getattr(sys, "frozen", False)))
