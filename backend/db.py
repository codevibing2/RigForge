"""Thread-safe SQLite database layer for RigForge PC Building Studio."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, TypeVar

T = TypeVar("T")

DEFAULT_FX_RATES: Dict[str, float] = {
    "USD": 1.0,
    "INR": 85.5,
    "GBP": 0.79,
    "EUR": 0.92,
}

REGION_CURRENCY: Dict[str, str] = {
    "IN": "INR",
    "US": "USD",
    "UK": "GBP",
    "EU": "EUR",
}

CURRENCY_SYMBOLS: Dict[str, str] = {
    "INR": "₹",
    "USD": "$",
    "GBP": "£",
    "EUR": "€",
}

DESKTOP_CATEGORIES = [
    "cpu",
    "gpu",
    "motherboard",
    "ram",
    "storage",
    "psu",
    "case",
    "cooler",
    "monitor",
    "keyboard",
    "mouse",
    "headset",
]

CATEGORIES = DESKTOP_CATEGORIES + [
    "laptop",
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


_SEARCH_QUERY_RE = re.compile(r"(?:^|&)(?:q|s|k|search|keyword|search_query)=", re.IGNORECASE)
_PRODUCT_QUERY_RE = re.compile(r"(?:^|&)(?:product_id|p|id|pid|sku)=", re.IGNORECASE)


def is_valid_product_url(url: Any) -> bool:
    """Return True only for canonical http(s) product URLs (rejecting empty, root-only, or search-only URLs)."""
    raw = str(url or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return False
    try:
        parsed = urllib.parse.urlsplit(raw)
    except Exception:
        return False
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return False

    path_low = (parsed.path or "").lower()
    path_stripped = path_low.strip("/")
    query_low = (parsed.query or "").lower()

    # Reject placeholder search-only URLs
    if "/search" in path_low or path_stripped in ("s", "search", "find", "catalogsearch/result"):
        return False
    if "route=product/search" in query_low:
        return False
    if _SEARCH_QUERY_RE.search(query_low) and path_stripped in ("", "s", "search", "index.php", "shop", "products"):
        return False

    # Reject bare domain roots without a product path or product query parameter
    if not path_stripped and not _PRODUCT_QUERY_RE.search(query_low):
        return False

    return True


def is_valid_offer(offer_data: Dict[str, Any]) -> bool:
    """Return True only when an offer has a valid positive price and a canonical product URL."""
    if not isinstance(offer_data, dict):
        return False
    try:
        price = float(offer_data.get("price_native", 0) or 0)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(price) or price <= 0:
        return False
    return is_valid_product_url(offer_data.get("url"))


def slugify_id(prefix: str, text: str) -> str:
    import re

    clean = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(clean) > 64:
        digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:8]
        clean = f"{clean[:55]}-{digest}"
    return f"{prefix}-{clean}" if prefix else clean


class Database:
    """Thread-safe SQLite database wrapper with WAL mode and write locking."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._local = threading.local()
        self._all_conns: List[sqlite3.Connection] = []
        self._conn_lock = threading.Lock()
        self._write_lock = threading.RLock()
        self._fx_cache: Optional[Dict[str, float]] = None
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            # Configure per-connection pragmas without acquiring _write_lock or re-setting WAL
            conn.execute("PRAGMA busy_timeout=15000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            with self._conn_lock:
                self._all_conns.append(conn)
            self._local.conn = conn
        return conn

    def _run_write(self, fn: Callable[[sqlite3.Connection], T], retries: int = 5) -> T:
        """Execute a SQLite write transaction with write-lock serialization and lock-retry backoff."""
        last_exc: Optional[Exception] = None
        for attempt in range(max(1, retries)):
            with self._write_lock:
                conn = self.connect()
                try:
                    result = fn(conn)
                    conn.commit()
                    return result
                except sqlite3.OperationalError as exc:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    msg = str(exc).lower()
                    if ("locked" in msg or "busy" in msg) and attempt + 1 < retries:
                        last_exc = exc
                    else:
                        raise
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
            time.sleep(min(0.05 * (2 ** attempt), 1.0))
        if last_exc:
            raise last_exc
        raise sqlite3.OperationalError("SQLite write failed after retries")

    def close_thread_connection(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            with self._conn_lock:
                try:
                    self._all_conns.remove(conn)
                except ValueError:
                    pass
            self._local.conn = None

    def close_all(self) -> None:
        with self._conn_lock:
            conns = list(self._all_conns)
            self._all_conns.clear()
        for c in conns:
            try:
                c.close()
            except Exception:
                pass
        self._local = threading.local()

    def init_schema(self) -> None:
        with self._write_lock:
            conn = self.connect()
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS parts (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    name TEXT NOT NULL,
                    brand TEXT NOT NULL,
                    model_key TEXT NOT NULL,
                    specs_json TEXT NOT NULL DEFAULT '{}',
                    perf_score REAL DEFAULT 0,
                    work_score REAL DEFAULT 0,
                    tdp_watts INTEGER DEFAULT 0,
                    color TEXT DEFAULT 'black',
                    has_rgb INTEGER DEFAULT 0,
                    sff_friendly INTEGER DEFAULT 0,
                    image_url TEXT DEFAULT '',
                    release_year INTEGER DEFAULT 2025,
                    used_multiplier REAL DEFAULT 0.72,
                    source TEXT DEFAULT 'curated',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_parts_category ON parts(category);
                CREATE INDEX IF NOT EXISTS idx_parts_model_key ON parts(model_key);
                CREATE INDEX IF NOT EXISTS idx_parts_brand ON parts(brand);

                CREATE TABLE IF NOT EXISTS offers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    part_id TEXT NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
                    store_id TEXT NOT NULL,
                    store_name TEXT NOT NULL,
                    region TEXT NOT NULL,
                    price_native REAL NOT NULL,
                    currency TEXT NOT NULL,
                    mrp_native REAL DEFAULT 0,
                    price_usd REAL NOT NULL,
                    in_stock INTEGER DEFAULT 1,
                    stock_text TEXT DEFAULT 'In Stock',
                    shipping_native REAL DEFAULT 0,
                    url TEXT DEFAULT '',
                    sku TEXT DEFAULT '',
                    last_checked TEXT NOT NULL,
                    UNIQUE(part_id, store_id, region)
                );

                CREATE INDEX IF NOT EXISTS idx_offers_part_region ON offers(part_id, region);
                CREATE INDEX IF NOT EXISTS idx_offers_region_stock ON offers(region, in_stock);

                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    part_id TEXT NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
                    store_id TEXT NOT NULL,
                    region TEXT NOT NULL,
                    price_native REAL NOT NULL,
                    currency TEXT NOT NULL,
                    in_stock INTEGER DEFAULT 1,
                    recorded_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_history_part_region_time
                    ON price_history(part_id, region, recorded_at);

                CREATE TABLE IF NOT EXISTS stores (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    region TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    config_json TEXT DEFAULT '{}',
                    enabled INTEGER DEFAULT 1,
                    last_sync_at TEXT,
                    last_status TEXT DEFAULT 'ready',
                    last_count INTEGER DEFAULT 0,
                    last_error TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS builds (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    region TEXT DEFAULT 'IN',
                    budget_native REAL DEFAULT 120000,
                    use_case TEXT DEFAULT '1440p_gaming',
                    used_mode INTEGER DEFAULT 0,
                    parts_json TEXT NOT NULL DEFAULT '{}',
                    checklist_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS price_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    part_id TEXT NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
                    region TEXT NOT NULL,
                    target_price_native REAL NOT NULL,
                    currency TEXT NOT NULL,
                    active INTEGER DEFAULT 1,
                    triggered INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fx_rates (
                    currency TEXT PRIMARY KEY,
                    rate_per_usd REAL NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            now = utc_now_iso()
            for cur, rate in DEFAULT_FX_RATES.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO fx_rates (currency, rate_per_usd, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (cur, rate, now),
                )
            self._cleanup_dead_listings_in_tx(conn)
            self._migrate_catalog_parts_in_tx(conn)
            conn.commit()

    def _cleanup_dead_listings_in_tx(self, conn: sqlite3.Connection) -> Dict[str, int]:
        """Purge invalid/dead offers and orphaned parts not referenced by any saved build."""
        offer_rows = conn.execute(
            "SELECT id, url, price_native, last_checked FROM offers"
        ).fetchall()
        dead_offer_ids: List[int] = []
        for row in offer_rows:
            price = row["price_native"]
            last_checked = str(row["last_checked"] or "").strip()
            url = row["url"]
            valid_price = False
            try:
                p_val = float(price)
                valid_price = math.isfinite(p_val) and p_val > 0
            except (TypeError, ValueError):
                valid_price = False
            if not valid_price or not last_checked or not is_valid_product_url(url):
                dead_offer_ids.append(int(row["id"]))

        for i in range(0, len(dead_offer_ids), 500):
            chunk = dead_offer_ids[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM offers WHERE id IN ({placeholders})", chunk)

        # Preserve any part_ids referenced by user-saved builds
        referenced_part_ids: Set[str] = set()
        build_rows = conn.execute("SELECT parts_json FROM builds").fetchall()
        for brow in build_rows:
            try:
                parts_spec = json.loads(brow["parts_json"] or "{}")
            except Exception:
                continue
            if not isinstance(parts_spec, dict):
                continue
            for slot, val in parts_spec.items():
                if slot == "extra_storage" and isinstance(val, list):
                    for entry in val:
                        if isinstance(entry, dict) and entry.get("part_id"):
                            referenced_part_ids.add(str(entry["part_id"]))
                        elif isinstance(entry, str) and entry.strip():
                            referenced_part_ids.add(entry.strip())
                elif isinstance(val, dict) and val.get("part_id"):
                    referenced_part_ids.add(str(val["part_id"]))
                elif isinstance(val, str) and val.strip():
                    referenced_part_ids.add(val.strip())

        orphan_rows = conn.execute(
            """
            SELECT p.id FROM parts p
            LEFT JOIN offers o ON o.part_id = p.id
            WHERE o.id IS NULL
            """
        ).fetchall()
        orphan_part_ids = [
            str(r["id"]) for r in orphan_rows if str(r["id"]) not in referenced_part_ids
        ]

        for i in range(0, len(orphan_part_ids), 500):
            chunk = orphan_part_ids[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM parts WHERE id IN ({placeholders})", chunk)

        return {"deleted_offers": len(dead_offer_ids), "deleted_parts": len(orphan_part_ids)}

    def _migrate_catalog_parts_in_tx(self, conn: sqlite3.Connection) -> Dict[str, int]:
        """Startup migration: re-classify laptops, purge leaked pre-builts, and backfill missing specs/scores."""
        from .benchmarks import estimate_part_scores
        from .spec_parser import (
            detect_brand,
            is_laptop_title,
            is_prebuilt_desktop,
            make_model_key,
            parse_laptop_specs,
        )

        # Preserve any part_ids referenced by user-saved builds
        referenced_part_ids: Set[str] = set()
        build_rows = conn.execute("SELECT parts_json FROM builds").fetchall()
        for brow in build_rows:
            try:
                parts_spec = json.loads(brow["parts_json"] or "{}")
            except Exception:
                continue
            if not isinstance(parts_spec, dict):
                continue
            for slot, val in parts_spec.items():
                if slot == "extra_storage" and isinstance(val, list):
                    for entry in val:
                        if isinstance(entry, dict) and entry.get("part_id"):
                            referenced_part_ids.add(str(entry["part_id"]))
                        elif isinstance(entry, str) and entry.strip():
                            referenced_part_ids.add(entry.strip())
                elif isinstance(val, dict) and val.get("part_id"):
                    referenced_part_ids.add(str(val["part_id"]))
                elif isinstance(val, str) and val.strip():
                    referenced_part_ids.add(val.strip())

        rows = conn.execute(
            "SELECT id, category, name, brand, model_key, specs_json, perf_score, work_score, tdp_watts, color, source FROM parts"
        ).fetchall()

        reclassified_laptops = 0
        removed_prebuilts = 0
        enriched_parts = 0
        prebuilt_delete_ids: List[str] = []
        now = utc_now_iso()

        for r in rows:
            pid = str(r["id"])
            cat = str(r["category"] or "").lower()
            name = str(r["name"] or "")
            brand = str(r["brand"] or "Generic")
            try:
                specs = json.loads(r["specs_json"] or "{}")
                if not isinstance(specs, dict):
                    specs = {}
            except Exception:
                specs = {}
            perf = float(r["perf_score"] or 0.0)
            work = float(r["work_score"] or 0.0)
            tdp = int(r["tdp_watts"] or 0)

            # 1. Exclude pre-built desktops / mini PCs / All-in-One desktops from desktop component slots
            if cat != "laptop" and is_prebuilt_desktop(name):
                if pid not in referenced_part_ids:
                    prebuilt_delete_ids.append(pid)
                continue

            # 2. Re-classify already-synced laptops & parse laptop specs + scores
            if cat == "laptop" or is_laptop_title(name):
                l_specs, l_perf, l_work, l_tdp = parse_laptop_specs(name)
                merged_specs = dict(specs)
                # Strip stale desktop component keys if re-classified from gpu/monitor/cpu/ram
                if cat != "laptop":
                    for stale_k in ("chipset", "length_mm", "slots", "power_connector", "pcie_lanes", "size_inches", "resolution", "refresh_hz", "adaptive_sync"):
                        merged_specs.pop(stale_k, None)
                for k, v in l_specs.items():
                    if v not in (None, "", 0, []):
                        merged_specs[k] = v
                scored = estimate_part_scores(
                    {
                        "id": pid,
                        "category": "laptop",
                        "name": name,
                        "brand": brand,
                        "specs": merged_specs,
                        "perf_score": l_perf if cat != "laptop" else perf,
                        "work_score": l_work if cat != "laptop" else work,
                        "tdp_watts": l_tdp if cat != "laptop" else tdp,
                        "source": r["source"] or "live_sync",
                    }
                )
                new_brand = detect_brand(name, brand) if brand in ("", "Generic") else brand
                new_model_key = make_model_key("laptop", name, new_brand) if cat != "laptop" else str(r["model_key"])
                needs_update = (
                    cat != "laptop"
                    or merged_specs != specs
                    or abs(float(scored["perf_score"]) - perf) > 0.1
                    or abs(float(scored["work_score"]) - work) > 0.1
                    or int(scored["tdp_watts"]) != tdp
                    or new_brand != brand
                )
                if needs_update:
                    conn.execute(
                        """
                        UPDATE parts
                        SET category = 'laptop', brand = ?, model_key = ?, specs_json = ?,
                            perf_score = ?, work_score = ?, tdp_watts = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            new_brand,
                            new_model_key,
                            json.dumps(scored["specs"]),
                            float(scored["perf_score"]),
                            float(scored["work_score"]),
                            int(scored["tdp_watts"]),
                            now,
                            pid,
                        ),
                    )
                    if cat != "laptop":
                        reclassified_laptops += 1
                    else:
                        enriched_parts += 1
                continue

            # 3. Backfill missing specs & rule-based benchmark scores on live-scraped desktop parts
            needs_backfill = perf <= 0 or work <= 0 or (cat in ("cpu", "gpu") and tdp <= 0)
            if not needs_backfill:
                if cat == "cpu" and not specs.get("socket"):
                    needs_backfill = True
                elif cat == "motherboard" and (not specs.get("socket") or not specs.get("ddr_type") or not specs.get("form_factor")):
                    needs_backfill = True
                elif cat == "ram" and not specs.get("ddr_type"):
                    needs_backfill = True
                elif cat == "psu" and not specs.get("wattage"):
                    needs_backfill = True
                elif cat == "gpu" and (not specs.get("vram_gb") or not specs.get("chipset")):
                    needs_backfill = True
            if needs_backfill:
                scored = estimate_part_scores(
                    {
                        "id": pid,
                        "category": cat,
                        "name": name,
                        "brand": brand,
                        "specs": specs,
                        "perf_score": perf,
                        "work_score": work,
                        "tdp_watts": tdp,
                        "color": r["color"] or "black",
                        "source": r["source"] or "live_sync",
                    }
                )
                conn.execute(
                    """
                    UPDATE parts
                    SET specs_json = ?, perf_score = ?, work_score = ?, tdp_watts = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(scored["specs"]),
                        float(scored["perf_score"]),
                        float(scored["work_score"]),
                        int(scored["tdp_watts"]),
                        now,
                        pid,
                    ),
                )
                enriched_parts += 1

        for i in range(0, len(prebuilt_delete_ids), 500):
            chunk = prebuilt_delete_ids[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM parts WHERE id IN ({placeholders})", chunk)
            removed_prebuilts += len(chunk)

        return {
            "reclassified_laptops": reclassified_laptops,
            "removed_prebuilts": removed_prebuilts,
            "enriched_parts": enriched_parts,
        }

    def count_parts(self) -> int:
        row = self.connect().execute("SELECT COUNT(*) AS c FROM parts").fetchone()
        return int(row["c"]) if row else 0

    def get_category_counts(self) -> Dict[str, int]:
        rows = self.connect().execute(
            "SELECT category, COUNT(*) AS c FROM parts GROUP BY category"
        ).fetchall()
        counts = {cat: 0 for cat in CATEGORIES}
        for r in rows:
            counts[r["category"]] = int(r["c"])
        return counts

    def get_fx_rates(self) -> Dict[str, float]:
        cached = self._fx_cache
        if cached is not None:
            return dict(cached)
        rows = self.connect().execute(
            "SELECT currency, rate_per_usd FROM fx_rates"
        ).fetchall()
        rates = dict(DEFAULT_FX_RATES)
        for r in rows:
            rates[r["currency"]] = float(r["rate_per_usd"])
        self._fx_cache = dict(rates)
        return rates

    def get_fx_rates_with_meta(self) -> List[Dict[str, Any]]:
        rows = self.connect().execute(
            "SELECT currency, rate_per_usd, updated_at FROM fx_rates ORDER BY currency"
        ).fetchall()
        return [dict(r) for r in rows]

    def update_fx_rates(self, new_rates: Dict[str, float]) -> None:
        now = utc_now_iso()

        def _op(conn: sqlite3.Connection) -> None:
            for cur, rate in new_rates.items():
                if cur in ("USD", "INR", "GBP", "EUR") and rate > 0:
                    conn.execute(
                        """
                        INSERT INTO fx_rates (currency, rate_per_usd, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(currency) DO UPDATE SET
                            rate_per_usd = excluded.rate_per_usd,
                            updated_at = excluded.updated_at
                        """,
                        (cur, float(rate), now),
                    )

        self._run_write(_op)
        self._fx_cache = None

    def convert_price(self, amount: float, from_curr: str, to_curr: str) -> float:
        if amount is None:
            return 0.0
        if from_curr == to_curr:
            return float(amount)
        rates = self.get_fx_rates()
        from_rate = rates.get(from_curr, 1.0) or 1.0
        to_rate = rates.get(to_curr, 1.0) or 1.0
        usd = float(amount) / from_rate
        return round(usd * to_rate, 2)

    def get_settings(self) -> Dict[str, Any]:
        rows = self.connect().execute("SELECT key, value FROM settings").fetchall()
        out: Dict[str, Any] = {
            "region": "IN",
            "currency": "INR",
            "theme": "dark",
            "used_mode": False,
        }
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value"])
            except Exception:
                out[r["key"]] = r["value"]
        return out

    def set_setting(self, key: str, value: Any) -> None:
        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, json.dumps(value)),
            )

        self._run_write(_op)

    def get_last_synced(self) -> Optional[str]:
        """Return the latest ISO-8601 UTC sync timestamp across stores/settings."""
        conn = self.connect()
        setting_ts: Optional[str] = None
        row = conn.execute("SELECT value FROM settings WHERE key = 'last_synced'").fetchone()
        if row and row["value"]:
            try:
                val = json.loads(row["value"])
                if isinstance(val, str) and val.strip():
                    setting_ts = val.strip()
            except Exception:
                val = str(row["value"]).strip()
                if val:
                    setting_ts = val
        store_row = conn.execute(
            "SELECT MAX(last_sync_at) AS ts FROM stores WHERE last_sync_at IS NOT NULL AND last_sync_at != ''"
        ).fetchone()
        store_ts = str(store_row["ts"]).strip() if store_row and store_row["ts"] else None
        candidates = [ts for ts in (setting_ts, store_ts) if ts]
        return max(candidates) if candidates else None

    def set_last_synced(self, timestamp: Optional[str] = None) -> str:
        ts = timestamp or utc_now_iso()
        self.set_setting("last_synced", ts)
        return ts

    def list_parts_for_matching(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fetch lightweight catalog parts and their known non-empty offer SKUs for matcher indexing."""
        conn = self.connect()
        if category:
            rows = conn.execute(
                "SELECT id, category, name, brand, model_key, specs_json, color, has_rgb, source FROM parts WHERE category = ?",
                (category,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, category, name, brand, model_key, specs_json, color, has_rgb, source FROM parts"
            ).fetchall()

        part_ids = [r["id"] for r in rows]
        skus_by_part: Dict[str, List[Tuple[str, str]]] = {}
        if part_ids:
            offer_rows = conn.execute(
                "SELECT part_id, store_id, sku FROM offers WHERE sku IS NOT NULL AND sku != ''"
            ).fetchall()
            for o in offer_rows:
                skus_by_part.setdefault(o["part_id"], []).append((o["store_id"], o["sku"]))

        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                specs = json.loads(r["specs_json"] or "{}")
            except Exception:
                specs = {}
            out.append(
                {
                    "id": r["id"],
                    "category": r["category"],
                    "name": r["name"],
                    "brand": r["brand"],
                    "model_key": r["model_key"],
                    "specs": specs,
                    "color": r["color"] or "black",
                    "has_rgb": bool(r["has_rgb"]),
                    "source": r["source"] or "curated",
                    "offer_skus": skus_by_part.get(r["id"], []),
                }
            )
        return out

    def _row_to_part(self, row: sqlite3.Row) -> Dict[str, Any]:
        specs = {}
        try:
            specs = json.loads(row["specs_json"] or "{}")
        except Exception:
            specs = {}
        return {
            "id": row["id"],
            "category": row["category"],
            "name": row["name"],
            "brand": row["brand"],
            "model_key": row["model_key"],
            "specs": specs,
            "perf_score": float(row["perf_score"] or 0),
            "work_score": float(row["work_score"] or 0),
            "tdp_watts": int(row["tdp_watts"] or 0),
            "color": row["color"] or "black",
            "has_rgb": bool(row["has_rgb"]),
            "sff_friendly": bool(row["sff_friendly"]),
            "image_url": row["image_url"] or "",
            "release_year": int(row["release_year"] or 2025),
            "used_multiplier": float(row["used_multiplier"] or 0.72),
            "source": row["source"] or "curated",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_part(self, part_id: str) -> Optional[Dict[str, Any]]:
        row = self.connect().execute("SELECT * FROM parts WHERE id = ?", (part_id,)).fetchone()
        if not row:
            return None
        return self._row_to_part(row)

    def get_parts_map(self, part_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        ids = [pid for pid in set(part_ids) if pid]
        if not ids:
            return {}
        conn = self.connect()
        out: Dict[str, Dict[str, Any]] = {}
        chunk_size = 500
        for i in range(0, len(ids), chunk_size):
            chunk = ids[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT * FROM parts WHERE id IN ({placeholders})", chunk
            ).fetchall()
            for r in rows:
                out[r["id"]] = self._row_to_part(r)
        return out

    def get_offers_for_part(
        self, part_id: str, region: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        conn = self.connect()
        if region:
            rows = conn.execute(
                """
                SELECT * FROM offers
                WHERE part_id = ? AND region = ?
                ORDER BY in_stock DESC, price_native ASC
                """,
                (part_id, region),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM offers
                WHERE part_id = ?
                ORDER BY region ASC, in_stock DESC, price_native ASC
                """,
                (part_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_offers_map(
        self, part_ids: Iterable[str], region: Optional[str] = None
    ) -> Dict[str, List[Dict[str, Any]]]:
        ids = [pid for pid in set(part_ids) if pid]
        if not ids:
            return {}
        conn = self.connect()
        out: Dict[str, List[Dict[str, Any]]] = {pid: [] for pid in ids}
        chunk_size = 500
        for i in range(0, len(ids), chunk_size):
            chunk = ids[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            params: List[Any] = list(chunk)
            sql = f"SELECT * FROM offers WHERE part_id IN ({placeholders})"
            if region:
                sql += " AND region = ?"
                params.append(region)
            sql += " ORDER BY in_stock DESC, price_native ASC"
            rows = conn.execute(sql, params).fetchall()
            for r in rows:
                out.setdefault(r["part_id"], []).append(dict(r))
        return out

    def get_best_offer(
        self,
        part_id: str,
        region: str,
        in_stock_only: bool = False,
        fallback_cross_region: bool = True,
    ) -> Optional[Dict[str, Any]]:
        conn = self.connect()
        if in_stock_only:
            row = conn.execute(
                """
                SELECT * FROM offers
                WHERE part_id = ? AND region = ? AND in_stock = 1
                ORDER BY price_native ASC LIMIT 1
                """,
                (part_id, region),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT * FROM offers
                WHERE part_id = ? AND region = ?
                ORDER BY in_stock DESC, price_native ASC LIMIT 1
                """,
                (part_id, region),
            ).fetchone()
        if row:
            return dict(row)
        if not fallback_cross_region:
            return None
        # Fallback to any region offer converted via FX
        row = conn.execute(
            """
            SELECT * FROM offers
            WHERE part_id = ?
            ORDER BY in_stock DESC, price_usd ASC LIMIT 1
            """,
            (part_id,),
        ).fetchone()
        if not row:
            return None
        offer = dict(row)
        target_curr = REGION_CURRENCY.get(region, "USD")
        offer["converted_from_currency"] = offer["currency"]
        offer["converted_from_region"] = offer["region"]
        offer["price_native"] = round(self.convert_price(offer["price_native"], offer["currency"], target_curr))
        if offer.get("mrp_native"):
            offer["mrp_native"] = round(self.convert_price(offer["mrp_native"], offer["currency"], target_curr))
        offer["shipping_native"] = round(self.convert_price(offer["shipping_native"], offer["currency"], target_curr))
        offer["currency"] = target_curr
        offer["is_converted"] = True
        return offer

    def get_price_history(
        self, part_id: str, region: str
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        rows = self.connect().execute(
            """
            SELECT store_id, region, price_native, currency, in_stock, recorded_at
            FROM price_history
            WHERE part_id = ? AND region = ?
            ORDER BY recorded_at ASC
            """,
            (part_id, region),
        ).fetchall()
        history = [dict(r) for r in rows]
        if not history:
            # Synthesize baseline snapshot(s) from current live offers so charts/stats work immediately after first sync
            live_offers = self.get_offers_for_part(part_id, region=region)
            history = [
                {
                    "store_id": o["store_id"],
                    "region": o["region"],
                    "price_native": float(o["price_native"]),
                    "currency": o["currency"],
                    "in_stock": int(bool(o.get("in_stock", True))),
                    "recorded_at": o.get("last_checked") or utc_now_iso(),
                }
                for o in live_offers
                if float(o.get("price_native") or 0) > 0
            ]
        if not history:
            return [], {"min": 0, "avg": 0, "max": 0, "latest": 0, "badge": ""}
        prices = [float(h["price_native"]) for h in history if float(h["price_native"] or 0) > 0]
        if not prices:
            return history, {"min": 0, "avg": 0, "max": 0, "latest": 0, "badge": ""}
        p_min = min(prices)
        p_max = max(prices)
        p_avg = round(sum(prices) / len(prices), 2)
        latest = prices[-1]
        badge = ""
        if latest <= p_min * 1.005 and p_max > p_min * 1.02:
            badge = "HISTORIC LOW"
        elif latest <= p_avg * 0.94:
            badge = "HOT DEAL"
        elif latest <= p_avg * 0.98:
            badge = "GOOD PRICE"
        elif latest >= p_max * 0.995 and p_max > p_min * 1.06:
            badge = "HIGH"
        return history, {
            "min": round(p_min, 2),
            "avg": round(p_avg, 2),
            "max": round(p_max, 2),
            "latest": round(latest, 2),
            "badge": badge,
        }

    def list_parts_with_offers(
        self,
        category: Optional[str] = None,
        q: str = "",
        region: str = "IN",
        currency: Optional[str] = None,
        in_stock: bool = False,
        deals_only: bool = False,
        color: Optional[str] = None,
        brand: Optional[str] = None,
        socket: Optional[str] = None,
        ddr_type: Optional[str] = None,
        form_factor: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        used_mode: bool = False,
        sort: str = "value",
        page: int = 1,
        limit: int = 60,
        all_items: bool = False,
        include_laptops: bool = False,
    ) -> Dict[str, Any]:
        from .benchmarks import estimate_part_scores

        target_curr = currency or REGION_CURRENCY.get(region, "USD")
        sql = "SELECT * FROM parts WHERE 1=1"
        params: List[Any] = []
        if category and category != "all":
            sql += " AND category = ?"
            params.append(category)
        elif not include_laptops:
            sql += " AND category != 'laptop'"
        if q:
            sql += " AND (LOWER(name) LIKE ? OR LOWER(brand) LIKE ? OR LOWER(specs_json) LIKE ?)"
            like = f"%{q.lower().strip()}%"
            params.extend([like, like, like])
        if color and color != "any":
            if color == "rgb":
                sql += " AND has_rgb = 1"
            elif color == "sff":
                sql += " AND sff_friendly = 1"
            else:
                sql += " AND LOWER(color) = ?"
                params.append(color.lower())
        if brand and brand != "any":
            sql += " AND LOWER(brand) = ?"
            params.append(brand.lower())

        rows = self.connect().execute(sql, params).fetchall()
        part_ids = [r["id"] for r in rows]
        offers_map = self.get_offers_map(part_ids, region=region)

        # Fetch price history stats for the region in chunked queries (avoids SQLite 999-var limit)
        hist_stats: Dict[str, Tuple[float, float, float]] = {}
        if part_ids:
            conn = self.connect()
            chunk_size = 500
            for i in range(0, len(part_ids), chunk_size):
                chunk = part_ids[i : i + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                hrows = conn.execute(
                    f"""
                    SELECT part_id, MIN(price_native) AS pmin, AVG(price_native) AS pavg, MAX(price_native) AS pmax
                    FROM price_history
                    WHERE region = ? AND part_id IN ({placeholders})
                    GROUP BY part_id
                    """,
                    [region] + chunk,
                ).fetchall()
                for hr in hrows:
                    hist_stats[hr["part_id"]] = (
                        float(hr["pmin"] or 0),
                        float(hr["pavg"] or 0),
                        float(hr["pmax"] or 0),
                    )

        # Collect available facet values before strict spec filtering
        facets: Dict[str, set] = {
            "brands": set(),
            "sockets": set(),
            "ddr_types": set(),
            "form_factors": set(),
            "colors": set(),
        }

        items: List[Dict[str, Any]] = []
        for r in rows:
            part = self._row_to_part(r)
            if part["perf_score"] <= 0 or part["work_score"] <= 0 or (part["category"] in ("cpu", "gpu") and part["tdp_watts"] <= 0):
                part = estimate_part_scores(part)
            else:
                part["gaming_score"] = part["perf_score"]
                part["productivity_score"] = part["work_score"]
                part["tdp_w"] = part["tdp_watts"]
            specs = part["specs"]
            facets["brands"].add(part["brand"])
            facets["colors"].add(part["color"])
            if specs.get("socket"):
                facets["sockets"].add(str(specs["socket"]))
            if specs.get("ddr_type"):
                facets["ddr_types"].add(str(specs["ddr_type"]))
            if specs.get("form_factor"):
                facets["form_factors"].add(str(specs["form_factor"]))
            if isinstance(specs.get("form_factors"), list):
                for ff in specs["form_factors"]:
                    facets["form_factors"].add(str(ff))

            # Spec filters
            if socket and socket != "any":
                if str(specs.get("socket", "")).upper() != socket.upper():
                    sockets_list = [str(s).upper() for s in specs.get("sockets", [])]
                    if socket.upper() not in sockets_list:
                        continue
            if ddr_type and ddr_type != "any":
                p_ddr = str(specs.get("ddr_type", "")).upper()
                p_ddr_sup = [str(d).upper() for d in specs.get("ddr_support", [])]
                if p_ddr != ddr_type.upper() and ddr_type.upper() not in p_ddr_sup:
                    continue
            if form_factor and form_factor != "any":
                ff_u = form_factor.upper()
                p_ff = str(specs.get("form_factor", "")).upper()
                p_ffs = [str(x).upper() for x in specs.get("form_factors", [])]
                if p_ff != ff_u and ff_u not in p_ffs:
                    continue

            region_offers = offers_map.get(part["id"], [])
            if region_offers:
                best = next((o for o in region_offers if o["in_stock"]), region_offers[0])
                any_in_stock = any(o["in_stock"] for o in region_offers)
                store_count = len(region_offers)
                best_price_native = float(best["price_native"])
                best_curr = best["currency"]
                mrp_native = float(best.get("mrp_native") or 0)
                best_price_display = self.convert_price(best_price_native, best_curr, target_curr)
                best_store_name = best["store_name"]
                best_store_id = best["store_id"]
                best_url = best.get("url", "")
                is_converted = False
            else:
                fallback = self.get_best_offer(part["id"], region, in_stock_only=False, fallback_cross_region=True)
                if not fallback:
                    continue
                any_in_stock = bool(fallback.get("in_stock"))
                store_count = 0
                best_price_native = float(fallback["price_native"])
                best_curr = fallback["currency"]
                mrp_native = float(fallback.get("mrp_native") or 0)
                best_price_display = self.convert_price(best_price_native, best_curr, target_curr)
                best_store_name = f"{fallback['store_name']} (FX est.)"
                best_store_id = fallback["store_id"]
                best_url = fallback.get("url", "")
                is_converted = True

            if used_mode:
                mult = float(part.get("used_multiplier") or 0.72)
                display_price = round(best_price_display * mult, 2)
                if target_curr == "INR":
                    display_price = round(display_price)
            else:
                display_price = best_price_display

            if in_stock and not any_in_stock:
                continue
            if min_price is not None and display_price < min_price:
                continue
            if max_price is not None and display_price > max_price:
                continue

            discount_pct = 0.0
            mrp_display = self.convert_price(mrp_native, best_curr, target_curr) if mrp_native else 0.0
            mrp_estimated = False
            if mrp_native > best_price_native and best_price_native > 0:
                discount_pct = round(((mrp_native - best_price_native) / mrp_native) * 100, 1)
            elif best_price_display > 0:
                # Rule-based MSRP fallback from parsed CPU/GPU/Laptop tier when store omits compare_at_price
                msrp_usd = float(specs.get("msrp_usd") or part.get("msrp_usd") or 0.0)
                if msrp_usd <= 0 and part["category"] in ("cpu", "gpu", "laptop"):
                    scored_ref = estimate_part_scores(part)
                    msrp_usd = float(scored_ref.get("msrp_usd") or 0.0)
                if msrp_usd > 0:
                    regional_mult = 1.15 if region == "IN" else (1.12 if region in ("UK", "EU") else 1.0)
                    est_mrp_disp = self.convert_price(msrp_usd * regional_mult, "USD", target_curr)
                    if target_curr == "INR":
                        est_mrp_disp = float(round(est_mrp_disp))
                    if est_mrp_disp > best_price_display * 1.08:
                        discount_pct = min(45.0, round(((est_mrp_disp - best_price_display) / est_mrp_disp) * 100, 1))
                        mrp_display = est_mrp_disp
                        mrp_estimated = True

            deal_badge = ""
            if part["id"] in hist_stats and not is_converted:
                pmin, pavg, pmax = hist_stats[part["id"]]
                if pmin > 0 and best_price_native <= pmin * 1.005 and pmax > pmin * 1.02:
                    deal_badge = "HISTORIC LOW"
                elif pavg > 0 and best_price_native <= pavg * 0.94:
                    deal_badge = "HOT DEAL"
                elif discount_pct >= 12:
                    deal_badge = f"{int(round(discount_pct))}% OFF"
            elif discount_pct >= 12:
                deal_badge = f"{int(round(discount_pct))}% OFF"

            if deals_only and not deal_badge:
                continue

            price_usd = self.convert_price(best_price_display, target_curr, "USD")
            if used_mode:
                price_usd = price_usd * float(part.get("used_multiplier") or 0.72)
            value_score = round((part["perf_score"] / max(price_usd, 15.0)) * 10, 2) if part["perf_score"] > 0 else 0.0
            est_fps_1440p = round(max(12.0, part["perf_score"] * 0.21), 1) if part["category"] == "gpu" else 0.0
            cost_per_fps = round(display_price / max(est_fps_1440p, 1.0), 1) if est_fps_1440p > 0 else 0.0

            part_last_synced = max(
                (str(o.get("last_checked") or "") for o in region_offers if o.get("last_checked")),
                default=(str(best.get("last_checked") or "") if region_offers else str(fallback.get("last_checked") or "")),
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
                for o in region_offers
                if o.get("url")
            ]

            part.update(
                {
                    "best_price": display_price,
                    "new_price": best_price_display,
                    "currency": target_curr,
                    "mrp_price": mrp_display,
                    "mrp_estimated": mrp_estimated,
                    "discount_pct": discount_pct,
                    "deal_badge": deal_badge,
                    "in_stock": any_in_stock,
                    "store_count": store_count,
                    "best_store_id": best_store_id,
                    "best_store_name": best_store_name,
                    "best_url": best_url,
                    "last_synced": part_last_synced,
                    "store_urls": store_urls,
                    "is_converted": is_converted,
                    "value_score": value_score,
                    "cost_per_fps": cost_per_fps,
                    "offers": region_offers,
                }
            )
            items.append(part)

        # Sorting
        if sort == "price_asc":
            items.sort(key=lambda x: (not x["in_stock"], x["best_price"]))
        elif sort == "price_desc":
            items.sort(key=lambda x: -x["best_price"])
        elif sort == "perf":
            items.sort(key=lambda x: (-x["perf_score"], x["best_price"]))
        elif sort == "discount":
            items.sort(key=lambda x: (-x["discount_pct"], not bool(x["deal_badge"]), x["best_price"]))
        elif sort == "cost_per_fps":
            items.sort(key=lambda x: (x["cost_per_fps"] <= 0, x["cost_per_fps"] if x["cost_per_fps"] > 0 else 1e9))
        else:  # value
            items.sort(key=lambda x: (-x["value_score"], not x["in_stock"], x["best_price"]))

        total = len(items)
        if not all_items:
            start = max(0, (page - 1) * limit)
            items = items[start : start + limit]

        return {
            "items": items,
            "total": total,
            "page": page,
            "limit": limit,
            "facets": {k: sorted(list(v)) for k, v in facets.items()},
        }

    def _upsert_offer_in_tx(
        self,
        conn: sqlite3.Connection,
        part_id: str,
        offer_data: Dict[str, Any],
        now: str,
        record_history: bool = True,
        force_history_at: Optional[str] = None,
    ) -> None:
        hist_time = force_history_at or now
        currency = offer_data["currency"]
        price_native = float(offer_data["price_native"])
        price_usd = offer_data.get("price_usd")
        if price_usd is None:
            price_usd = self.convert_price(price_native, currency, "USD")

        conn.execute(
            """
            INSERT INTO offers (
                part_id, store_id, store_name, region, price_native, currency,
                mrp_native, price_usd, in_stock, stock_text, shipping_native,
                url, sku, last_checked
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(part_id, store_id, region) DO UPDATE SET
                store_name = excluded.store_name,
                price_native = excluded.price_native,
                currency = excluded.currency,
                mrp_native = excluded.mrp_native,
                price_usd = excluded.price_usd,
                in_stock = excluded.in_stock,
                stock_text = excluded.stock_text,
                shipping_native = excluded.shipping_native,
                url = excluded.url,
                sku = excluded.sku,
                last_checked = excluded.last_checked
            """,
            (
                part_id,
                offer_data["store_id"],
                offer_data["store_name"],
                offer_data["region"],
                price_native,
                currency,
                float(offer_data.get("mrp_native") or 0),
                float(price_usd),
                1 if offer_data.get("in_stock", True) else 0,
                offer_data.get("stock_text", "In Stock" if offer_data.get("in_stock", True) else "Out of Stock"),
                float(offer_data.get("shipping_native") or 0),
                offer_data.get("url", ""),
                offer_data.get("sku", ""),
                now,
            ),
        )

        if record_history:
            should_log = force_history_at is not None
            if not should_log:
                last_h = conn.execute(
                    """
                    SELECT price_native, recorded_at FROM price_history
                    WHERE part_id = ? AND store_id = ? AND region = ?
                    ORDER BY recorded_at DESC LIMIT 1
                    """,
                    (part_id, offer_data["store_id"], offer_data["region"]),
                ).fetchone()
                if not last_h:
                    should_log = True
                elif abs(float(last_h["price_native"]) - price_native) >= 1.0:
                    should_log = True
                else:
                    try:
                        last_dt = datetime.fromisoformat(last_h["recorded_at"])
                        if (datetime.now(timezone.utc) - last_dt).total_seconds() > 43200:
                            should_log = True
                    except Exception:
                        should_log = True
            if should_log:
                conn.execute(
                    """
                    INSERT INTO price_history (part_id, store_id, region, price_native, currency, in_stock, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        part_id,
                        offer_data["store_id"],
                        offer_data["region"],
                        price_native,
                        currency,
                        1 if offer_data.get("in_stock", True) else 0,
                        hist_time,
                    ),
                )

        if offer_data.get("in_stock", True):
            conn.execute(
                """
                UPDATE price_alerts
                SET triggered = 1
                WHERE part_id = ? AND region = ? AND active = 1 AND target_price_native >= ?
                """,
                (part_id, offer_data["region"], price_native),
            )

    def upsert_matched_offer(
        self,
        part_id: str,
        offer_data: Dict[str, Any],
        *,
        extra_specs: Optional[Dict[str, Any]] = None,
        mpns: Optional[Iterable[str]] = None,
        image_url: str = "",
        record_history: bool = True,
        force_history_at: Optional[str] = None,
    ) -> Optional[str]:
        """Safely upsert an offer onto an existing matched catalog part without creating duplicates.

        Strictly skips any listing that lacks a valid canonical product URL or positive price.
        """
        if not is_valid_offer(offer_data):
            return None
        now = utc_now_iso()

        def _op(conn: sqlite3.Connection) -> str:
            existing = conn.execute(
                "SELECT id, specs_json, image_url, source FROM parts WHERE id = ? LIMIT 1",
                (part_id,),
            ).fetchone()
            if not existing:
                raise KeyError(f"Matched part_id not found: {part_id}")

            old_specs = json.loads(existing["specs_json"] or "{}")
            merged_specs = dict(old_specs)
            changed = False

            if extra_specs:
                for k, v in extra_specs.items():
                    if k not in merged_specs or merged_specs[k] in (None, "", 0, []):
                        if v not in (None, "", 0, []):
                            merged_specs[k] = v
                            changed = True

            if mpns:
                existing_mpns = list(merged_specs.get("mpns") or [])
                if merged_specs.get("mpn") and merged_specs["mpn"] not in existing_mpns:
                    existing_mpns.append(str(merged_specs["mpn"]))
                for code in mpns:
                    c = str(code or "").strip().upper()
                    if c and c not in existing_mpns:
                        existing_mpns.append(c)
                        changed = True
                if existing_mpns:
                    merged_specs["mpns"] = existing_mpns
                    if not merged_specs.get("mpn"):
                        merged_specs["mpn"] = existing_mpns[0]
                        changed = True

            new_image_url = existing["image_url"] or image_url or ""
            if new_image_url != (existing["image_url"] or ""):
                changed = True

            if changed:
                conn.execute(
                    "UPDATE parts SET specs_json = ?, image_url = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(merged_specs), new_image_url, now, part_id),
                )

            self._upsert_offer_in_tx(
                conn,
                part_id,
                offer_data,
                now=now,
                record_history=record_history,
                force_history_at=force_history_at,
            )
            return part_id

        return self._run_write(_op)

    def upsert_part_and_offer(
        self,
        part_data: Dict[str, Any],
        offer_data: Dict[str, Any],
        record_history: bool = True,
        force_history_at: Optional[str] = None,
    ) -> Tuple[str, bool]:
        """Upsert a part (deduplicating by id/model_key) and its store offer.

        Returns (part_id, is_new_part). Rejects offers without a valid canonical product URL or positive price.
        """
        if not is_valid_offer(offer_data):
            raise ValueError("Offer must include a valid canonical http(s) product URL and positive price")
        now = utc_now_iso()
        model_key = part_data["model_key"]
        category = part_data["category"]

        def _op(conn: sqlite3.Connection) -> Tuple[str, bool]:
            existing = None
            if part_data.get("id"):
                existing = conn.execute(
                    "SELECT id, specs_json, perf_score, work_score, image_url, source FROM parts WHERE id = ? LIMIT 1",
                    (part_data["id"],),
                ).fetchone()
            if not existing:
                existing = conn.execute(
                    "SELECT id, specs_json, perf_score, work_score, image_url, source FROM parts WHERE model_key = ? LIMIT 1",
                    (model_key,),
                ).fetchone()
            is_new = False
            if existing:
                part_id = existing["id"]
                old_specs = json.loads(existing["specs_json"] or "{}")
                merged_specs = dict(old_specs)
                # Prefer richer curated specs over sparse scraped fields
                for k, v in part_data.get("specs", {}).items():
                    if k not in merged_specs or merged_specs[k] in (None, "", 0, []):
                        merged_specs[k] = v
                    elif existing["source"] != "curated" and v not in (None, "", 0, []):
                        merged_specs[k] = v
                perf_score = max(float(existing["perf_score"] or 0), float(part_data.get("perf_score") or 0))
                work_score = max(float(existing["work_score"] or 0), float(part_data.get("work_score") or 0))
                image_url = existing["image_url"] or part_data.get("image_url", "")
                conn.execute(
                    """
                    UPDATE parts
                    SET specs_json = ?, perf_score = ?, work_score = ?,
                        image_url = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (json.dumps(merged_specs), perf_score, work_score, image_url, now, part_id),
                )
            else:
                is_new = True
                part_id = part_data.get("id") or slugify_id(category, model_key.split(":", 1)[-1])
                # Ensure unique id
                clash = conn.execute("SELECT id FROM parts WHERE id = ?", (part_id,)).fetchone()
                if clash:
                    digest = hashlib.sha1(model_key.encode("utf-8")).hexdigest()[:6]
                    part_id = f"{part_id}-{digest}"
                conn.execute(
                    """
                    INSERT INTO parts (
                        id, category, name, brand, model_key, specs_json,
                        perf_score, work_score, tdp_watts, color, has_rgb,
                        sff_friendly, image_url, release_year, used_multiplier,
                        source, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        part_id,
                        category,
                        part_data["name"],
                        part_data.get("brand", "Generic"),
                        model_key,
                        json.dumps(part_data.get("specs", {})),
                        float(part_data.get("perf_score") or 0),
                        float(part_data.get("work_score") or 0),
                        int(part_data.get("tdp_watts") or 0),
                        part_data.get("color", "black"),
                        1 if part_data.get("has_rgb") else 0,
                        1 if part_data.get("sff_friendly") else 0,
                        part_data.get("image_url", ""),
                        int(part_data.get("release_year") or 2025),
                        float(part_data.get("used_multiplier") or 0.72),
                        part_data.get("source", "curated"),
                        now,
                        now,
                    ),
                )

            self._upsert_offer_in_tx(
                conn,
                part_id,
                offer_data,
                now=now,
                record_history=record_history,
                force_history_at=force_history_at,
            )
            return part_id, is_new

        return self._run_write(_op)

    def insert_price_history_bulk(self, rows: List[Tuple[str, str, str, float, str, int, str]]) -> None:
        def _op(conn: sqlite3.Connection) -> None:
            conn.executemany(
                """
                INSERT INTO price_history (part_id, store_id, region, price_native, currency, in_stock, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

        self._run_write(_op)

    # --- Stores ---
    def list_stores(self, region: Optional[str] = None) -> List[Dict[str, Any]]:
        conn = self.connect()
        if region:
            rows = conn.execute(
                "SELECT * FROM stores WHERE region = ? ORDER BY name ASC", (region,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM stores ORDER BY region ASC, name ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["config"] = json.loads(d.get("config_json") or "{}")
            except Exception:
                d["config"] = {}
            d["enabled"] = bool(d.get("enabled", 1))
            d["last_synced"] = d.get("last_sync_at")
            out.append(d)
        return out

    def get_store(self, store_id: str) -> Optional[Dict[str, Any]]:
        row = self.connect().execute("SELECT * FROM stores WHERE id = ?", (store_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["config"] = json.loads(d.get("config_json") or "{}")
        except Exception:
            d["config"] = {}
        d["enabled"] = bool(d.get("enabled", 1))
        d["last_synced"] = d.get("last_sync_at")
        return d

    def upsert_store(self, store: Dict[str, Any]) -> None:
        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO stores (id, name, region, currency, platform, base_url, config_json, enabled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    region = excluded.region,
                    currency = excluded.currency,
                    platform = excluded.platform,
                    base_url = excluded.base_url,
                    config_json = excluded.config_json,
                    enabled = excluded.enabled
                """,
                (
                    store["id"],
                    store["name"],
                    store["region"],
                    store["currency"],
                    store["platform"],
                    store["base_url"],
                    json.dumps(store.get("config", {})),
                    1 if store.get("enabled", True) else 0,
                ),
            )

        self._run_write(_op)

    def update_store_sync_status(
        self, store_id: str, status: str, count: int = 0, error: str = ""
    ) -> str:
        now = utc_now_iso()

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                UPDATE stores
                SET last_sync_at = ?, last_status = ?, last_count = ?, last_error = ?
                WHERE id = ?
                """,
                (now, status, int(count), str(error)[:400], store_id),
            )

        self._run_write(_op)
        return now

    def delete_store(self, store_id: str) -> bool:
        def _op(conn: sqlite3.Connection) -> bool:
            cur = conn.execute("DELETE FROM stores WHERE id = ?", (store_id,))
            return cur.rowcount > 0

        return self._run_write(_op)

    # --- Builds ---
    def _row_to_build(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"] or "",
            "region": row["region"] or "IN",
            "budget_native": float(row["budget_native"] or 120000),
            "use_case": row["use_case"] or "1440p_gaming",
            "used_mode": bool(row["used_mode"]),
            "parts": json.loads(row["parts_json"] or "{}"),
            "checklist": json.loads(row["checklist_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_builds(self) -> List[Dict[str, Any]]:
        rows = self.connect().execute(
            "SELECT * FROM builds ORDER BY updated_at DESC"
        ).fetchall()
        return [self._row_to_build(r) for r in rows]

    def get_build(self, build_id: str) -> Optional[Dict[str, Any]]:
        row = self.connect().execute("SELECT * FROM builds WHERE id = ?", (build_id,)).fetchone()
        return self._row_to_build(row) if row else None

    def save_build(self, build: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        build_id = build.get("id") or slugify_id("build", f"{build.get('name', 'custom')}-{now[-8:]}")

        def _op(conn: sqlite3.Connection) -> None:
            existing = conn.execute("SELECT created_at FROM builds WHERE id = ?", (build_id,)).fetchone()
            created_at = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO builds (
                    id, name, description, region, budget_native, use_case,
                    used_mode, parts_json, checklist_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    region = excluded.region,
                    budget_native = excluded.budget_native,
                    use_case = excluded.use_case,
                    used_mode = excluded.used_mode,
                    parts_json = excluded.parts_json,
                    checklist_json = excluded.checklist_json,
                    updated_at = excluded.updated_at
                """,
                (
                    build_id,
                    build.get("name", "Untitled Build"),
                    build.get("description", ""),
                    build.get("region", "IN"),
                    float(build.get("budget_native") or 120000),
                    build.get("use_case", "1440p_gaming"),
                    1 if build.get("used_mode") else 0,
                    json.dumps(build.get("parts", {})),
                    json.dumps(build.get("checklist", {})),
                    created_at,
                    now,
                ),
            )

        self._run_write(_op)
        return self.get_build(build_id)  # type: ignore

    def delete_build(self, build_id: str) -> bool:
        def _op(conn: sqlite3.Connection) -> bool:
            cur = conn.execute("DELETE FROM builds WHERE id = ?", (build_id,))
            return cur.rowcount > 0

        return self._run_write(_op)

    # --- Alerts ---
    def list_alerts(self) -> List[Dict[str, Any]]:
        rows = self.connect().execute(
            """
            SELECT a.*, p.name AS part_name, p.category AS part_category, p.brand AS part_brand
            FROM price_alerts a
            JOIN parts p ON p.id = a.part_id
            ORDER BY a.triggered DESC, a.created_at DESC
            """
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            best = self.get_best_offer(d["part_id"], d["region"], in_stock_only=False)
            d["current_price"] = best["price_native"] if best else 0
            d["current_store"] = best["store_name"] if best else ""
            d["triggered"] = bool(d["triggered"]) or (
                d["current_price"] > 0 and d["current_price"] <= d["target_price_native"]
            )
            d["active"] = bool(d["active"])
            out.append(d)
        return out

    def create_alert(
        self, part_id: str, region: str, target_price_native: float, currency: str
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        best = self.get_best_offer(part_id, region, in_stock_only=False)
        triggered = 1 if (best and best["price_native"] <= target_price_native) else 0

        def _op(conn: sqlite3.Connection) -> int:
            cur = conn.execute(
                """
                INSERT INTO price_alerts (part_id, region, target_price_native, currency, active, triggered, created_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (part_id, region, float(target_price_native), currency, triggered, now),
            )
            return int(cur.lastrowid or 0)

        alert_id = self._run_write(_op)
        row = self.connect().execute(
            """
            SELECT a.*, p.name AS part_name, p.category AS part_category, p.brand AS part_brand
            FROM price_alerts a
            JOIN parts p ON p.id = a.part_id
            WHERE a.id = ?
            """,
            (alert_id,),
        ).fetchone()
        return dict(row) if row else {}

    def delete_alert(self, alert_id: int) -> bool:
        def _op(conn: sqlite3.Connection) -> bool:
            cur = conn.execute("DELETE FROM price_alerts WHERE id = ?", (alert_id,))
            return cur.rowcount > 0

        return self._run_write(_op)
