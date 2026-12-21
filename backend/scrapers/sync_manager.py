"""Thread-safe sync orchestrator for plugin scrapers and generic store connectors."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple, Type

from ..db import Database, is_valid_offer, is_valid_product_url, utc_now_iso
from .adapters import (
    sync_docyx_dataset,
    sync_html_jsonld_store,
    sync_shopify_store,
    sync_woocommerce_store,
)
from .base import BaseScraper, StoreListing
from .matcher import PartMatcher
from .registry import ScraperRegistry, get_registry


class SyncManager:
    """Thread-safe orchestrator that runs registered scrapers, matches listings, and upserts to SQLite (WAL)."""

    def __init__(
        self,
        db: Database,
        *,
        registry: Optional[ScraperRegistry] = None,
        matcher: Optional[PartMatcher] = None,
        max_workers: int = 4,
        create_missing_parts: bool = True,
    ) -> None:
        self.db = db
        self.registry = registry if registry is not None else get_registry(auto_discover=True)
        self.matcher = matcher if matcher is not None else PartMatcher(db)
        self.max_workers = max(1, int(max_workers))
        self.create_missing_parts = bool(create_missing_parts)

        self._lock = threading.RLock()
        self._matcher_lock = threading.Lock()
        self._bg_stop = threading.Event()
        self._bg_thread: Optional[threading.Thread] = None
        self._bg_config: Dict[str, Any] = {
            "enabled": False,
            "interval_seconds": 3600,
            "region": None,
            "plugins_only": False,
            "next_run_at": None,
        }
        self._status: Dict[str, Any] = {
            "running": False,
            "started_at": None,
            "finished_at": None,
            "last_synced": self.db.get_last_synced(),
            "total_stores": 0,
            "completed_stores": 0,
            "imported_offers": 0,
            "matched_existing": 0,
            "new_parts": 0,
            "skipped_listings": 0,
            "results": {},
        }

        self._register_plugin_stores_in_db()

    def _register_plugin_stores_in_db(self) -> None:
        """Ensure active non-template plugin scrapers have entries in the DB ``stores`` table."""
        for scraper_cls in self.registry.list_scrapers(include_disabled=False, include_templates=False):
            existing = self.db.get_store(scraper_cls.store_id)
            if existing:
                continue
            try:
                scraper = scraper_cls()
                self.db.upsert_store(scraper.store_record())
                scraper.close()
            except Exception:
                pass

    def get_last_synced(self) -> Optional[str]:
        with self._lock:
            status_ts = self._status.get("last_synced")
        db_ts = self.db.get_last_synced()
        candidates = [ts for ts in (status_ts, db_ts) if ts]
        return max(candidates) if candidates else None

    def list_registered_scrapers(
        self,
        *,
        include_disabled: bool = False,
        include_templates: bool = False,
        region: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return metadata for discovered scraper plugins enriched with DB ``last_synced`` info."""
        items = self.registry.list_metadata(
            include_disabled=include_disabled,
            include_templates=include_templates,
            region=region,
        )
        for item in items:
            store_row = self.db.get_store(item["store_id"])
            item["last_synced"] = store_row.get("last_sync_at") if store_row else None
            item["last_status"] = store_row.get("last_status", "ready") if store_row else "template"
            item["last_count"] = store_row.get("last_count", 0) if store_row else 0
            item["last_error"] = store_row.get("last_error", "") if store_row else ""
        return items

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            snap = dict(self._status)
            snap["results"] = dict(self._status.get("results") or {})
            snap["background_sync"] = dict(self._bg_config)
        snap["last_synced"] = self.get_last_synced()
        snap["registered_scrapers"] = self.list_registered_scrapers(include_disabled=False, include_templates=False)
        snap["discovery_errors"] = self.registry.discovery_errors
        return snap

    # ------------------------------------------------------------------
    # Target resolution & listing ingestion
    # ------------------------------------------------------------------

    def _resolve_targets(
        self,
        *,
        store_ids: Optional[Sequence[str]] = None,
        region: Optional[str] = None,
        include_dataset: bool = False,
        plugins_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """Build an ordered list of sync targets (plugin scrapers preferred over legacy adapters)."""
        all_stores = {s["id"]: s for s in self.db.list_stores()}
        targets: List[Dict[str, Any]] = []
        seen: set[str] = set()
        reg_upper = region.strip().upper() if region else None

        if store_ids:
            for raw_sid in store_ids:
                sid = str(raw_sid or "").strip()
                if not sid or sid in seen:
                    continue
                plugin_cls = self.registry.get(sid, include_templates=False)
                store_row = all_stores.get(sid)
                if plugin_cls is not None:
                    targets.append({"kind": "plugin", "id": sid, "scraper_cls": plugin_cls, "store": store_row})
                    seen.add(sid)
                elif store_row and store_row.get("platform") != "manual":
                    targets.append({"kind": "adapter", "id": sid, "store": store_row})
                    seen.add(sid)
            return targets

        # 1. Active discovered plugin scrapers
        for plugin_cls in self.registry.list_scrapers(
            include_disabled=False,
            include_templates=False,
            region=reg_upper,
        ):
            sid = plugin_cls.store_id
            if sid in seen:
                continue
            targets.append({"kind": "plugin", "id": sid, "scraper_cls": plugin_cls, "store": all_stores.get(sid)})
            seen.add(sid)

        if plugins_only:
            return targets

        # 2. Enabled generic DB store connectors not already handled by a plugin
        for sid, store in all_stores.items():
            if sid in seen:
                continue
            if not store.get("enabled"):
                continue
            if reg_upper and str(store.get("region", "")).upper() != reg_upper:
                continue
            if store.get("platform") in ("shopify", "woocommerce", "html_jsonld"):
                targets.append({"kind": "adapter", "id": sid, "store": store})
                seen.add(sid)

        if include_dataset and "docyx_us" in all_stores and "docyx_us" not in seen:
            targets.append({"kind": "adapter", "id": "docyx_us", "store": all_stores["docyx_us"]})

        return targets

    def ingest_listings(
        self,
        store_id: str,
        store_name: str,
        listings: Sequence[StoreListing],
        *,
        region: str = "IN",
        currency: str = "INR",
        default_shipping_fn: Optional[Any] = None,
        record_history: bool = True,
    ) -> Dict[str, Any]:
        """Normalize, deduplicate via ``PartMatcher``, and upsert ``StoreListing`` objects safely."""
        imported = 0
        matched_existing = 0
        new_parts = 0
        skipped = 0
        errors: List[str] = []

        for listing in listings:
            if (
                not isinstance(listing, StoreListing)
                or not listing.is_valid()
                or listing.price_inr <= 0
                or not is_valid_product_url(listing.url)
            ):
                skipped += 1
                continue

            item_curr = listing.currency or currency or "INR"
            item_region = listing.region or region or "IN"
            price_native = float(listing.price_inr)
            price_usd = self.db.convert_price(price_native, item_curr, "USD")

            with self._matcher_lock:
                match = self.matcher.match_listing(listing, price_usd=price_usd, source="live_sync")

            if match.method == "unparseable" or not match.normalized_part:
                skipped += 1
                continue

            shipping_native = float(listing.shipping_inr or 0.0)
            if shipping_native <= 0 and callable(default_shipping_fn):
                shipping_native = float(default_shipping_fn(price_native) or 0.0)

            offer_data = {
                "store_id": store_id,
                "store_name": store_name,
                "region": item_region,
                "price_native": price_native,
                "currency": item_curr,
                "mrp_native": float(listing.mrp_inr) if listing.mrp_inr > price_native else 0.0,
                "price_usd": round(price_usd, 2),
                "in_stock": bool(listing.in_stock),
                "stock_text": listing.stock_text or ("In Stock" if listing.in_stock else "Out of Stock"),
                "shipping_native": shipping_native,
                "url": listing.url,
                "sku": listing.sku or listing.mpn,
            }

            if not is_valid_offer(offer_data):
                skipped += 1
                continue

            try:
                if match.matched and match.part_id:
                    upserted_id = self.db.upsert_matched_offer(
                        match.part_id,
                        offer_data,
                        extra_specs=match.normalized_part.get("specs") or {},
                        mpns=match.extracted_mpns,
                        image_url=listing.image_url,
                        record_history=record_history,
                    )
                    if not upserted_id:
                        skipped += 1
                        continue
                    imported += 1
                    matched_existing += 1
                elif self.create_missing_parts:
                    if match.extracted_mpns:
                        match.normalized_part.setdefault("specs", {})
                        match.normalized_part["specs"].setdefault("mpn", match.extracted_mpns[0])
                        match.normalized_part["specs"]["mpns"] = match.extracted_mpns
                    part_id, is_new = self.db.upsert_part_and_offer(
                        match.normalized_part,
                        offer_data,
                        record_history=record_history,
                    )
                    if is_new:
                        indexed = dict(match.normalized_part)
                        indexed["id"] = part_id
                        with self._matcher_lock:
                            self.matcher.index_part(
                                indexed,
                                offer_skus=[(store_id, str(offer_data["sku"] or ""))],
                            )
                        new_parts += 1
                    else:
                        matched_existing += 1
                    imported += 1
                else:
                    skipped += 1
            except Exception as exc:
                errors.append(f"{listing.title[:60]}: {exc}")

        return {
            "status": "error" if (imported == 0 and errors) else "ok",
            "imported": imported,
            "matched_existing": matched_existing,
            "new_parts": new_parts,
            "skipped": skipped,
            "error": "; ".join(errors[:3]),
        }

    def sync_scraper(
        self,
        scraper: BaseScraper,
        *,
        categories: Optional[Sequence[str]] = None,
        record_history: bool = True,
    ) -> Dict[str, Any]:
        """Run a single ``BaseScraper`` instance synchronously and persist its results."""
        store_id = scraper.store_id or "custom_scraper"
        store_name = scraper.retailer_name or store_id

        # Ensure store row exists so status & last_sync_at persist cleanly
        if not self.db.get_store(store_id):
            self.db.upsert_store(scraper.store_record())

        try:
            with scraper:
                listings = scraper.scrape(categories=categories)
            res = self.ingest_listings(
                store_id=store_id,
                store_name=store_name,
                listings=listings,
                region=scraper.region,
                currency=scraper.currency,
                default_shipping_fn=scraper.shipping_for_price,
                record_history=record_history,
            )
            res["name"] = store_name
            res["mode"] = "plugin"
        except Exception as exc:
            res = {
                "name": store_name,
                "mode": "plugin",
                "status": "error",
                "imported": 0,
                "matched_existing": 0,
                "new_parts": 0,
                "skipped": 0,
                "error": str(exc)[:240],
            }

        synced_at = self.db.update_store_sync_status(
            store_id,
            res["status"],
            res.get("imported", 0),
            res.get("error", ""),
        )
        res["last_synced"] = synced_at
        if res["status"] == "ok":
            self.db.set_last_synced(synced_at)
            with self._lock:
                self._status["last_synced"] = synced_at
        return res

    # ------------------------------------------------------------------
    # Manual (sync) & Background (async thread) orchestration
    # ------------------------------------------------------------------

    def _begin_run(
        self,
        *,
        store_ids: Optional[Sequence[str]] = None,
        region: Optional[str] = None,
        include_dataset: bool = False,
        plugins_only: bool = False,
    ) -> Tuple[bool, List[Dict[str, Any]]]:
        with self._lock:
            if self._status["running"]:
                return False, []
            targets = self._resolve_targets(
                store_ids=store_ids,
                region=region,
                include_dataset=include_dataset,
                plugins_only=plugins_only,
            )
            self._status = {
                "running": True,
                "started_at": utc_now_iso(),
                "finished_at": None,
                "last_synced": self.get_last_synced(),
                "total_stores": len(targets),
                "completed_stores": 0,
                "imported_offers": 0,
                "matched_existing": 0,
                "new_parts": 0,
                "skipped_listings": 0,
                "results": {
                    t["id"]: {
                        "name": (
                            t["scraper_cls"].retailer_name
                            if t["kind"] == "plugin"
                            else t["store"]["name"]
                        ),
                        "mode": t["kind"],
                        "status": "queued",
                    }
                    for t in targets
                },
            }
            return True, targets

    def start_sync(
        self,
        store_ids: Optional[Sequence[str]] = None,
        region: Optional[str] = None,
        include_dataset: bool = False,
        categories: Optional[Sequence[str]] = None,
        plugins_only: bool = False,
    ) -> Dict[str, Any]:
        """Start a non-blocking background sync across target scrapers/stores."""
        started, targets = self._begin_run(
            store_ids=store_ids,
            region=region,
            include_dataset=include_dataset,
            plugins_only=plugins_only,
        )
        if not started:
            return {"started": False, "message": "Sync already in progress", "status": self.get_status()}

        t = threading.Thread(
            target=self._run_targets,
            args=(targets, categories),
            name="rigforge-sync",
            daemon=True,
        )
        t.start()
        return {
            "started": True,
            "background": True,
            "targets": [item["id"] for item in targets],
            "status": self.get_status(),
        }

    def sync_now(
        self,
        store_ids: Optional[Sequence[str]] = None,
        region: Optional[str] = None,
        include_dataset: bool = False,
        categories: Optional[Sequence[str]] = None,
        plugins_only: bool = False,
    ) -> Dict[str, Any]:
        """Run a blocking manual sync and return final aggregated results."""
        started, targets = self._begin_run(
            store_ids=store_ids,
            region=region,
            include_dataset=include_dataset,
            plugins_only=plugins_only,
        )
        if not started:
            return {
                "started": False,
                "completed": False,
                "message": "Sync already in progress",
                "status": self.get_status(),
            }

        self._run_targets(targets, categories)
        return {
            "started": True,
            "completed": True,
            "background": False,
            "targets": [item["id"] for item in targets],
            "status": self.get_status(),
        }

    def _run_one_target(
        self,
        target: Dict[str, Any],
        categories: Optional[Sequence[str]] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        sid = target["id"]
        try:
            if target["kind"] == "plugin":
                scraper_cls: Type[BaseScraper] = target["scraper_cls"]
                store_cfg = (target.get("store") or {}).get("config") or {}
                scraper = scraper_cls(config=store_cfg)
                res = self.sync_scraper(scraper, categories=categories)
                return sid, res

            store = target["store"]
            plat = store["platform"]
            try:
                if plat == "shopify":
                    res = sync_shopify_store(self.db, store, matcher=self.matcher)
                elif plat == "woocommerce":
                    res = sync_woocommerce_store(self.db, store, matcher=self.matcher)
                elif plat == "html_jsonld":
                    res = sync_html_jsonld_store(self.db, store, matcher=self.matcher)
                elif plat == "dataset":
                    res = sync_docyx_dataset(self.db, store, matcher=self.matcher)
                else:
                    res = {"status": "skipped", "imported": 0, "new_parts": 0, "matched_existing": 0, "error": "Manual store"}
            except Exception as exc:
                res = {"status": "error", "imported": 0, "new_parts": 0, "matched_existing": 0, "error": str(exc)[:240]}

            res["name"] = store["name"]
            res["mode"] = "adapter"
            synced_at = self.db.update_store_sync_status(
                store["id"],
                res["status"],
                res.get("imported", 0),
                res.get("error", ""),
            )
            res["last_synced"] = synced_at
            return sid, res
        finally:
            self.db.close_thread_connection()

    def _run_targets(
        self,
        targets: List[Dict[str, Any]],
        categories: Optional[Sequence[str]] = None,
    ) -> None:
        try:
            if not targets:
                return

            # Refresh matcher index once before starting parallel worker pool
            with self._matcher_lock:
                self.matcher.refresh()

            workers = min(self.max_workers, len(targets))
            if workers <= 1:
                for target in targets:
                    sid, res = self._run_one_target(target, categories)
                    self._record_target_result(sid, res)
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = [pool.submit(self._run_one_target, t, categories) for t in targets]
                    for fut in as_completed(futs):
                        sid, res = fut.result()
                        self._record_target_result(sid, res)
        finally:
            finished_at = utc_now_iso()
            with self._lock:
                any_ok = any(
                    isinstance(r, dict) and r.get("status") == "ok"
                    for r in self._status.get("results", {}).values()
                )
                if any_ok or self._status["imported_offers"] > 0:
                    self.db.set_last_synced(finished_at)
                    self._status["last_synced"] = finished_at
                self._status["running"] = False
                self._status["finished_at"] = finished_at

    def _record_target_result(self, sid: str, res: Dict[str, Any]) -> None:
        with self._lock:
            self._status["completed_stores"] += 1
            self._status["imported_offers"] += int(res.get("imported", 0))
            self._status["matched_existing"] += int(res.get("matched_existing", 0))
            self._status["new_parts"] += int(res.get("new_parts", 0))
            self._status["skipped_listings"] += int(res.get("skipped", 0))
            self._status["results"][sid] = res

    # ------------------------------------------------------------------
    # Periodic background sync scheduler
    # ------------------------------------------------------------------

    def configure_background_sync(
        self,
        *,
        enabled: bool,
        interval_seconds: int = 3600,
        region: Optional[str] = None,
        plugins_only: bool = False,
    ) -> Dict[str, Any]:
        """Enable or disable periodic background store syncing."""
        interval = max(60, int(interval_seconds))
        self.stop_background_sync()
        with self._lock:
            self._bg_config = {
                "enabled": bool(enabled),
                "interval_seconds": interval,
                "region": region.strip().upper() if region else None,
                "plugins_only": bool(plugins_only),
                "next_run_at": None,
            }
            if enabled:
                self._bg_stop.clear()
                next_dt = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=interval)
                self._bg_config["next_run_at"] = next_dt.isoformat()
                self._bg_thread = threading.Thread(
                    target=self._background_loop,
                    args=(interval, self._bg_config["region"], bool(plugins_only)),
                    name="rigforge-bg-sync",
                    daemon=True,
                )
                self._bg_thread.start()
            return dict(self._bg_config)

    def _background_loop(self, interval: int, region: Optional[str], plugins_only: bool) -> None:
        while not self._bg_stop.wait(timeout=interval):
            try:
                self.sync_now(region=region, plugins_only=plugins_only)
            except Exception:
                pass
            with self._lock:
                if self._bg_config.get("enabled"):
                    next_dt = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=interval)
                    self._bg_config["next_run_at"] = next_dt.isoformat()

    def stop_background_sync(self) -> None:
        self._bg_stop.set()
        thread = self._bg_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        with self._lock:
            self._bg_thread = None
            self._bg_config["enabled"] = False
            self._bg_config["next_run_at"] = None
