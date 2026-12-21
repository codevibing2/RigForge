"""Unit & integration tests for the modular backend.scrapers plugin package."""

from __future__ import annotations

import ast
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.request
from typing import Dict, List, Optional, Sequence, Tuple, Type

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app import create_server
from backend.db import Database
from backend.scrapers import (
    BaseScraper,
    HTTPStatusError,
    PartMatcher,
    ScraperRegistry,
    StoreListing,
    SyncManager,
    clean_price,
    extract_mpns,
    normalize_part_title,
)
from backend.scrapers import base as scraper_base
from backend.scrapers import (
    computech as computech_mod,
    ezpz as ezpz_mod,
    mdcomputers as mdcomputers_mod,
    primeabgb as primeabgb_mod,
    variety as variety_mod,
    vedant as vedant_mod,
)
from backend.scrapers.computech import ComputechScraper
from backend.scrapers.example_store import ExampleStoreScraper
from backend.scrapers.ezpz import EzpzScraper
from backend.scrapers.mdcomputers import MDComputersScraper
from backend.scrapers.primeabgb import PrimeABGBScraper
from backend.scrapers.variety import VarietyInfotechScraper
from backend.scrapers.vedant import VedantScraper
from backend.seed_data import seed_database


EXPECTED_LIVE_SCRAPERS: Dict[str, Tuple[Type[BaseScraper], str, str]] = {
    "computech": (ComputechScraper, "Computech Store", "https://computechstore.in"),
    "ezpz": (EzpzScraper, "EZPZ Solutions", "https://ezpzsolutions.in"),
    "mdcomputers": (MDComputersScraper, "MDComputers", "https://mdcomputers.in"),
    "primeabgb": (PrimeABGBScraper, "PrimeABGB", "https://www.primeabgb.com"),
    "variety": (VarietyInfotechScraper, "Variety Infotech", "https://varietyinfotech.in"),
    "vedant": (VedantScraper, "Vedant Computers", "https://www.vedantcomputers.com"),
}

EXPECTED_CATEGORIES: Tuple[str, ...] = (
    "cpu",
    "gpu",
    "motherboard",
    "ram",
    "storage",
    "psu",
    "case",
    "cooler",
    "monitor",
)

SCRAPER_MODULES = {
    "computech": computech_mod,
    "ezpz": ezpz_mod,
    "mdcomputers": mdcomputers_mod,
    "primeabgb": primeabgb_mod,
    "variety": variety_mod,
    "vedant": vedant_mod,
}


class _MockPluginA(BaseScraper):
    store_id = "mock_store_a"
    retailer_name = "Mock Store A"
    base_url = "https://mock-a.example.in"
    region = "IN"
    currency = "INR"
    enabled = True
    is_template = False
    rate_limit_rps = 0.0
    supported_categories = ("cpu", "gpu", "storage", "ram")

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        return [
            self.make_listing(
                title="AMD Ryzen 7 9800X3D Desktop Processor 8 Cores 16 Threads (100-100001084WOF)",
                price_inr="₹43,499",
                mrp_inr="₹49,999",
                in_stock=True,
                url="https://mock-a.example.in/p/ryzen-7-9800x3d",
                sku="100-100001084WOF",
                category="cpu",
                raw_specs={"mpn": "100-100001084WOF"},
            ),
            self.make_listing(
                title="ZOTAC GAMING GeForce RTX 5070 Twin Edge OC 12GB GDDR7 Graphics Card",
                price_inr=54999,
                in_stock=True,
                url="https://mock-a.example.in/p/zotac-rtx-5070-twin-edge",
                sku="ZT-B50700E-10P",
                category="gpu",
                raw_specs={"mpn": "ZT-B50700E-10P"},
            ),
            self.make_listing(
                title="Samsung 990 PRO 2TB M.2 NVMe Gen4 Internal SSD (MZ-V9P2T0BW)",
                price_inr=14899,
                in_stock=True,
                url="https://mock-a.example.in/p/samsung-990-pro-2tb",
                sku="MZ-V9P2T0BW",
                category="storage",
                raw_specs={"mpn": "MZ-V9P2T0BW"},
            ),
            self.make_listing(
                title="G.Skill Flare X5 32GB (2 x 16GB) DDR5 6000MHz CL30 Desktop Memory",
                price_inr=9199,
                in_stock=False,
                url="https://mock-a.example.in/p/gskill-flare-x5-32gb",
                sku="F5-6000J3038F16GX2-FX5",
                category="ram",
            ),
            self.make_listing(
                title="Thermal Grizzly Kryonaut Thermal Paste 1g",
                price_inr=699,
                in_stock=True,
                url="https://mock-a.example.in/p/thermal-paste",
                category="",
            ),
        ]


class _MockPluginB(BaseScraper):
    store_id = "mock_store_b"
    retailer_name = "Mock Store B"
    base_url = "https://mock-b.example.in"
    region = "IN"
    currency = "INR"
    enabled = True
    is_template = False
    rate_limit_rps = 0.0
    supported_categories = ("cpu", "gpu", "storage", "motherboard")

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        return [
            self.make_listing(
                title="AMD Ryzen 7 9800X3D AM5 Unlocked Gaming CPU",
                price_inr=43299,
                in_stock=True,
                url="https://mock-b.example.in/item/9800x3d",
                sku="100-100001084WOF",
                category="cpu",
            ),
            self.make_listing(
                title="MSI MAG B850 TOMAHAWK MAX WIFI AM5 ATX Motherboard",
                price_inr=21299,
                in_stock=True,
                url="https://mock-b.example.in/item/msi-b850-tomahawk",
                sku="7E62-002R",
                category="motherboard",
            ),
            # Brand-new GPU not in seeded catalog (should create 1 new part, not merge into Zotac/Galax)
            self.make_listing(
                title="ASUS ROG Strix GeForce RTX 5070 OC 12GB Black",
                price_inr=63999,
                in_stock=True,
                url="https://mock-b.example.in/item/asus-strix-5070",
                sku="90YV0M10-M0NA00",
                category="gpu",
                raw_specs={"mpn": "90YV0M10-M0NA00"},
            ),
        ]


class TestScraperPluginArchitecture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_scrapers.db")
        self.db = Database(self.db_path)
        seed_database(self.db)

    def _insert_fixture_parts(self) -> None:
        """Insert minimal explicit fixture parts with valid canonical URLs for matcher/dedup tests."""
        fixtures = [
            ("ryzen-7-9800x3d", "cpu", "AMD Ryzen 7 9800X3D", "AMD", {"socket": "AM5", "cores": 8, "threads": 16}, "black", False, 44999.0),
            ("ryzen-5-7600", "cpu", "AMD Ryzen 5 7600", "AMD", {"socket": "AM5", "cores": 6, "threads": 12}, "black", False, 17499.0),
            ("i5-14600kf", "cpu", "Intel Core i5-14600KF", "Intel", {"socket": "LGA1700", "cores": 14, "threads": 20}, "black", False, 21999.0),
            ("rtx-5070-twin", "gpu", "Zotac Gaming GeForce RTX 5070 Twin Edge 12GB", "Zotac", {"chipset": "RTX 5070", "vram_gb": 12}, "black", False, 56999.0),
            ("samsung-990pro-2tb", "storage", "Samsung 990 Pro 2TB NVMe Gen4 SSD", "Samsung", {"capacity_gb": 2000, "interface": "NVMe Gen4"}, "black", False, 15999.0),
            ("ddr5-32g-6000-cl30-gskill", "ram", "G.Skill Flare X5 32GB (2x16GB) DDR5-6000 CL30", "G.Skill", {"ddr_type": "DDR5", "capacity_gb": 32, "speed_mts": 6000, "cl": 30}, "black", False, 9499.0),
            ("b850-tomahawk", "motherboard", "MSI MAG B850 Tomahawk Max WiFi", "MSI", {"socket": "AM5", "chipset": "B850", "ddr_type": "DDR5", "form_factor": "ATX"}, "black", False, 21999.0),
        ]
        for pid, cat, name, brand, specs, color, has_rgb, price in fixtures:
            self.db.upsert_part_and_offer(
                {
                    "id": pid,
                    "category": cat,
                    "name": name,
                    "brand": brand,
                    "model_key": f"{cat}:{pid}",
                    "specs": specs,
                    "color": color,
                    "has_rgb": has_rgb,
                    "source": "live_sync",
                },
                {
                    "store_id": "elitehubs",
                    "store_name": "EliteHubs",
                    "region": "IN",
                    "price_native": price,
                    "currency": "INR",
                    "in_stock": True,
                    "url": f"https://elitehubs.com/products/{pid}",
                    "sku": f"FIX-{pid}",
                },
            )

    def tearDown(self) -> None:
        self.db.close_all()
        self.tmpdir.cleanup()

    def test_store_listing_and_base_scraper_http_retry_rate_limit(self) -> None:
        listing = StoreListing(
            retailer="test_store",
            title="  AMD Ryzen 7 7800X3D  ",
            price_inr="₹37,499.00",  # type: ignore[arg-type]
            in_stock=True,
            url="https://example.in/7800x3d",
            sku="100-100000910WOF",
            category="CPU",
            raw_specs={"socket": "AM5"},
        )
        self.assertTrue(listing.is_valid())
        self.assertEqual(listing.price_inr, 37499.0)
        self.assertEqual(listing.category, "cpu")
        self.assertEqual(clean_price("Rs. 1,24,999"), 124999.0)

        # Retry backoff on transient 429 & browser headers verification
        calls: List[dict] = []

        def flaky_sync_fetcher(url: str, headers: dict, timeout: float) -> str:
            calls.append({"url": url, "headers": headers, "timeout": timeout})
            if len(calls) < 3:
                raise HTTPStatusError(429, url, "Too Many Requests", retry_after="0")
            return '{"ok": true}'

        scraper = ExampleStoreScraper(
            rate_limit_rps=50.0,
            max_retries=3,
            backoff_base=0.001,
            sync_fetcher=flaky_sync_fetcher,
        )
        with scraper:
            data = scraper.fetch_json("https://example-pc-store.in/api/test", params={"page": 1})
        self.assertEqual(data, {"ok": True})
        self.assertEqual(len(calls), 3)
        self.assertIn("page=1", calls[0]["url"])
        self.assertIn("Mozilla/5.0", calls[0]["headers"]["User-Agent"])
        self.assertIn("Accept-Language", calls[0]["headers"])

        # Non-retryable 404 should fail immediately without retries
        err_calls = 0

        def not_found_fetcher(url: str, headers: dict, timeout: float) -> str:
            nonlocal err_calls
            err_calls += 1
            raise HTTPStatusError(404, url, "Not Found")

        scraper_404 = ExampleStoreScraper(
            rate_limit_rps=0.0,
            max_retries=3,
            backoff_base=0.001,
            sync_fetcher=not_found_fetcher,
        )
        with self.assertRaises(HTTPStatusError):
            scraper_404.fetch_text("https://example-pc-store.in/missing")
        self.assertEqual(err_calls, 1)

    def test_example_store_sync_and_async_html_scraping(self) -> None:
        sample_html = """
        <html><body>
          <div class="product-card" data-sku="100-100001084WOF" data-mpn="100-100001084WOF">
            <a href="/product/9800x3d"><span class="product-title">AMD Ryzen 7 9800X3D Processor</span></a>
            <span class="product-price">₹44,299</span>
            <span class="stock-status">In Stock</span>
          </div>
          <div class="product-card" data-sku="OOS-1">
            <a href="/product/7800x3d"><span class="product-title">AMD Ryzen 7 7800X3D Processor</span></a>
            <span class="product-price">₹36,999</span>
            <span class="stock-status">Out of Stock</span>
          </div>
        </body></html>
        """
        scraper = ExampleStoreScraper(
            rate_limit_rps=0.0,
            sync_fetcher=lambda url, headers, timeout: sample_html,
        )
        sync_listings = scraper.scrape(categories=["cpu"])
        self.assertEqual(len(sync_listings), 2)
        self.assertEqual(sync_listings[0].price_inr, 44299.0)
        self.assertTrue(sync_listings[0].in_stock)
        self.assertEqual(sync_listings[0].url, "https://example-pc-store.in/product/9800x3d")
        self.assertFalse(sync_listings[1].in_stock)

        async def mock_async_fetcher(url: str, headers: dict, timeout: float) -> str:
            await asyncio.sleep(0)
            return sample_html

        async_scraper = ExampleStoreScraper(
            rate_limit_rps=0.0,
            async_fetcher=mock_async_fetcher,
        )
        async_listings = asyncio.run(async_scraper.ascrape(categories=["cpu"]))
        self.assertEqual(len(async_listings), 2)
        self.assertEqual(async_listings[0].sku, "100-100001084WOF")

    def test_matcher_deduplication_mpn_and_guardrails(self) -> None:
        self._insert_fixture_parts()
        matcher = PartMatcher(self.db)

        # Normalization & MPN extraction
        self.assertIn("MZ-V9P2T0BW", extract_mpns("Samsung 990 PRO 2TB SSD (MZ-V9P2T0BW)"))
        self.assertIn("ddr5 6000 cl30", normalize_part_title("G.Skill Flare X5 32GB (2 x 16GB) DDR5-6000 CL30"))

        # Exact canonical CPU match (no duplicate for seeded ryzen-7-9800x3d)
        m_cpu = matcher.match_listing(
            StoreListing("test", "AMD Ryzen 7 9800X3D Desktop Processor 8 Cores", 44000, True, "https://x/1", category="cpu")
        )
        self.assertTrue(m_cpu.matched)
        self.assertEqual(m_cpu.part_id, "ryzen-7-9800x3d")

        # CPU guardrail: 14600K must NOT merge into 14600KF; 7600 must NOT merge into 7600X
        m_7600 = matcher.match_listing(
            StoreListing("test", "AMD Ryzen 5 7600 Desktop Processor", 17000, True, "https://x/2", category="cpu")
        )
        self.assertEqual(m_7600.part_id, "ryzen-5-7600")
        m_14600k = matcher.match_listing(
            StoreListing("test", "Intel Core i5-14600K Desktop Processor", 24000, True, "https://x/3", category="cpu")
        )
        self.assertFalse(m_14600k.matched)

        # GPU fuzzy match + brand/chipset/color guardrails
        m_gpu = matcher.match_listing(
            StoreListing("test", "ZOTAC GAMING GeForce RTX 5070 Twin Edge OC 12GB GDDR7", 55000, True, "https://x/4", category="gpu")
        )
        self.assertTrue(m_gpu.matched)
        self.assertEqual(m_gpu.part_id, "rtx-5070-twin")

        m_gpu_diff_brand = matcher.match_listing(
            StoreListing("test", "ASUS ROG Strix GeForce RTX 5070 OC 12GB Black", 62000, True, "https://x/5", category="gpu")
        )
        self.assertFalse(m_gpu_diff_brand.matched)

        m_gpu_diff_color = matcher.match_listing(
            StoreListing("test", "Zotac Gaming GeForce RTX 5070 Twin Edge 12GB White", 57000, True, "https://x/6", category="gpu")
        )
        self.assertFalse(m_gpu_diff_color.matched)

        # Storage capacity guardrail (1TB vs 2TB vs 4TB)
        m_ssd = matcher.match_listing(
            StoreListing("test", "Samsung 990 PRO 2TB M.2 NVMe Gen4 Internal SSD (MZ-V9P2T0BW)", 15000, True, "https://x/7", sku="MZ-V9P2T0BW", category="storage")
        )
        self.assertTrue(m_ssd.matched)
        self.assertEqual(m_ssd.part_id, "samsung-990pro-2tb")

        # Persist MPN onto matched part, refresh matcher, and confirm Stage 1 MPN match (confidence 1.0)
        self.db.upsert_matched_offer(
            m_ssd.part_id,  # type: ignore[arg-type]
            {
                "store_id": "test_store",
                "store_name": "Test Store",
                "region": "IN",
                "price_native": 15000.0,
                "currency": "INR",
                "in_stock": True,
                "url": "https://x/7",
                "sku": "MZ-V9P2T0BW",
            },
            mpns=m_ssd.extracted_mpns,
        )
        matcher.refresh()
        m_ssd_mpn = matcher.match_listing(
            StoreListing("other_store", "Samsung NVMe Gen4 2TB SSD", 14799, True, "https://y/7", sku="MZ-V9P2T0BW", category="storage")
        )
        self.assertTrue(m_ssd_mpn.matched)
        self.assertEqual(m_ssd_mpn.method, "mpn")
        self.assertEqual(m_ssd_mpn.confidence, 1.0)
        self.assertEqual(m_ssd_mpn.part_id, "samsung-990pro-2tb")

        # RAM RGB & model guardrail (Flare X5 != Trident Z5 RGB)
        m_ram = matcher.match_listing(
            StoreListing("test", "G.Skill Flare X5 32GB (2 x 16GB) DDR5 6000MHz CL30", 9200, True, "https://x/8", category="ram")
        )
        self.assertTrue(m_ram.matched)
        self.assertEqual(m_ram.part_id, "ddr5-32g-6000-cl30-gskill")

    def test_registry_auto_discovery_and_validation(self) -> None:
        reg = ScraperRegistry()
        discovered = reg.discover()
        self.assertEqual(reg.discovery_errors, {})
        self.assertIn("example_store", discovered)

        # All 6 live Indian retailer scrapers auto-discover as active; example_store stays excluded as template
        active = reg.list_scrapers(include_disabled=False, include_templates=False)
        active_ids = [cls.store_id for cls in active]
        self.assertEqual(active_ids, sorted(EXPECTED_LIVE_SCRAPERS.keys()))
        self.assertNotIn("example_store", active_ids)

        all_discovered = reg.list_scrapers(include_disabled=True, include_templates=True)
        self.assertEqual(len(all_discovered), len(EXPECTED_LIVE_SCRAPERS) + 1)

        # Verify metadata contract on every discovered retailer scraper
        for store_id, (expected_cls, expected_name, expected_url) in EXPECTED_LIVE_SCRAPERS.items():
            cls = reg.get(store_id, include_templates=False)
            self.assertIs(cls, expected_cls)
            self.assertEqual(cls.retailer_name, expected_name)
            self.assertEqual(cls.base_url, expected_url)
            self.assertEqual(cls.region, "IN")
            self.assertEqual(cls.currency, "INR")
            self.assertTrue(cls.enabled)
            self.assertFalse(cls.is_template)
            self.assertEqual(cls.rate_limit_rps, 1.0)
            self.assertEqual(cls.max_retries, 3)
            self.assertEqual(cls.backoff_base, 1.0)
            for cat in EXPECTED_CATEGORIES:
                self.assertIn(cat, cls.supported_categories, f"{store_id} missing category {cat}")

        # Registering additional active plugin
        reg.register(_MockPluginA)
        self.assertIs(reg.get("mock_store_a"), _MockPluginA)
        self.assertEqual(len(reg.list_scrapers()), len(EXPECTED_LIVE_SCRAPERS) + 1)

        # Reject abstract subclass
        with self.assertRaises(TypeError):
            reg.register(BaseScraper)  # type: ignore[arg-type]

    def test_sync_manager_concurrent_wal_upserts_and_zero_duplicates(self) -> None:
        self._insert_fixture_parts()
        initial_part_count = self.db.count_parts()
        reg = ScraperRegistry()
        reg.register(_MockPluginA)
        reg.register(_MockPluginB)

        mgr = SyncManager(self.db, registry=reg, max_workers=4)
        res = mgr.sync_now(plugins_only=True)

        self.assertTrue(res["started"])
        self.assertTrue(res["completed"])
        status = res["status"]
        self.assertFalse(status["running"])
        self.assertEqual(status["total_stores"], 2)
        self.assertEqual(status["completed_stores"], 2)
        self.assertEqual(status["imported_offers"], 7)  # 4 valid from A (1 paste skipped) + 3 valid from B
        self.assertEqual(status["matched_existing"], 6)
        self.assertEqual(status["new_parts"], 1)  # Only ASUS ROG Strix RTX 5070 is genuinely new
        self.assertEqual(status["skipped_listings"], 1)
        self.assertIsNotNone(status["last_synced"])

        # Catalog count grew by exactly 1 (zero duplicates created for matched seeded parts!)
        self.assertEqual(self.db.count_parts(), initial_part_count + 1)

        # Live store URLs & prices were upserted onto existing seeded part ryzen-7-9800x3d
        offers = self.db.get_offers_for_part("ryzen-7-9800x3d", region="IN")
        by_store = {o["store_id"]: o for o in offers}
        self.assertIn("mock_store_a", by_store)
        self.assertIn("mock_store_b", by_store)
        self.assertEqual(by_store["mock_store_a"]["url"], "https://mock-a.example.in/p/ryzen-7-9800x3d")
        self.assertEqual(by_store["mock_store_b"]["price_native"], 43299.0)

        # Re-running sync should create 0 new parts (ASUS Strix now matches via MPN/index!)
        res2 = mgr.sync_now(plugins_only=True)
        self.assertEqual(res2["status"]["new_parts"], 0)
        self.assertEqual(res2["status"]["matched_existing"], 7)
        self.assertEqual(self.db.count_parts(), initial_part_count + 1)

        # Verify background sync toggle starts & stops cleanly
        bg = mgr.configure_background_sync(enabled=True, interval_seconds=3600, region="IN", plugins_only=True)
        self.assertTrue(bg["enabled"])
        self.assertIsNotNone(bg["next_run_at"])
        mgr.stop_background_sync()
        self.assertFalse(mgr.get_status()["background_sync"]["enabled"])

    def test_http_sync_endpoints_and_frontend_payloads(self) -> None:
        self._insert_fixture_parts()
        server, srv_db, sync_mgr = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        sync_mgr.registry.register(_MockPluginA)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"

        def req_json(path: str, method: str = "GET", body=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"Content-Type": "application/json"} if data else {}
            r = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        try:
            # Discover scrapers endpoint
            st, scr = req_json("/api/sync/scrapers?include_templates=1&include_disabled=1")
            self.assertEqual(st, 200)
            ids = {s["store_id"] for s in scr["scrapers"]}
            self.assertIn("example_store", ids)
            self.assertIn("mock_store_a", ids)

            # Manual blocking sync endpoint
            st, run_res = req_json("/api/sync/run", "POST", {"store_ids": ["mock_store_a"]})
            self.assertEqual(st, 200)
            self.assertTrue(run_res["completed"])
            self.assertEqual(run_res["status"]["imported_offers"], 4)
            self.assertIsNotNone(run_res["status"]["last_synced"])

            # Single-store manual sync endpoint
            st, one_res = req_json("/api/sync/store/mock_store_a", "POST", {})
            self.assertEqual(st, 200)
            self.assertTrue(one_res["completed"])

            # Background sync start endpoint (async)
            st, start_res = req_json("/api/sync/start", "POST", {"store_ids": ["mock_store_a"]})
            self.assertEqual(st, 200)
            self.assertTrue(start_res["started"])
            for _ in range(50):
                _, status_res = req_json("/api/sync/status")
                if not status_res["running"]:
                    break
                time.sleep(0.02)
            self.assertFalse(status_res["running"])
            self.assertIsNotNone(status_res["last_synced"])

            # Periodic background sync config endpoint
            st, bg_on = req_json("/api/sync/background", "POST", {"enabled": True, "interval_seconds": 1800, "plugins_only": True})
            self.assertEqual(st, 200)
            self.assertTrue(bg_on["background_sync"]["enabled"])
            st, bg_off = req_json("/api/sync/background", "POST", {"enabled": False})
            self.assertEqual(st, 200)
            self.assertFalse(bg_off["background_sync"]["enabled"])

            # Bootstrap, parts list, part detail & analyze all expose last_synced + live store URLs
            st, boot = req_json("/api/bootstrap")
            self.assertEqual(st, 200)
            self.assertIsNotNone(boot["last_synced"])
            self.assertIn("scrapers", boot)

            st, parts_res = req_json("/api/parts?category=cpu&region=IN")
            self.assertEqual(st, 200)
            self.assertIsNotNone(parts_res["last_synced"])
            cpu_item = next(it for it in parts_res["items"] if it["id"] == "ryzen-7-9800x3d")
            self.assertIsNotNone(cpu_item["last_synced"])
            self.assertTrue(
                any(u["url"] == "https://mock-a.example.in/p/ryzen-7-9800x3d" for u in cpu_item["store_urls"])
            )

            st, detail = req_json("/api/parts/ryzen-7-9800x3d?region=IN")
            self.assertEqual(st, 200)
            self.assertIsNotNone(detail["last_synced"])
            self.assertTrue(
                any(u["url"] == "https://mock-a.example.in/p/ryzen-7-9800x3d" for u in detail["store_urls"])
            )

            st, analysis = req_json(
                "/api/analyze",
                "POST",
                {"parts": {"cpu": {"part_id": "ryzen-7-9800x3d", "store_id": "mock_store_a"}}, "region": "IN"},
            )
            self.assertEqual(st, 200)
            self.assertIsNotNone(analysis["last_synced"])
            self.assertEqual(analysis["resolved_items"][0]["url"], "https://mock-a.example.in/p/ryzen-7-9800x3d")
            self.assertIsNotNone(analysis["resolved_items"][0]["last_synced"])
        finally:
            sync_mgr.registry.unregister("mock_store_a")
            sync_mgr.stop_background_sync()
            server.shutdown()
            server.server_close()
            srv_db.close_all()


# ---------------------------------------------------------------------------
# Realistic HTML & JSON-LD Fixtures for All 6 Indian Retailer Scrapers
# ---------------------------------------------------------------------------

CLOUDFLARE_CHALLENGE_HTML = """<!DOCTYPE html>
<html lang="en-US">
<head><title>Just a moment...</title></head>
<body>
  <div id="cf-browser-verification">
    <div id="challenge-running">Checking your browser before accessing the site.</div>
    <script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script>
    <script>window.__cf_chl_opt = {cType: 'managed'};</script>
    <noscript>Enable JavaScript and cookies to continue</noscript>
  </div>
</body>
</html>
"""

CLOUDFLARE_BLOCK_HTML = """<!DOCTYPE html>
<html>
<head><title>Attention Required! | Cloudflare</title></head>
<body><h1>Sorry, you have been blocked</h1></body>
</html>
"""

MALFORMED_HTML_SAMPLES: Tuple[str, ...] = (
    "",
    "   \n\t  ",
    "<html><body><div>No products here</div></body></html>",
    "<li class='product'><h2 class='woocommerce-loop-product__title'>Broken Unclosed",
    '<script type="application/ld+json">{invalid json: [1, 2</script><div class="product-layout"></div>',
    CLOUDFLARE_CHALLENGE_HTML,
    CLOUDFLARE_BLOCK_HTML,
)


def _build_jsonld_fixture(base_url: str, path_prefix: str = "/product") -> str:
    """Realistic Schema.org JSON-LD fixture covering @graph, ItemList, AggregateOffer, list offers, OOS, and dedupe."""
    b = base_url.rstrip("/")
    return f"""<!DOCTYPE html>
<html>
<head>
  <title>Processors</title>
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@graph": [
      {{
        "@type": "ItemList",
        "itemListElement": [
          {{
            "@type": "ListItem",
            "position": 1,
            "item": {{
              "@type": "Product",
              "name": "AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)",
              "url": "{path_prefix}/amd-ryzen-7-9800x3d/?utm_source=google&utm_medium=cpc#reviews",
              "sku": "SKU-9800X3D",
              "mpn": "100-100001084WOF",
              "brand": {{"@type": "Brand", "name": "AMD"}},
              "image": ["{b}/images/9800x3d.webp"],
              "offers": {{
                "@type": "Offer",
                "priceCurrency": "INR",
                "price": "43499",
                "availability": "https://schema.org/InStock",
                "priceSpecification": [
                  {{"@type": "UnitPriceSpecification", "priceType": "https://schema.org/ListPrice", "price": "49999"}}
                ]
              }}
            }}
          }},
          {{
            "@type": "ListItem",
            "position": 2,
            "item": {{
              "@type": "Product",
              "name": "AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)",
              "url": "{b}{path_prefix}/amd-ryzen-7-7800x3d/?utm_campaign=sale#top",
              "sku": "SKU-7800X3D",
              "brand": "AMD",
              "image": "{b}/images/7800x3d.jpg",
              "offers": {{
                "@type": "Offer",
                "priceCurrency": "INR",
                "price": "36999",
                "availability": "https://schema.org/OutOfStock"
              }}
            }}
          }}
        ]
      }},
      {{
        "@type": "Product",
        "name": "AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)",
        "url": "{b}{path_prefix}/amd-ryzen-7-9800x3d/",
        "sku": "SKU-9800X3D",
        "offers": {{
          "@type": "Offer",
          "price": "43499",
          "availability": "https://schema.org/InStock"
        }}
      }},
      {{
        "@type": "Product",
        "name": "AMD Ryzen 5 7600 Desktop Processor (100-100001015BOX)",
        "url": "{path_prefix}/amd-ryzen-5-7600/",
        "sku": "SKU-7600",
        "brand": {{"@type": "Brand", "name": "AMD"}},
        "image": {{"@type": "ImageObject", "url": "{b}/images/7600.jpg"}},
        "offers": {{
          "@type": "AggregateOffer",
          "lowPrice": "17299",
          "highPrice": "21999",
          "availability": "https://schema.org/InStock",
          "offers": [
            {{"@type": "Offer", "price": "17299", "availability": "https://schema.org/InStock"}},
            {{"@type": "Offer", "price": "17999", "availability": "https://schema.org/OutOfStock"}}
          ]
        }}
      }}
    ]
  }}
  </script>
</head>
<body><main></main></body>
</html>
"""


RETAILER_HTML_FIXTURES: Dict[str, str] = {
    "computech": """<!DOCTYPE html>
<html><body>
<ul class="products">
  <li class="product type-product instock" data-product_sku="CT-9800X3D">
    <div class="product-wrapper">
      <div class="product-element-top">
        <a href="/product/amd-ryzen-7-9800x3d/?utm_source=ig&amp;ref=home#spec" class="product-image-link">
          <img data-src="/wp-content/uploads/9800x3d.webp" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="9800X3D" />
        </a>
      </div>
      <h2 class="woocommerce-loop-product__title">
        <a href="/product/amd-ryzen-7-9800x3d/?utm_source=ig#spec">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a>
      </h2>
      <span class="price">
        <del><span class="woocommerce-Price-amount">₹49,999</span></del>
        <ins><span class="woocommerce-Price-amount">₹43,499</span></ins>
      </span>
      <div class="wd-add-btn"><a href="?add-to-cart=101" class="button add_to_cart_button" data-product_sku="CT-9800X3D">Add to cart</a></div>
    </div>
  </li>
  <li class="product type-product outofstock" data-product_sku="CT-7800X3D">
    <div class="product-wrapper">
      <h2 class="woocommerce-loop-product__title">
        <a href="/product/amd-ryzen-7-7800x3d/">AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)</a>
      </h2>
      <span class="price"><span class="woocommerce-Price-amount">₹36,999</span></span>
      <span class="out-of-stock">Out of stock</span>
      <button disabled class="button disabled">Read more</button>
    </div>
  </li>
  <li class="product type-product instock" data-product_sku="CT-9800X3D">
    <h2 class="woocommerce-loop-product__title">
      <a href="/product/amd-ryzen-7-9800x3d/">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a>
    </h2>
    <span class="price"><ins><span class="woocommerce-Price-amount">₹43,499</span></ins></span>
  </li>
</ul>
</body></html>
""",
    "ezpz": """<!DOCTYPE html>
<html><body>
<ul class="products columns-4">
  <li class="product type-product instock" data-product_sku="EZ-9800X3D">
    <a href="/product/amd-ryzen-7-9800x3d/?utm_medium=banner#buy" class="woocommerce-LoopProduct-link">
      <img class="wp-post-image" data-lazy-src="https://ezpzsolutions.in/wp-content/uploads/9800x3d.jpg" src="data:image/svg+xml;base64,PHN2Zy8+" />
      <h2 class="woocommerce-loop-product__title">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</h2>
      <span class="price">
        <del><span class="woocommerce-Price-amount">₹49,999.00</span></del>
        <ins><span class="woocommerce-Price-amount">₹43,299.00</span></ins>
      </span>
    </a>
    <a href="?add-to-cart=201" class="button add_to_cart_button" data-product_sku="EZ-9800X3D">Add to cart</a>
  </li>
  <li class="product type-product outofstock" data-product_sku="EZ-7800X3D">
    <a href="/product/amd-ryzen-7-7800x3d/" class="woocommerce-LoopProduct-link">
      <h2 class="woocommerce-loop-product__title">AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)</h2>
      <span class="price"><span class="woocommerce-Price-amount">₹36,799.00</span></span>
    </a>
    <span class="out-of-stock">Sold Out</span>
    <button disabled class="button">Out of stock</button>
  </li>
  <li class="product type-product instock">
    <a href="/product/amd-ryzen-7-9800x3d/" class="woocommerce-LoopProduct-link">
      <h2 class="woocommerce-loop-product__title">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</h2>
      <span class="price"><span class="woocommerce-Price-amount">₹43,299.00</span></span>
    </a>
  </li>
</ul>
</body></html>
""",
    "mdcomputers": """<!DOCTYPE html>
<html><body>
<div class="products-list">
  <div class="product-layout">
    <div class="product-item-container" data-sku="MD-9800X3D" data-product-id="40101">
      <div class="product-image-container">
        <a href="/amd-ryzen-7-9800x3d.html?utm_source=feed#details">
          <img data-src="https://mdcomputers.in/image/cache/9800x3d.jpg" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" />
        </a>
      </div>
      <div class="caption">
        <h4><a href="/amd-ryzen-7-9800x3d.html?utm_source=feed#details">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a></h4>
        <div class="model">Model: 100-100001084WOF</div>
        <p class="price">
          <span class="price-new">₹43,599</span>
          <span class="price-old">₹49,999</span>
          <span class="price-tax">Ex Tax: ₹36,948</span>
        </p>
      </div>
      <button type="button" onclick="cart.add('40101');">Add to Cart</button>
    </div>
  </div>
  <div class="product-layout">
    <div class="product-item-container" data-sku="MD-7800X3D">
      <div class="caption">
        <h4><a href="/amd-ryzen-7-7800x3d.html">AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)</a></h4>
        <p class="price">₹37,199 <span class="price-tax">Ex Tax: ₹31,524</span></p>
      </div>
      <span class="out-of-stock">Out of Stock</span>
      <button type="button" class="btn-cart disabled" disabled>Out of Stock</button>
    </div>
  </div>
  <div class="product-layout">
    <div class="product-item-container">
      <div class="caption">
        <h4><a href="/amd-ryzen-7-9800x3d.html">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a></h4>
        <p class="price"><span class="price-new">₹43,599</span></p>
      </div>
    </div>
  </div>
</div>
</body></html>
""",
    "primeabgb": """<!DOCTYPE html>
<html><body>
<ul class="products">
  <li class="product type-product instock" data-product_sku="PA-9800X3D">
    <div class="product-wrapper">
      <div class="product-inner">
        <a href="/online-price-reviews-india/amd-ryzen-7-9800x3d/?utm_source=search#tab" class="woocommerce-LoopProduct-link">
          <img data-src="https://www.primeabgb.com/wp-content/uploads/9800x3d.jpg" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" />
        </a>
        <h2 class="woocommerce-loop-product__title">
          <a href="/online-price-reviews-india/amd-ryzen-7-9800x3d/?utm_source=search#tab">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a>
        </h2>
        <span class="price">
          <del><span class="screen-reader-text">Original price was: ₹49,999.</span><span class="woocommerce-Price-amount">₹49,999</span></del>
          <ins><span class="screen-reader-text">Current price is: ₹43,399.</span><span class="woocommerce-Price-amount">₹43,399</span></ins>
        </span>
        <a href="?add-to-cart=301" class="button add_to_cart_button" data-product_sku="PA-9800X3D">Add to cart</a>
      </div>
    </div>
  </li>
  <li class="product type-product outofstock" data-product_sku="PA-7800X3D">
    <div class="product-wrapper">
      <h3 class="product-name"><a href="/online-price-reviews-india/amd-ryzen-7-7800x3d/">AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)</a></h3>
      <span class="price"><span class="woocommerce-Price-amount">₹36,899</span></span>
      <span class="stock out-of-stock">Out of stock</span>
      <button disabled class="single_add_to_cart_button disabled">Sold Out</button>
    </div>
  </li>
  <li class="product type-product instock">
    <h2 class="woocommerce-loop-product__title">
      <a href="/online-price-reviews-india/amd-ryzen-7-9800x3d/">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a>
    </h2>
    <span class="price"><span class="woocommerce-Price-amount">₹43,399</span></span>
  </li>
</ul>
</body></html>
""",
    "variety": """<!DOCTYPE html>
<html><body>
<ul class="products">
  <li class="product type-product instock" data-product_sku="VI-9800X3D">
    <div class="product-grid-item">
      <a href="/product/amd-ryzen-7-9800x3d/?utm_term=cpu#overview" class="product-image-link">
        <img class="wp-post-image" data-src="https://varietyinfotech.in/wp-content/uploads/9800x3d.jpg" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" />
      </a>
      <h2 class="woocommerce-loop-product__title">
        <a href="/product/amd-ryzen-7-9800x3d/?utm_term=cpu#overview">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a>
      </h2>
      <span class="price">
        <del><span class="woocommerce-Price-amount"><bdi>₹49,999.00</bdi></span></del>
        <ins><span class="woocommerce-Price-amount"><bdi>₹43,199.00</bdi></span></ins>
      </span>
      <a href="?add-to-cart=501" class="button add_to_cart_button" data-product_sku="VI-9800X3D">Add to cart</a>
    </div>
  </li>
  <li class="product type-product outofstock" data-product_sku="VI-7800X3D">
    <div class="product-small">
      <div class="product-title"><a href="/product/amd-ryzen-7-7800x3d/">AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)</a></div>
      <span class="price"><span class="woocommerce-Price-amount">₹36,499</span></span>
      <span class="out-of-stock">Sold Out</span>
      <button disabled>Out of Stock</button>
    </div>
  </li>
  <li class="product type-product instock">
    <h2 class="woocommerce-loop-product__title">
      <a href="/product/amd-ryzen-7-9800x3d/">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a>
    </h2>
    <span class="price"><span class="woocommerce-Price-amount">₹43,199</span></span>
  </li>
</ul>
</body></html>
""",
    "vedant": """<!DOCTYPE html>
<html><body>
<div class="main-products product-grid">
  <div class="product-layout" data-product-id="60101">
    <div class="product-thumb">
      <div class="image">
        <a href="/amd-ryzen-7-9800x3d-processor?utm_source=newsletter#specs">
          <img data-src="https://www.vedantcomputers.com/image/cache/9800x3d.jpg" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" />
        </a>
      </div>
      <div class="caption">
        <div class="stats">
          <span class="stat-1"><span class="stats-label">Brand:</span><a href="/amd">AMD</a></span>
          <span class="stat-2"><span class="stats-label">Model:</span><span>100-100001084WOF</span></span>
        </div>
        <div class="name"><a href="/amd-ryzen-7-9800x3d-processor?utm_source=newsletter#specs">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a></div>
        <div class="price">
          <span class="price-new">₹43,699</span>
          <span class="price-old">₹49,999</span>
          <span class="price-tax">Ex Tax: ₹37,033</span>
        </div>
        <button class="btn-cart" onclick="cart.add('60101')">Add to Cart</button>
      </div>
    </div>
  </div>
  <div class="product-layout" data-product-id="60102">
    <div class="product-thumb">
      <span class="product-label product-label-out-of-stock">Out of Stock</span>
      <div class="caption">
        <div class="name"><a href="/amd-ryzen-7-7800x3d-processor">AMD Ryzen 7 7800X3D Desktop Processor (100-100000910WOF)</a></div>
        <div class="price">₹36,950 <span class="price-tax">Ex Tax: ₹31,313</span></div>
        <button class="btn-cart disabled" disabled>Notify Me</button>
      </div>
    </div>
  </div>
  <div class="product-layout">
    <div class="product-thumb">
      <div class="caption">
        <div class="name"><a href="/amd-ryzen-7-9800x3d-processor">AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)</a></div>
        <div class="price"><span class="price-new">₹43,699</span></div>
      </div>
    </div>
  </div>
</div>
</body></html>
""",
}

EXPECTED_HTML_PRICES: Dict[str, Tuple[float, float, float]] = {
    # store_id: (first_sale_price, first_mrp, second_oos_price)
    "computech": (43499.0, 49999.0, 36999.0),
    "ezpz": (43299.0, 49999.0, 36799.0),
    "mdcomputers": (43599.0, 49999.0, 37199.0),
    "primeabgb": (43399.0, 49999.0, 36899.0),
    "variety": (43199.0, 49999.0, 36499.0),
    "vedant": (43699.0, 49999.0, 36950.0),
}


def _make_seeded_sync_jsonld(store_id: str, base_url: str, category: str) -> str:
    """Category JSON-LD fixture for end-to-end SyncManager + PartMatcher zero-duplicate testing."""
    b = base_url.rstrip("/")
    offset = sorted(EXPECTED_LIVE_SCRAPERS.keys()).index(store_id) * 100
    catalog_by_cat = {
        "cpu": [
            (
                "AMD Ryzen 7 9800X3D Desktop Processor 8 Cores 16 Threads (100-100001084WOF)",
                43100 + offset,
                49999,
                True,
                f"{b}/p/ryzen-7-9800x3d-{store_id}",
                "100-100001084WOF",
                "AMD",
            ),
        ],
        "gpu": [
            (
                "ZOTAC GAMING GeForce RTX 5070 Twin Edge OC 12GB GDDR7 Graphics Card (ZT-B50700E-10P)",
                54500 + offset,
                59999,
                True,
                f"{b}/p/zotac-rtx-5070-twin-edge-{store_id}",
                "ZT-B50700E-10P",
                "Zotac",
            ),
        ],
        "storage": [
            (
                "Samsung 990 PRO 2TB M.2 NVMe Gen4 Internal SSD (MZ-V9P2T0BW)",
                14500 + offset,
                17999,
                True,
                f"{b}/p/samsung-990-pro-2tb-{store_id}",
                "MZ-V9P2T0BW",
                "Samsung",
            ),
        ],
        "ram": [
            (
                "G.Skill Flare X5 32GB (2 x 16GB) DDR5 6000MHz CL30 Desktop Memory",
                9100 + offset,
                11999,
                False,
                f"{b}/p/gskill-flare-x5-32gb-{store_id}",
                "F5-6000J3038F16GX2-FX5",
                "G.Skill",
            ),
        ],
    }
    items = catalog_by_cat.get(category, [])
    nodes = []
    for title, price, mrp, in_stock, url, mpn, brand in items:
        nodes.append(
            {
                "@type": "Product",
                "name": title,
                "url": url,
                "sku": mpn,
                "mpn": mpn,
                "brand": {"@type": "Brand", "name": brand},
                "offers": {
                    "@type": "Offer",
                    "priceCurrency": "INR",
                    "price": str(price),
                    "availability": (
                        "https://schema.org/InStock" if in_stock else "https://schema.org/OutOfStock"
                    ),
                    "priceSpecification": {
                        "@type": "UnitPriceSpecification",
                        "priceType": "https://schema.org/ListPrice",
                        "price": str(mrp),
                    },
                },
            }
        )
    payload = json.dumps({"@context": "https://schema.org", "@graph": nodes})
    return f'<html><head><script type="application/ld+json">{payload}</script></head><body></body></html>'


class TestLiveIndianRetailerScrapers(unittest.TestCase):
    """Comprehensive verification suite for all 6 Indian PC hardware retailer scrapers."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_retailers.db")
        self.db = Database(self.db_path)
        seed_database(self.db)

    def tearDown(self) -> None:
        self.db.close_all()
        self.tmpdir.cleanup()

    def test_all_six_scrapers_strict_pure_stdlib_import_hygiene(self) -> None:
        forbidden = {
            "bs4",
            "requests",
            "lxml",
            "playwright",
            "selenium",
            "httpx",
            "aiohttp",
            "scrapy",
            "curl_cffi",
            "cloudscraper",
            "pyppeteer",
        }
        scrapers_dir = os.path.join(BASE_DIR, "backend", "scrapers")
        for store_id in EXPECTED_LIVE_SCRAPERS:
            path = os.path.join(scrapers_dir, f"{store_id}.py")
            self.assertTrue(os.path.isfile(path), f"Missing scraper file {path}")
            with open(path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
            top_imports = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top_imports.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module:
                        top_imports.add(node.module.split(".")[0])
            self.assertEqual(
                top_imports & forbidden,
                set(),
                f"{store_id}.py imports forbidden external packages: {top_imports & forbidden}",
            )
            non_stdlib = {m for m in top_imports if m not in sys.stdlib_module_names}
            self.assertEqual(
                non_stdlib,
                set(),
                f"{store_id}.py has non-stdlib absolute imports: {non_stdlib}",
            )

    def test_all_six_scrapers_jsonld_extraction(self) -> None:
        for store_id, (scraper_cls, _, base_url) in EXPECTED_LIVE_SCRAPERS.items():
            with self.subTest(store_id=store_id):
                scraper = scraper_cls(rate_limit_rps=0.0)
                fixture = _build_jsonld_fixture(base_url)
                listings = scraper.parse_category_html(fixture, "CPU")

                # Duplicate 9800X3D must collapse cleanly -> 3 distinct listings
                self.assertEqual(len(listings), 3, f"{store_id} expected 3 deduped JSON-LD listings, got {len(listings)}")
                by_title = {item.title: item for item in listings}

                # 1. In-stock sale item with ListPrice MRP, SKU, MPN, canonical URL (utm & fragment stripped)
                item_9800 = next(v for k, v in by_title.items() if "9800X3D" in k)
                self.assertEqual(item_9800.retailer, store_id)
                self.assertEqual(item_9800.category, "cpu")
                self.assertEqual(item_9800.price_inr, 43499.0)
                self.assertEqual(item_9800.mrp_inr, 49999.0)
                self.assertTrue(item_9800.in_stock)
                self.assertEqual(item_9800.sku, "SKU-9800X3D")
                self.assertEqual(item_9800.mpn, "100-100001084WOF")
                self.assertEqual(item_9800.vendor, "AMD")
                self.assertTrue(item_9800.url.startswith(base_url.rstrip("/")))
                self.assertNotIn("utm_", item_9800.url)
                self.assertNotIn("#", item_9800.url)
                self.assertIn("9800x3d", item_9800.image_url)

                # 2. Out-of-stock item with parenthesized MPN extraction
                item_7800 = next(v for k, v in by_title.items() if "7800X3D" in k)
                self.assertFalse(item_7800.in_stock)
                self.assertEqual(item_7800.price_inr, 36999.0)
                self.assertEqual(item_7800.mpn, "100-100000910WOF")
                self.assertNotIn("utm_", item_7800.url)
                self.assertNotIn("#", item_7800.url)

                # 3. AggregateOffer with nested offers picks lowest in-stock price
                item_7600 = next(v for k, v in by_title.items() if "7600" in k)
                self.assertTrue(item_7600.in_stock)
                self.assertEqual(item_7600.price_inr, 17299.0)
                self.assertEqual(item_7600.mpn, "100-100001015BOX")

    def test_all_six_scrapers_html_fallback_bs4_and_pure_stdlib(self) -> None:
        for store_id, (scraper_cls, _, base_url) in EXPECTED_LIVE_SCRAPERS.items():
            html_fixture = RETAILER_HTML_FIXTURES[store_id]
            exp_sale, exp_mrp, exp_oos_price = EXPECTED_HTML_PRICES[store_id]
            mod = SCRAPER_MODULES[store_id]

            modes: List[Tuple[str, bool]] = [("stdlib_no_bs4", False)]
            if scraper_base.HAS_BS4:
                modes.insert(0, ("bs4", True))

            results_by_mode: Dict[str, List[StoreListing]] = {}
            for mode_name, use_bs4 in modes:
                with self.subTest(store_id=store_id, mode=mode_name):
                    with mock.patch.object(scraper_base, "HAS_BS4", use_bs4), mock.patch.object(
                        mod, "HAS_BS4", use_bs4
                    ):
                        scraper = scraper_cls(rate_limit_rps=0.0)
                        listings = scraper.parse_category_html(html_fixture, "cpu")
                        results_by_mode[mode_name] = listings

                        # Duplicate card collapsed -> 2 unique items (in-stock 9800X3D + out-of-stock 7800X3D)
                        self.assertEqual(
                            len(listings),
                            2,
                            f"{store_id} ({mode_name}) expected 2 HTML listings, got {len(listings)}: {listings}",
                        )

                        in_stock_item = next(it for it in listings if "9800X3D" in it.title)
                        oos_item = next(it for it in listings if "7800X3D" in it.title)

                        # Sale price vs MRP, in-stock, canonical URL, SKU/MPN, image, category
                        self.assertEqual(in_stock_item.retailer, store_id)
                        self.assertEqual(in_stock_item.category, "cpu")
                        self.assertEqual(in_stock_item.price_inr, exp_sale)
                        self.assertEqual(in_stock_item.mrp_inr, exp_mrp)
                        self.assertTrue(in_stock_item.in_stock)
                        self.assertTrue(in_stock_item.url.startswith(base_url.rstrip("/")))
                        self.assertNotIn("utm_", in_stock_item.url)
                        self.assertNotIn("#", in_stock_item.url)
                        self.assertTrue(bool(in_stock_item.sku), f"{store_id} ({mode_name}) missing SKU")
                        self.assertEqual(in_stock_item.mpn, "100-100001084WOF")
                        self.assertTrue(in_stock_item.image_url.startswith("http"))

                        # Out-of-stock item
                        self.assertEqual(oos_item.category, "cpu")
                        self.assertEqual(oos_item.price_inr, exp_oos_price)
                        self.assertFalse(oos_item.in_stock)
                        self.assertEqual(oos_item.mpn, "100-100000910WOF")
                        self.assertTrue(oos_item.url.startswith(base_url.rstrip("/")))

            # Ensure BS4 and pure-stdlib fallback produce identical core outputs
            if "bs4" in results_by_mode and "stdlib_no_bs4" in results_by_mode:
                bs4_sig = [
                    (i.title, i.price_inr, i.mrp_inr, i.in_stock, i.url, i.mpn, i.category)
                    for i in results_by_mode["bs4"]
                ]
                std_sig = [
                    (i.title, i.price_inr, i.mrp_inr, i.in_stock, i.url, i.mpn, i.category)
                    for i in results_by_mode["stdlib_no_bs4"]
                ]
                self.assertEqual(bs4_sig, std_sig, f"{store_id} BS4 vs stdlib HTML fallback mismatch")

    def test_all_six_scrapers_malformed_empty_and_cloudflare_html(self) -> None:
        for store_id, (scraper_cls, _, _) in EXPECTED_LIVE_SCRAPERS.items():
            scraper = scraper_cls(rate_limit_rps=0.0)
            for idx, bad_html in enumerate(MALFORMED_HTML_SAMPLES):
                with self.subTest(store_id=store_id, sample=idx):
                    parsed = scraper.parse_category_html(bad_html, "gpu")
                    self.assertEqual(parsed, [], f"{store_id} should return [] for bad/blocked HTML sample #{idx}")

    def test_all_six_scrapers_sync_and_async_category_fault_isolation(self) -> None:
        for store_id, (scraper_cls, _, base_url) in EXPECTED_LIVE_SCRAPERS.items():
            with self.subTest(store_id=store_id):
                cpu_html = RETAILER_HTML_FIXTURES[store_id]

                def mock_sync_fetcher(url: str, headers: dict, timeout: float, _html=cpu_html) -> str:
                    if any(tok in url.lower() for tok in ("graphic", "gpu")):
                        raise HTTPStatusError(403, url, "Cloudflare Forbidden")
                    if "motherboard" in url.lower():
                        return CLOUDFLARE_CHALLENGE_HTML
                    return _html

                async def mock_async_fetcher(url: str, headers: dict, timeout: float, _html=cpu_html) -> str:
                    await asyncio.sleep(0)
                    return mock_sync_fetcher(url, headers, timeout, _html=_html)

                sync_scraper = scraper_cls(rate_limit_rps=0.0, max_retries=0, sync_fetcher=mock_sync_fetcher)
                sync_items = sync_scraper.scrape(categories=["gpu", "motherboard", "cpu"])
                self.assertEqual(len(sync_items), 2)
                self.assertTrue(all(it.category == "cpu" for it in sync_items))

                async_scraper = scraper_cls(rate_limit_rps=0.0, max_retries=0, async_fetcher=mock_async_fetcher)
                async_items = asyncio.run(async_scraper.ascrape(categories=["gpu", "motherboard", "cpu"]))
                self.assertEqual(len(async_items), 2)
                self.assertTrue(all(it.category == "cpu" for it in async_items))

    def test_sync_manager_full_deduplication_across_all_six_retailers(self) -> None:
        # Insert explicit fixture parts that all 6 retailers should deduplicate onto
        for pid, cat, name, brand, specs, price in (
            ("ryzen-7-9800x3d", "cpu", "AMD Ryzen 7 9800X3D", "AMD", {"socket": "AM5", "cores": 8}, 44999.0),
            ("rtx-5070-twin", "gpu", "Zotac Gaming GeForce RTX 5070 Twin Edge 12GB", "Zotac", {"chipset": "RTX 5070", "vram_gb": 12}, 56999.0),
            ("samsung-990pro-2tb", "storage", "Samsung 990 Pro 2TB NVMe Gen4 SSD", "Samsung", {"capacity_gb": 2000, "interface": "NVMe Gen4"}, 15999.0),
            ("ddr5-32g-6000-cl30-gskill", "ram", "G.Skill Flare X5 32GB (2x16GB) DDR5-6000 CL30", "G.Skill", {"ddr_type": "DDR5", "capacity_gb": 32, "speed_mts": 6000, "cl": 30}, 9499.0),
        ):
            self.db.upsert_part_and_offer(
                {
                    "id": pid,
                    "category": cat,
                    "name": name,
                    "brand": brand,
                    "model_key": f"{cat}:{pid}",
                    "specs": specs,
                    "source": "live_sync",
                },
                {
                    "store_id": "elitehubs",
                    "store_name": "EliteHubs",
                    "region": "IN",
                    "price_native": price,
                    "currency": "INR",
                    "in_stock": True,
                    "url": f"https://elitehubs.com/products/{pid}",
                    "sku": f"FIX-{pid}",
                },
            )
        initial_part_count = self.db.count_parts()
        reg = ScraperRegistry()

        # Register subclasses of the real 6 scrapers wired to deterministic mock HTML/JSON-LD fetchers
        for store_id, (scraper_cls, _, base_url) in EXPECTED_LIVE_SCRAPERS.items():
            cat_paths = getattr(scraper_cls, "CATEGORY_PATHS", {})

            def _make_mock_subclass(
                base_cls: Type[BaseScraper], sid: str, burl: str, cpaths: Dict[str, str]
            ) -> Type[BaseScraper]:
                def _fetcher(url: str, headers: dict, timeout: float) -> str:
                    for cat, path in cpaths.items():
                        if path.strip("/") in url:
                            return _make_seeded_sync_jsonld(sid, burl, cat)
                    return "<html></html>"

                class _WiredScraper(base_cls):  # type: ignore[valid-type,misc]
                    rate_limit_rps = 0.0

                    def __init__(self, config=None, **kwargs):
                        kwargs.setdefault("rate_limit_rps", 0.0)
                        kwargs.setdefault("sync_fetcher", _fetcher)
                        super().__init__(config=config, **kwargs)

                _WiredScraper.__name__ = f"_Wired_{base_cls.__name__}"
                return _WiredScraper

            reg.register(_make_mock_subclass(scraper_cls, store_id, base_url, cat_paths))

        mgr = SyncManager(self.db, registry=reg, max_workers=6)
        res = mgr.sync_now(categories=["cpu", "gpu", "storage", "ram"], plugins_only=True)

        self.assertTrue(res["started"])
        self.assertTrue(res["completed"])
        status = res["status"]
        self.assertFalse(status["running"])
        self.assertEqual(status["total_stores"], 6)
        self.assertEqual(status["completed_stores"], 6)
        self.assertEqual(status["imported_offers"], 24)  # 6 stores x 4 seeded categories
        self.assertEqual(status["matched_existing"], 24)
        self.assertEqual(status["new_parts"], 0, f"Unexpected duplicate parts created: {status}")
        self.assertEqual(status["skipped_listings"], 0)
        self.assertEqual(self.db.count_parts(), initial_part_count)

        for sid in EXPECTED_LIVE_SCRAPERS:
            self.assertEqual(status["results"][sid]["status"], "ok")
            self.assertEqual(status["results"][sid]["imported"], 4)

        # Verify all 6 stores' live offers & canonical URLs attached to existing seeded parts
        for part_id, expected_stock in (
            ("ryzen-7-9800x3d", True),
            ("rtx-5070-twin", True),
            ("samsung-990pro-2tb", True),
            ("ddr5-32g-6000-cl30-gskill", False),
        ):
            offers = self.db.get_offers_for_part(part_id, region="IN")
            by_store = {o["store_id"]: o for o in offers}
            for sid, (_, _, burl) in EXPECTED_LIVE_SCRAPERS.items():
                self.assertIn(sid, by_store, f"{part_id} missing offer from {sid}")
                self.assertTrue(by_store[sid]["url"].startswith(burl.rstrip("/")))
                self.assertEqual(bool(by_store[sid]["in_stock"]), expected_stock)

        # Second sync pass remains idempotent (still 0 new parts)
        res2 = mgr.sync_now(categories=["cpu", "gpu", "storage", "ram"], plugins_only=True)
        self.assertEqual(res2["status"]["new_parts"], 0)
        self.assertEqual(res2["status"]["matched_existing"], 24)
        self.assertEqual(self.db.count_parts(), initial_part_count)

    def test_computech_tailwind_cards_bs4_and_stdlib(self) -> None:
        tailwind_html = """<!DOCTYPE html>
        <html><body>
        <div class="grid lg:grid-cols-4 gap-4">
          <div class="group bg-white dark:bg-gray-900 p-3 rounded-2xl relative flex flex-col">
            <a href="/product/amd-ryzen-5-7600/?utm_source=test" class="block">
              <img src="/media/uploads/ryzen-7600.jpg" alt="AMD Ryzen 5 7600" />
            </a>
            <div class="px-1 flex-grow flex flex-col justify-between">
              <a href="/product/amd-ryzen-5-7600/" class="block">
                <h3 class="font-black">AMD Ryzen 5 7600 AM5 Desktop Processor (100-100001015BOX)</h3>
              </a>
              <div class="flex items-baseline gap-1.5 mt-0.5">
                <span class="block text-sm font-black">₹17499</span>
                <span class="block text-xs line-through">₹22999</span>
              </div>
              <div class="mt-2"><span>In Stock</span></div>
            </div>
          </div>
          <div class="group bg-white dark:bg-gray-900 p-3 rounded-2xl relative flex flex-col">
            <a href="/product/amd-ryzen-7-9800x3d/" class="block">
              <h3 class="font-black">AMD Ryzen 7 9800X3D AM5 Processor (100-100001084WOF)</h3>
            </a>
            <div class="flex items-baseline gap-1.5 mt-0.5">
              <span class="block text-sm font-black">₹44999</span>
            </div>
            <div class="mt-2"><span>Out of Stock</span></div>
          </div>
        </div>
        </body></html>
        """
        self.assertEqual(ComputechScraper.CATEGORY_PATHS["cpu"], "/product-category/processor/")
        self.assertEqual(ComputechScraper.CATEGORY_PATHS["gpu"], "/product-category/graphics-card/")
        self.assertEqual(ComputechScraper.CATEGORY_PATHS["ram"], "/product-category/memory-ram/")
        for use_bs4 in (True, False):
            if use_bs4 and not scraper_base.HAS_BS4:
                continue
            with self.subTest(use_bs4=use_bs4):
                with mock.patch.object(scraper_base, "HAS_BS4", use_bs4), mock.patch.object(
                    computech_mod, "HAS_BS4", use_bs4
                ):
                    scraper = ComputechScraper(rate_limit_rps=0.0)
                    items = scraper.parse_category_html(tailwind_html, "cpu")
                    self.assertEqual(len(items), 2)
                    self.assertEqual(items[0].price_inr, 17499.0)
                    self.assertEqual(items[0].mrp_inr, 22999.0)
                    self.assertTrue(items[0].in_stock)
                    self.assertEqual(items[0].url, "https://computechstore.in/product/amd-ryzen-5-7600/")
                    self.assertEqual(items[1].price_inr, 44999.0)
                    self.assertFalse(items[1].in_stock)

    def test_vishal_shopify_429_jitter_and_collection_html_fallbacks(self) -> None:
        from backend.scrapers.adapters import sync_shopify_store

        vishal = self.db.get_store("vishal")
        self.assertIsNotNone(vishal)

        # Case 1: Root /products.json returns 429 without Retry-After -> 3-6s backoff + per-collection JSON fallback
        sleeps: List[float] = []
        seen_urls: List[str] = []

        def root_429_fetcher(url: str):
            seen_urls.append(url)
            if "/products.json?" in url and "/collections/" not in url:
                raise HTTPStatusError(429, url, "Too Many Requests")
            if "/collections/processors/products.json" in url:
                return {
                    "products": [
                        {
                            "title": "AMD Ryzen 7 9800X3D Desktop Processor",
                            "vendor": "AMD",
                            "handle": "amd-ryzen-7-9800x3d",
                            "body_html": "<p>AM5 8-Core CPU</p>",
                            "images": [{"src": "https://vishalperipherals.com/cdn/9800x3d.jpg"}],
                            "variants": [{"price": "43999.00", "compare_at_price": "49999.00", "available": True, "sku": "VP-9800X3D"}],
                        }
                    ]
                }
            return {"products": []}

        res_col = sync_shopify_store(
            self.db,
            vishal,  # type: ignore[arg-type]
            fetcher=root_429_fetcher,
            request_delay=0.0,
            max_retries=1,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(res_col["status"], "ok")
        self.assertEqual(res_col["imported"], 1)
        self.assertTrue(any("/collections/processors/products.json" in u for u in seen_urls))
        self.assertTrue(any(3.0 <= s <= 6.0 for s in sleeps), f"Expected 3-6s initial 429 backoff, got {sleeps}")

        # Case 2: Both root /products.json and collection JSON return 429 -> HTML collection scraping fallback
        html_seen: List[str] = []

        def always_429_json(url: str):
            raise HTTPStatusError(429, url, "Too Many Requests")

        def collection_html_fetcher(url: str) -> str:
            html_seen.append(url)
            if url.endswith("/collections/graphic-cards"):
                return (
                    '<div class="product-card">'
                    '<a href="/products/zotac-rtx-5070-twin-edge">ZOTAC GAMING GeForce RTX 5070 Twin Edge 12GB</a>'
                    '<span class="price">₹55,999</span>'
                    '</div>'
                )
            return "<html><body></body></html>"

        res_html = sync_shopify_store(
            self.db,
            vishal,  # type: ignore[arg-type]
            fetcher=always_429_json,
            html_fetcher=collection_html_fetcher,
            request_delay=0.0,
            max_retries=0,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(res_html["status"], "ok")
        self.assertEqual(res_html["imported"], 1)
        self.assertTrue(any(u.endswith("/collections/graphic-cards") for u in html_seen))

    def test_mdcomputers_retrina_cards_and_opencart_fallbacks(self) -> None:
        retrina_html = """<!DOCTYPE html>
        <html><body>
        <header><div class="product-grid-item"><div class="product-wrapper">
          <h3 class="product-entities-title"><a href="https://mdcomputers.in/product/promo-ram">Klevv 16GB DDR5 Promo</a></h3>
          <span class="price"><span class="ins"><span class="amount">&#8377;4,999</span></span></span>
        </div></div></header>
        <div class="row all-product-wrapper">
          <div class="product-grid-item">
            <div class="product-wrapper">
              <div class="product-element-top">
                <a href="https://mdcomputers.in/product/amd-ryzen-7-5800x3d-desktop-processor-100-100000651pof" class="product-image-link">
                  <img src="https://mdcomputers.in/image/cache/5800x3d.webp" />
                </a>
              </div>
              <h3 class="product-entities-title">
                <a href="https://mdcomputers.in/product/amd-ryzen-7-5800x3d-desktop-processor-100-100000651pof">AMD Ryzen 7 5800X3D Processor (100-100000651POF)</a>
              </h3>
              <span class="price">
                <span class="del"><span class="amount">&#8377;66,000</span></span>
                <span class="ins"><span class="amount">&#8377;36,200</span></span>
                <span class="mr-off">45% off</span>
              </span>
              <button type="button" class="mr-addcart" onclick="cart.add('26371');">Add to Cart</button>
            </div>
          </div>
        </div>
        </body></html>
        """
        self.assertEqual(MDComputersScraper.CATEGORY_PATHS["cpu"], "/catalog/processor")
        self.assertEqual(MDComputersScraper.CATEGORY_PATHS["motherboard"], "/catalog/motherboard")
        for use_bs4 in (True, False):
            if use_bs4 and not scraper_base.HAS_BS4:
                continue
            with self.subTest(use_bs4=use_bs4):
                with mock.patch.object(scraper_base, "HAS_BS4", use_bs4), mock.patch.object(
                    mdcomputers_mod, "HAS_BS4", use_bs4
                ):
                    scraper = MDComputersScraper(rate_limit_rps=0.0)
                    items = scraper.parse_category_html(retrina_html, "cpu")
                    self.assertEqual(len(items), 1)
                    self.assertEqual(items[0].price_inr, 36200.0)
                    self.assertEqual(items[0].mrp_inr, 66000.0)
                    self.assertEqual(items[0].sku, "26371")
                    self.assertTrue(items[0].in_stock)
                    self.assertEqual(
                        items[0].url,
                        "https://mdcomputers.in/product/amd-ryzen-7-5800x3d-desktop-processor-100-100000651pof",
                    )

        # Homepage nav discovery + OpenCart search fallback when primary returns 404
        def nav_fallback_fetcher(url: str, headers: dict, timeout: float) -> str:
            if url.rstrip("/") == "https://mdcomputers.in":
                return '<nav><a href="/catalog/discovered-cpu-cat">Processors</a></nav>'
            if "/catalog/discovered-cpu-cat" in url:
                return retrina_html
            raise HTTPStatusError(404, url, "Not Found")

        fb_scraper = MDComputersScraper(rate_limit_rps=0.0, max_retries=0, sync_fetcher=nav_fallback_fetcher)
        fb_items = fb_scraper.scrape(categories=["cpu"])
        self.assertEqual(len(fb_items), 1)
        self.assertEqual(fb_items[0].price_inr, 36200.0)

    def test_vedant_imunify360_detection_and_opencart_fallbacks(self) -> None:
        imunify_html = "<!DOCTYPE html><html><head><title>One moment, please...</title></head><body></body></html>"
        vedant = VedantScraper(rate_limit_rps=0.0)
        self.assertTrue(vedant._is_blocked_html(imunify_html))
        self.assertEqual(vedant.parse_category_html(imunify_html, "cpu"), [])

        # Homepage discovery + search fallback on 404
        def vedant_fallback_fetcher(url: str, headers: dict, timeout: float) -> str:
            if url.rstrip("/") == "https://www.vedantcomputers.com":
                return '<nav><a href="/index.php?route=product/category&amp;path=59_99">Processors</a></nav>'
            if "path=59_99" in url:
                return RETAILER_HTML_FIXTURES["vedant"]
            raise HTTPStatusError(404, url, "Not Found")

        fb_vedant = VedantScraper(rate_limit_rps=0.0, max_retries=0, sync_fetcher=vedant_fallback_fetcher)
        fb_items = fb_vedant.scrape(categories=["cpu"])
        self.assertEqual(len(fb_items), 2)

    def test_variety_live_category_paths_and_wc_api_fallback(self) -> None:
        self.assertEqual(VarietyInfotechScraper.CATEGORY_PATHS["ram"], "/product-category/memory-ram/")
        self.assertEqual(VarietyInfotechScraper.CATEGORY_PATHS["case"], "/product-category/cabinet-case/")
        self.assertEqual(VarietyInfotechScraper.CATEGORY_PATHS["cooler"], "/product-category/cooling-system/")
        self.assertEqual(VarietyInfotechScraper.LIVE_BASE_URL, "https://varietyinfotech.com")

        # WooCommerce Store API fallback when HTML category pages return 404
        def wc_api_fallback_fetcher(url: str, headers: dict, timeout: float) -> str:
            if "/wp-json/wc/store/v1/products" in url:
                return json.dumps(
                    [
                        {
                            "name": "AMD Ryzen 7 9800X3D Desktop Processor (100-100001084WOF)",
                            "prices": {"price": "4319900", "regular_price": "4999900", "currency_minor_unit": 2},
                            "is_in_stock": True,
                            "permalink": "https://varietyinfotech.com/product/amd-ryzen-7-9800x3d/",
                            "sku": "VI-9800X3D",
                            "images": [{"src": "https://varietyinfotech.com/wp-content/uploads/9800x3d.jpg"}],
                        }
                    ]
                )
            raise HTTPStatusError(404, url, "Not Found")

        scraper = VarietyInfotechScraper(rate_limit_rps=0.0, max_retries=0, sync_fetcher=wc_api_fallback_fetcher)
        items = scraper.scrape(categories=["cpu"])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].price_inr, 43199.0)
        self.assertEqual(items[0].mrp_inr, 49999.0)
        self.assertEqual(items[0].url, "https://varietyinfotech.com/product/amd-ryzen-7-9800x3d/")

    def test_zipapp_pyz_auto_discovery_and_stdlib_execution(self) -> None:
        import build as rigforge_build

        out_pyz = os.path.join(self.tmpdir.name, "rigforge_test.pyz")
        out_bin = os.path.join(self.tmpdir.name, "rigforge_test_bin")
        rigforge_build.build_zipapp(
            rigforge_build.Path(out_pyz),
            rigforge_build.Path(out_bin),
        )
        self.assertTrue(os.path.isfile(out_pyz))

        probe_script = "\n".join(
            [
                "import json, sys, zipimport",
                f"sys.path = [{out_pyz!r}] + [p for p in sys.path if p and 'pc-builder' not in p]",
                "import backend.scrapers as bs",
                "import backend.scrapers.base as base_mod",
                "loader = getattr(bs, '__loader__', None)",
                "assert isinstance(loader, zipimport.zipimporter), f'Not loaded from zipapp: {loader!r}'",
                "reg = bs.ScraperRegistry()",
                "reg.discover()",
                "assert reg.discovery_errors == {}, reg.discovery_errors",
                "active = [c.store_id for c in reg.list_scrapers(include_disabled=False, include_templates=False)]",
                "base_mod.HAS_BS4 = False",
                "parsed_counts = {}",
                "sample = '<script type=\"application/ld+json\">{\"@type\":\"Product\",\"name\":\"AMD Ryzen 7 9800X3D (100-100001084WOF)\",\"offers\":{\"@type\":\"Offer\",\"price\":\"43499\",\"availability\":\"https://schema.org/InStock\"}}</script>'",
                "for cls in reg.list_scrapers():",
                "    s = cls(rate_limit_rps=0.0)",
                "    parsed_counts[cls.store_id] = len(s.parse_category_html(sample, 'cpu'))",
                "print(json.dumps({'active': active, 'parsed_counts': parsed_counts}))",
            ]
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-c", probe_script],
            cwd=self.tmpdir.name,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Zipapp .pyz discovery subprocess failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}",
        )
        data = json.loads(proc.stdout.strip())
        self.assertEqual(data["active"], sorted(EXPECTED_LIVE_SCRAPERS.keys()))
        self.assertEqual(data["parsed_counts"], {sid: 1 for sid in EXPECTED_LIVE_SCRAPERS})


if __name__ == "__main__":
    unittest.main()
