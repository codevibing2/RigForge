"""Comprehensive unit & HTTP integration tests for RigForge PC Building Studio."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any, Dict, List

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app import create_server, resolve_build_parts
from backend.benchmarks import analyze_performance, estimate_part_scores, generate_upgrade_advisor
from backend.compatibility import analyze_compatibility
from backend.db import CATEGORIES, DESKTOP_CATEGORIES, Database, is_valid_product_url
from backend.exports import export_csv, export_markdown, format_currency, generate_dynamic_checklist, optimize_cart
from backend.optimizer import generate_builds, generate_dynamic_presets
from backend.scrapers import (
    HTTPStatusError,
    PartMatcher,
    StoreListing,
    SyncManager,
    import_product_url,
    refresh_fx_rates,
    sync_docyx_dataset,
    sync_html_jsonld_store,
    sync_shopify_store,
    sync_woocommerce_store,
)
from backend.seed_data import seed_database
from backend.spec_parser import infer_missing_specs, is_laptop_title, is_prebuilt_desktop, parse_product


def _insert_part(
    db: Database,
    *,
    part_id: str,
    category: str,
    name: str,
    brand: str,
    specs: Dict[str, Any],
    perf: float,
    work: float,
    tdp: int,
    price_inr: float,
    price_usd: float,
    color: str = "black",
    has_rgb: bool = False,
    sff_friendly: bool = False,
    store_id: str = "elitehubs",
    store_name: str = "EliteHubs",
    slug: str = "",
) -> str:
    part_payload = {
        "id": part_id,
        "category": category,
        "name": name,
        "brand": brand,
        "model_key": f"{category}:{part_id}",
        "specs": specs,
        "perf_score": perf,
        "work_score": work,
        "tdp_watts": tdp,
        "color": color,
        "has_rgb": has_rgb,
        "sff_friendly": sff_friendly,
        "release_year": 2025,
        "used_multiplier": 0.72,
        "source": "live_sync",
    }
    product_slug = slug or part_id
    db.upsert_part_and_offer(
        part_payload,
        {
            "store_id": store_id,
            "store_name": store_name,
            "region": "IN",
            "price_native": price_inr,
            "currency": "INR",
            "mrp_native": round(price_inr * 1.1),
            "price_usd": price_usd,
            "in_stock": True,
            "stock_text": "In Stock",
            "shipping_native": 0.0,
            "url": f"https://elitehubs.com/products/{product_slug}",
            "sku": f"SKU-{part_id.upper()}",
        },
        record_history=True,
    )
    db.upsert_matched_offer(
        part_id,
        {
            "store_id": "newegg",
            "store_name": "Newegg",
            "region": "US",
            "price_native": price_usd,
            "currency": "USD",
            "mrp_native": round(price_usd * 1.1, 2),
            "price_usd": price_usd,
            "in_stock": True,
            "stock_text": "In Stock",
            "shipping_native": 0.0,
            "url": f"https://www.newegg.com/p/{product_slug}",
            "sku": f"US-{part_id.upper()}",
        },
        record_history=True,
    )
    return part_id


def _insert_test_fixtures(db: Database) -> Dict[str, Any]:
    """Explicitly insert deterministic hardware fixtures with valid canonical store URLs."""
    # CPUs
    _insert_part(
        db, part_id="ryzen-7-9800x3d", category="cpu", name="AMD Ryzen 7 9800X3D", brand="AMD",
        specs={"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.2, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "pcie_gen": 5},
        perf=995, work=760, tdp=120, price_inr=44999, price_usd=479, sff_friendly=True,
    )
    _insert_part(
        db, part_id="ryzen-7-7800x3d", category="cpu", name="AMD Ryzen 7 7800X3D", brand="AMD",
        specs={"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.0, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "pcie_gen": 5},
        perf=950, work=680, tdp=120, price_inr=37999, price_usd=389, sff_friendly=True,
    )
    _insert_part(
        db, part_id="ryzen-5-7600x", category="cpu", name="AMD Ryzen 5 7600X", brand="AMD",
        specs={"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.3, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "pcie_gen": 5},
        perf=790, work=585, tdp=105, price_inr=18999, price_usd=199, sff_friendly=True,
    )
    _insert_part(
        db, part_id="ryzen-5-7600", category="cpu", name="AMD Ryzen 5 7600", brand="AMD",
        specs={"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.1, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "pcie_gen": 5},
        perf=770, work=565, tdp=65, price_inr=17499, price_usd=185, sff_friendly=True,
    )
    _insert_part(
        db, part_id="ryzen-5-5600", category="cpu", name="AMD Ryzen 5 5600", brand="AMD",
        specs={"socket": "AM4", "cores": 6, "threads": 12, "boost_ghz": 4.4, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "pcie_gen": 4},
        perf=590, work=420, tdp=65, price_inr=9799, price_usd=109, sff_friendly=True,
    )
    _insert_part(
        db, part_id="i3-12100f", category="cpu", name="Intel Core i3-12100F", brand="Intel",
        specs={"socket": "LGA1700", "cores": 4, "threads": 8, "boost_ghz": 4.3, "tdp_watts": 58, "max_power_w": 89, "ddr_support": ["DDR4", "DDR5"], "igpu": False, "included_cooler": True, "pcie_gen": 5},
        perf=480, work=295, tdp=58, price_inr=6899, price_usd=79, sff_friendly=True,
    )

    # GPUs
    _insert_part(
        db, part_id="rtx-5090-trio", category="gpu", name="MSI GeForce RTX 5090 Gaming Trio OC 32GB", brand="MSI",
        specs={"chipset": "RTX 5090", "vram_gb": 32, "tdp_watts": 575, "transient_spike_w": 900, "length_mm": 359, "slots": 3.5, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "cuda_ai_score": 1000, "rt_score": 1000, "bandwidth_gbps": 1792, "vendor_arch": "nvidia_50"},
        perf=1000, work=1000, tdp=575, price_inr=249999, price_usd=2199, has_rgb=True,
    )
    _insert_part(
        db, part_id="rtx-5080-windforce", category="gpu", name="Gigabyte GeForce RTX 5080 Windforce SFF 16GB", brand="Gigabyte",
        specs={"chipset": "RTX 5080", "vram_gb": 16, "tdp_watts": 360, "transient_spike_w": 580, "length_mm": 304, "slots": 2.5, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "cuda_ai_score": 820, "rt_score": 858, "bandwidth_gbps": 960, "vendor_arch": "nvidia_50"},
        perf=848, work=838, tdp=360, price_inr=104999, price_usd=1049, sff_friendly=True,
    )
    _insert_part(
        db, part_id="rtx-5070-twin", category="gpu", name="Zotac Gaming GeForce RTX 5070 Twin Edge 12GB", brand="Zotac",
        specs={"chipset": "RTX 5070", "vram_gb": 12, "tdp_watts": 250, "transient_spike_w": 400, "length_mm": 241, "slots": 2.0, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "cuda_ai_score": 620, "rt_score": 640, "bandwidth_gbps": 672, "vendor_arch": "nvidia_50"},
        perf=615, work=620, tdp=250, price_inr=56999, price_usd=549, sff_friendly=True,
    )
    _insert_part(
        db, part_id="rtx-4070s-white", category="gpu", name="Gigabyte RTX 4070 Super Aero OC 12GB White", brand="Gigabyte",
        specs={"chipset": "RTX 4070 Super", "vram_gb": 12, "tdp_watts": 220, "transient_spike_w": 360, "length_mm": 300, "slots": 2.5, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "cuda_ai_score": 585, "rt_score": 612, "bandwidth_gbps": 504, "vendor_arch": "nvidia_40"},
        perf=598, work=588, tdp=220, price_inr=57999, price_usd=619, color="white", has_rgb=True,
    )
    _insert_part(
        db, part_id="rx-7600-pulse", category="gpu", name="Sapphire Pulse Radeon RX 7600 8GB", brand="Sapphire",
        specs={"chipset": "RX 7600", "vram_gb": 8, "tdp_watts": 165, "transient_spike_w": 265, "length_mm": 240, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "cuda_ai_score": 225, "rt_score": 255, "bandwidth_gbps": 288, "vendor_arch": "amd_7000"},
        perf=325, work=275, tdp=165, price_inr=22499, price_usd=249, sff_friendly=True,
    )

    # Motherboards
    _insert_part(
        db, part_id="b650-aorus-ice", category="motherboard", name="Gigabyte B650 Aorus Elite AX ICE White", brand="Gigabyte",
        specs={"socket": "AM5", "chipset": "B650", "ddr_type": "DDR5", "form_factor": "ATX", "ram_slots": 4, "m2_slots": 3, "pcie_gen": 4, "wifi": "Wi-Fi 6E", "bios_flashback": True, "vrm_tier": "A"},
        perf=805, work=790, tdp=35, price_inr=21499, price_usd=219, color="white", has_rgb=True,
    )
    _insert_part(
        db, part_id="b650i-aorus-itx", category="motherboard", name="Gigabyte B650I Aorus Ultra Mini-ITX", brand="Gigabyte",
        specs={"socket": "AM5", "chipset": "B650", "ddr_type": "DDR5", "form_factor": "ITX", "ram_slots": 2, "m2_slots": 3, "pcie_gen": 4, "wifi": "Wi-Fi 6E", "bios_flashback": True, "vrm_tier": "A"},
        perf=800, work=780, tdp=35, price_inr=22499, price_usd=229, sff_friendly=True,
    )
    _insert_part(
        db, part_id="b550m-pro-vdh", category="motherboard", name="MSI B550M Pro-VDH WiFi", brand="MSI",
        specs={"socket": "AM4", "chipset": "B550", "ddr_type": "DDR4", "form_factor": "mATX", "ram_slots": 4, "m2_slots": 2, "pcie_gen": 4, "wifi": "Wi-Fi 5", "bios_flashback": True, "vrm_tier": "B"},
        perf=580, work=560, tdp=35, price_inr=9299, price_usd=99,
    )

    # RAM
    _insert_part(
        db, part_id="ddr5-32g-6000-cl30-gskill", category="ram", name="G.Skill Flare X5 32GB (2x16GB) DDR5-6000 CL30", brand="G.Skill",
        specs={"ddr_type": "DDR5", "capacity_gb": 32, "sticks": 2, "speed_mts": 6000, "cl": 30, "height_mm": 33, "expo_xmp": "EXPO"},
        perf=740, work=720, tdp=10, price_inr=9499, price_usd=94, sff_friendly=True,
    )
    _insert_part(
        db, part_id="ddr5-32g-6000-cl30-white", category="ram", name="Corsair Vengeance RGB 32GB (2x16GB) DDR5-6000 CL30 White", brand="Corsair",
        specs={"ddr_type": "DDR5", "capacity_gb": 32, "sticks": 2, "speed_mts": 6000, "cl": 30, "height_mm": 44, "expo_xmp": "EXPO/XMP"},
        perf=745, work=725, tdp=10, price_inr=11499, price_usd=112, color="white", has_rgb=True,
    )
    _insert_part(
        db, part_id="ddr5-64g-6000-cl30", category="ram", name="G.Skill Trident Z5 Neo RGB 64GB (2x32GB) DDR5-6000 CL30", brand="G.Skill",
        specs={"ddr_type": "DDR5", "capacity_gb": 64, "sticks": 2, "speed_mts": 6000, "cl": 30, "height_mm": 44, "expo_xmp": "EXPO"},
        perf=890, work=940, tdp=10, price_inr=19499, price_usd=199, has_rgb=True,
    )
    _insert_part(
        db, part_id="ddr4-16g-3200-lpx", category="ram", name="Corsair Vengeance LPX 16GB (2x8GB) DDR4-3200 CL16", brand="Corsair",
        specs={"ddr_type": "DDR4", "capacity_gb": 16, "sticks": 2, "speed_mts": 3200, "cl": 16, "height_mm": 31, "expo_xmp": "XMP"},
        perf=420, work=390, tdp=10, price_inr=2999, price_usd=34, sff_friendly=True,
    )

    # Storage
    _insert_part(
        db, part_id="samsung-990pro-2tb", category="storage", name="Samsung 990 Pro 2TB NVMe Gen4 SSD", brand="Samsung",
        specs={"capacity_gb": 2000, "interface": "NVMe Gen4", "form_factor": "M.2 2280", "read_mb_s": 7450, "dram_cache": True},
        perf=920, work=945, tdp=6, price_inr=15999, price_usd=169, sff_friendly=True,
    )
    _insert_part(
        db, part_id="kingston-nv3-1tb", category="storage", name="Kingston NV3 1TB NVMe Gen4 SSD", brand="Kingston",
        specs={"capacity_gb": 1000, "interface": "NVMe Gen4", "form_factor": "M.2 2280", "read_mb_s": 6000, "dram_cache": False},
        perf=690, work=665, tdp=6, price_inr=4799, price_usd=54, sff_friendly=True,
    )

    # PSUs
    _insert_part(
        db, part_id="corsair-rm1000x-31", category="psu", name="Corsair RM1000x 1000W 80+ Gold ATX 3.1", brand="Corsair",
        specs={"wattage": 1000, "efficiency": "80+ Gold", "modularity": "Full", "atx_version": "3.1", "has_12vhpwr": True, "form_factor": "ATX", "tier": "S"},
        perf=910, work=910, tdp=0, price_inr=16999, price_usd=179,
    )
    _insert_part(
        db, part_id="msi-a850gl-white", category="psu", name="MSI MAG A850GL PCIE5 850W 80+ Gold ATX 3.0 White", brand="MSI",
        specs={"wattage": 850, "efficiency": "80+ Gold", "modularity": "Full", "atx_version": "3.0", "has_12vhpwr": True, "form_factor": "ATX", "tier": "A"},
        perf=815, work=815, tdp=0, price_inr=9999, price_usd=114, color="white",
    )
    _insert_part(
        db, part_id="corsair-sf750-31", category="psu", name="Corsair SF750 750W 80+ Platinum SFX ATX 3.1", brand="Corsair",
        specs={"wattage": 750, "efficiency": "80+ Platinum", "modularity": "Full", "atx_version": "3.1", "has_12vhpwr": True, "form_factor": "SFX", "tier": "S"},
        perf=860, work=860, tdp=0, price_inr=15999, price_usd=179, sff_friendly=True,
    )
    _insert_part(
        db, part_id="msi-a650bn", category="psu", name="MSI MAG A650BN 650W 80+ Bronze", brand="MSI",
        specs={"wattage": 650, "efficiency": "80+ Bronze", "modularity": "Non", "atx_version": "2.x", "has_12vhpwr": False, "form_factor": "ATX", "tier": "B"},
        perf=540, work=540, tdp=0, price_inr=4499, price_usd=54,
    )
    _insert_part(
        db, part_id="msi-a550bn", category="psu", name="MSI MAG A550BN 550W 80+ Bronze", brand="MSI",
        specs={"wattage": 550, "efficiency": "80+ Bronze", "modularity": "Non", "atx_version": "2.x", "has_12vhpwr": False, "form_factor": "ATX", "tier": "C"},
        perf=450, work=450, tdp=0, price_inr=3699, price_usd=44,
    )

    # Cases
    _insert_part(
        db, part_id="nzxt-h6-flow-white", category="case", name="NZXT H6 Flow RGB White", brand="NZXT",
        specs={"form_factors": ["ATX", "mATX", "ITX"], "max_gpu_mm": 365, "max_cooler_mm": 163, "rad_support": ["360", "280", "240"], "psu_form_factor": "ATX", "airflow_score": 9, "included_fans": 3, "panel_type": "Panoramic Glass"},
        perf=897, work=765, tdp=0, price_inr=11999, price_usd=129, color="white", has_rgb=True,
    )
    _insert_part(
        db, part_id="lianli-lancool-216", category="case", name="Lian Li Lancool 216 RX ARGB Black", brand="Lian Li",
        specs={"form_factors": ["E-ATX", "ATX", "mATX", "ITX"], "max_gpu_mm": 392, "max_cooler_mm": 180, "rad_support": ["360", "280", "240"], "psu_form_factor": "ATX", "airflow_score": 10, "included_fans": 3, "panel_type": "Mesh / Glass"},
        perf=985, work=850, tdp=0, price_inr=8499, price_usd=99, has_rgb=True,
    )
    _insert_part(
        db, part_id="deepcool-ch160-white", category="case", name="DeepCool CH160 Mini-ITX White", brand="DeepCool",
        specs={"form_factors": ["ITX"], "max_gpu_mm": 305, "max_cooler_mm": 172, "rad_support": ["240"], "psu_form_factor": "SFX", "airflow_score": 8, "included_fans": 0, "panel_type": "Mesh / Glass"},
        perf=739, work=680, tdp=0, price_inr=5999, price_usd=69, color="white", sff_friendly=True,
    )

    # Coolers
    _insert_part(
        db, part_id="arctic-lf3-360", category="cooler", name="Arctic Liquid Freezer III 360 AIO", brand="Arctic",
        specs={"type": "AIO", "rad_size_mm": 360, "height_mm": 68, "ram_clearance_mm": 99, "tdp_capacity_w": 320, "sockets": ["AM5", "AM4", "LGA1851", "LGA1700"], "noise_dba": 29},
        perf=950, work=950, tdp=8, price_inr=10499, price_usd=105,
    )
    _insert_part(
        db, part_id="thermalright-pa120-white", category="cooler", name="Thermalright Peerless Assassin 120 SE White", brand="Thermalright",
        specs={"type": "Air", "rad_size_mm": 0, "height_mm": 155, "ram_clearance_mm": 45, "tdp_capacity_w": 240, "sockets": ["AM5", "AM4", "LGA1851", "LGA1700"], "noise_dba": 28},
        perf=820, work=820, tdp=4, price_inr=3699, price_usd=36, color="white",
    )
    _insert_part(
        db, part_id="deepcool-ag400", category="cooler", name="DeepCool AG400 Air Cooler", brand="DeepCool",
        specs={"type": "Air", "rad_size_mm": 0, "height_mm": 150, "ram_clearance_mm": 45, "tdp_capacity_w": 220, "sockets": ["AM5", "AM4", "LGA1851", "LGA1700"], "noise_dba": 31},
        perf=640, work=640, tdp=4, price_inr=1999, price_usd=24, sff_friendly=True,
    )

    # Save 2 fixture builds for API / comparison tests
    b1 = db.save_build({
        "id": "fixture-white-1440p",
        "name": "Fixture 1440p All-White Studio",
        "region": "IN",
        "budget_native": 150000,
        "use_case": "1440p_gaming",
        "parts": {
            "cpu": {"part_id": "ryzen-5-7600x"},
            "gpu": {"part_id": "rtx-4070s-white"},
            "motherboard": {"part_id": "b650-aorus-ice"},
            "ram": {"part_id": "ddr5-32g-6000-cl30-white"},
            "storage": {"part_id": "samsung-990pro-2tb"},
            "psu": {"part_id": "msi-a850gl-white"},
            "case": {"part_id": "nzxt-h6-flow-white"},
            "cooler": {"part_id": "thermalright-pa120-white"},
        },
    })
    b2 = db.save_build({
        "id": "fixture-esports-1080p",
        "name": "Fixture 1080p Esports Value",
        "region": "IN",
        "budget_native": 75000,
        "use_case": "1080p_esports",
        "parts": {
            "cpu": {"part_id": "ryzen-5-5600"},
            "gpu": {"part_id": "rx-7600-pulse"},
            "motherboard": {"part_id": "b550m-pro-vdh"},
            "ram": {"part_id": "ddr4-16g-3200-lpx"},
            "storage": {"part_id": "kingston-nv3-1tb"},
            "psu": {"part_id": "msi-a650bn"},
            "case": {"part_id": "lianli-lancool-216"},
            "cooler": {"part_id": "deepcool-ag400"},
        },
    })
    return {"white_build": b1, "esports_build": b2}


class TestRigForgeBackend(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.db = Database(self.db_path)
        seed_database(self.db)

    def tearDown(self) -> None:
        self.db.close_all()
        self.tmpdir.cleanup()

    def test_fresh_db_has_zero_synthetic_parts_and_cleans_dead_listings(self) -> None:
        # 1. Freshly seeded DB must have 0 synthetic parts, 0 offers, 0 showcase builds, and valid stores + FX rates
        self.assertEqual(self.db.count_parts(), 0)
        self.assertEqual(len(self.db.list_builds()), 0)
        self.assertGreaterEqual(len(self.db.list_stores()), 15)
        self.assertGreater(self.db.get_fx_rates()["INR"], 50.0)

        # 2. URL validation rejects empty, root-only, non-http, and search-only placeholder URLs
        for bad_url in (
            "",
            "javascript:void(0)",
            "https://elitehubs.com/",
            "https://elitehubs.com",
            "https://elitehubs.com/search?q=ryzen+7",
            "https://www.amazon.in/s?k=rtx+5070",
            "https://mdcomputers.in/index.php?route=product/search&search=ssd",
            "https://pcpartpicker.com/search/?q=ryzen",
        ):
            self.assertFalse(is_valid_product_url(bad_url), f"Expected invalid URL: {bad_url}")

        for good_url in (
            "https://elitehubs.com/products/amd-ryzen-7-9800x3d",
            "https://computechstore.in/product/amd-ryzen-5-7600/",
            "https://www.primeabgb.com/online-price-reviews-india/amd-ryzen-7-9800x3d/",
        ):
            self.assertTrue(is_valid_product_url(good_url), f"Expected valid URL: {good_url}")

        # 3. Insert 3 parts directly via SQL: one valid live part, one orphaned synthetic part with dead offers,
        #    and one saved-build part whose only offer is a dead search URL
        conn = self.db.connect()
        now = "2026-12-21T10:00:00+00:00"
        for pid, name in (
            ("live-part", "AMD Ryzen 7 9800X3D"),
            ("orphan-synthetic", "Fake Synthetic CPU"),
            ("saved-build-part", "Saved Build Orphan CPU"),
        ):
            conn.execute(
                """
                INSERT INTO parts (id, category, name, brand, model_key, specs_json, source, created_at, updated_at)
                VALUES (?, 'cpu', ?, 'AMD', ?, '{}', 'curated', ?, ?)
                """,
                (pid, name, f"cpu:{pid}", now, now),
            )
        # Valid live offer
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, url, last_checked)
            VALUES ('live-part', 'elitehubs', 'EliteHubs', 'IN', 44999, 'INR', 525, 'https://elitehubs.com/products/ryzen-9800x3d', ?)
            """,
            (now,),
        )
        # Dead offers on orphan-synthetic: search URL, zero price, missing last_checked
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, url, last_checked)
            VALUES ('orphan-synthetic', 'elitehubs', 'EliteHubs', 'IN', 19999, 'INR', 230, 'https://elitehubs.com/search?q=fake', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, url, last_checked)
            VALUES ('orphan-synthetic', 'vishal', 'Vishal', 'IN', 0, 'INR', 0, 'https://vishalperipherals.com/products/fake', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, url, last_checked)
            VALUES ('orphan-synthetic', 'primeabgb', 'PrimeABGB', 'IN', 19999, 'INR', 230, 'https://www.primeabgb.com/product/fake', '')
            """,
        )
        # Dead offer on saved-build-part (referenced by a saved build!)
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, url, last_checked)
            VALUES ('saved-build-part', 'amazon_in', 'Amazon India', 'IN', 25000, 'INR', 290, 'https://www.amazon.in/s?k=saved', ?)
            """,
            (now,),
        )
        conn.commit()
        self.db.save_build({
            "id": "user-saved-build",
            "name": "User Saved Build",
            "parts": {"cpu": {"part_id": "saved-build-part"}},
        })

        # Re-run init_schema() startup cleanup
        self.db.init_schema()

        # live-part survives with its valid offer; orphan-synthetic is purged; saved-build-part is preserved with 0 offers
        self.assertIsNotNone(self.db.get_part("live-part"))
        self.assertEqual(len(self.db.get_offers_for_part("live-part")), 1)
        self.assertIsNone(self.db.get_part("orphan-synthetic"))
        self.assertIsNotNone(self.db.get_part("saved-build-part"))
        self.assertEqual(len(self.db.get_offers_for_part("saved-build-part")), 0)

        # Saved build part resolves cleanly as "No live listing"
        _, resolved_items, _ = resolve_build_parts(self.db, {"cpu": {"part_id": "saved-build-part"}}, "IN", "INR")
        self.assertEqual(len(resolved_items), 1)
        self.assertEqual(resolved_items[0]["selected_store_name"], "No live listing")

        # 4. upsert_matched_offer and SyncManager.ingest_listings strictly skip URL-less / zero-price offers
        skipped_res = self.db.upsert_matched_offer(
            "live-part",
            {
                "store_id": "bad_store",
                "store_name": "Bad Store",
                "region": "IN",
                "price_native": 40000,
                "currency": "INR",
                "url": "",
            },
        )
        self.assertIsNone(skipped_res)
        skipped_zero = self.db.upsert_matched_offer(
            "live-part",
            {
                "store_id": "bad_store",
                "store_name": "Bad Store",
                "region": "IN",
                "price_native": 0,
                "currency": "INR",
                "url": "https://elitehubs.com/products/ryzen-9800x3d",
            },
        )
        self.assertIsNone(skipped_zero)
        self.assertEqual(len(self.db.get_offers_for_part("live-part")), 1)

        sync_mgr = SyncManager(self.db)
        ingest_res = sync_mgr.ingest_listings(
            "bad_store",
            "Bad Store",
            [
                StoreListing("bad_store", "AMD Ryzen 7 9800X3D Processor", 44000, True, "", category="cpu"),
                StoreListing("bad_store", "AMD Ryzen 7 9800X3D Processor", 44000, True, "https://bad.in/search?q=9800x3d", category="cpu"),
                StoreListing("bad_store", "AMD Ryzen 7 9800X3D Processor", 0, True, "https://bad.in/products/9800x3d", category="cpu"),
            ],
        )
        self.assertEqual(ingest_res["imported"], 0)
        self.assertEqual(ingest_res["skipped"], 3)

    def test_spec_parser_and_deduplication(self) -> None:
        p1 = parse_product("AMD Ryzen 7 7800X3D Desktop Processor 8 Cores 16 Threads", category_hint="processor")
        p2 = parse_product("AMD Ryzen 7 7800X3D Gaming CPU AM5 Unlocked", category_hint="cpu")
        self.assertIsNotNone(p1)
        self.assertIsNotNone(p2)
        self.assertEqual(p1["model_key"], p2["model_key"])
        self.assertEqual(p1["specs"]["socket"], "AM5")
        self.assertEqual(p1["specs"]["cores"], 8)

        gpu = parse_product("Gigabyte GeForce RTX 5070 Ti Eagle OC ICE 16GB White", vendor="Gigabyte")
        self.assertEqual(gpu["category"], "gpu")
        self.assertEqual(gpu["color"], "white")
        self.assertEqual(gpu["specs"]["vram_gb"], 16)
        self.assertEqual(gpu["specs"]["power_connector"], "12V-2x6")

        mobo = parse_product("ASRock B650M Pro RS WiFi DDR5 Micro ATX Motherboard")
        self.assertEqual(mobo["category"], "motherboard")
        self.assertEqual(mobo["specs"]["socket"], "AM5")
        self.assertEqual(mobo["specs"]["ddr_type"], "DDR5")
        self.assertEqual(mobo["specs"]["form_factor"], "mATX")

        ram = parse_product("Corsair Vengeance RGB 32GB (2x16GB) DDR5-6000 CL30 White")
        self.assertEqual(ram["category"], "ram")
        self.assertEqual(ram["specs"]["capacity_gb"], 32)
        self.assertEqual(ram["specs"]["speed_mts"], 6000)
        self.assertEqual(ram["specs"]["cl"], 30)
        self.assertTrue(ram["has_rgb"])

        # Blacklist filtering
        self.assertIsNone(parse_product("Thermal Grizzly Kryonaut Thermal Paste 1g"))
        self.assertIsNone(parse_product("Custom Gaming PC Prebuilt RTX 4060"))
        self.assertIsNone(parse_product("RGB Sleeved PSU Extension Cable Kit"))

    def test_compatibility_engine_errors_and_warnings(self) -> None:
        fixtures = _insert_test_fixtures(self.db)
        parts = self.db.get_parts_map([
            "ryzen-7-7800x3d",
            "b550m-pro-vdh",       # AM4 mismatch!
            "ddr4-16g-3200-lpx",   # DDR4 mismatch!
            "rtx-5090-trio",       # 359mm GPU!
            "deepcool-ch160-white",# 305mm max GPU, SFX-only PSU, ITX-only mobo, 240 rad only
            "msi-a550bn",          # 550W ATX PSU (too small + wrong form factor!)
            "arctic-lf3-360",      # 360mm AIO (doesn't fit 240mm case!)
        ])
        comp = analyze_compatibility({
            "cpu": parts["ryzen-7-7800x3d"],
            "motherboard": parts["b550m-pro-vdh"],
            "ram": parts["ddr4-16g-3200-lpx"],
            "gpu": parts["rtx-5090-trio"],
            "case": parts["deepcool-ch160-white"],
            "psu": parts["msi-a550bn"],
            "cooler": parts["arctic-lf3-360"],
        })
        self.assertEqual(comp["status"], "error")
        self.assertGreaterEqual(comp["error_count"], 5)
        titles = " | ".join(i["title"] for i in comp["issues"])
        self.assertIn("Socket Mismatch", titles)
        self.assertIn("CPU Does Not Support DDR4", titles)
        self.assertIn("GPU Too Long", titles)
        self.assertIn("Radiator Not Supported", titles)
        self.assertIn("PSU", titles)

        # Also explicitly test Motherboard <-> RAM DDR5 vs DDR4 mismatch
        ddr5_map = self.db.get_parts_map(["ddr5-32g-6000-cl30-gskill"])
        ddr_comp = analyze_compatibility({
            "motherboard": parts["b550m-pro-vdh"],
            "ram": ddr5_map["ddr5-32g-6000-cl30-gskill"],
        })
        self.assertIn("RAM Type Mismatch", " | ".join(i["title"] for i in ddr_comp["issues"]))

        # Valid white build should pass with 0 errors
        b = fixtures["white_build"]
        pids = [v["part_id"] for v in b["parts"].values()]
        pmap = self.db.get_parts_map(pids)
        resolved = {sl: pmap[v["part_id"]] for sl, v in b["parts"].items()}
        ok_comp = analyze_compatibility(resolved)
        self.assertEqual(ok_comp["error_count"], 0)
        self.assertEqual(ok_comp["aesthetics"]["dominant_theme"], "All-White Studio")

    def test_benchmarks_bottleneck_and_ai_matrix(self) -> None:
        fixtures = _insert_test_fixtures(self.db)
        pmap = self.db.get_parts_map(["i3-12100f", "rtx-5090-trio", "ddr5-32g-6000-cl30-gskill"])
        perf_1080 = analyze_performance(
            {"cpu": pmap["i3-12100f"], "gpu": pmap["rtx-5090-trio"], "ram": pmap["ddr5-32g-6000-cl30-gskill"]},
            total_cost_display=260000,
            resolution="1080p",
        )
        self.assertEqual(perf_1080["bottleneck"]["side"], "cpu")
        self.assertEqual(len(perf_1080["games"]), 10)
        # RTX 5090 (32GB VRAM) should fit 32B Q4 in VRAM
        llm_32b = next(x for x in perf_1080["llm_matrix"] if "32B" in x["model"])
        self.assertEqual(llm_32b["status"], "ok")

        # Upscaling + FrameGen boosts FPS
        perf_fg = analyze_performance(
            {"cpu": pmap["i3-12100f"], "gpu": pmap["rtx-5090-trio"], "ram": pmap["ddr5-32g-6000-cl30-gskill"]},
            resolution="4K",
            upscaling="quality",
            frame_gen=True,
        )
        perf_native = analyze_performance(
            {"cpu": pmap["i3-12100f"], "gpu": pmap["rtx-5090-trio"], "ram": pmap["ddr5-32g-6000-cl30-gskill"]},
            resolution="4K",
        )
        self.assertGreater(perf_fg["avg_fps"]["active"], perf_native["avg_fps"]["active"])

        # Upgrade advisor
        b = fixtures["esports_build"]
        b_map = self.db.get_parts_map([v["part_id"] for v in b["parts"].values()])
        res_dict = {sl: b_map[v["part_id"]] for sl, v in b["parts"].items()}
        upgrades = generate_upgrade_advisor(res_dict, analyze_compatibility(res_dict), perf_native, self.db, "IN", "INR")
        self.assertGreaterEqual(len(upgrades), 1)

    def test_autobuilder_multiple_budgets_and_constraints(self) -> None:
        _insert_test_fixtures(self.db)
        scenarios = [
            (75000, "IN", "INR", "budget_entry", {}),
            (150000, "IN", "INR", "1440p_gaming", {"aesthetic": "white"}),
            (260000, "IN", "INR", "ai_llm", {"gpu_brand": "NVIDIA"}),
            (1600, "US", "USD", "sff_itx", {}),
            (1300, "US", "USD", "1080p_esports", {"locked_parts": {"cpu": "ryzen-5-7600"}}),
        ]
        for budget, region, currency, use_case, constraints in scenarios:
            res = generate_builds(self.db, budget, region, currency, use_case, {}, constraints)
            self.assertEqual(len(res["variants"]), 3)
            for v in res["variants"]:
                self.assertEqual(
                    v["compatibility"]["error_count"],
                    0,
                    f"Compatibility errors for {budget} {currency} {use_case} {v['variant']}: {v['compatibility']['issues']}",
                )
                for req_slot in ("cpu", "gpu", "motherboard", "ram", "storage", "psu", "case"):
                    self.assertIn(req_slot, v["resolved_parts"])
                if constraints.get("locked_parts", {}).get("cpu"):
                    self.assertEqual(v["resolved_parts"]["cpu"]["id"], constraints["locked_parts"]["cpu"])

    def test_scrapers_mocked_adapters_and_shopify_429_backoff(self) -> None:
        # Shopify JSON with limit=100, 1.8s pacing, and 429 Retry-After backoff
        el_store = self.db.get_store("elitehubs")
        seen_urls: List[str] = []
        sleeps: List[float] = []
        attempts = {"count": 0}

        def shopify_flaky_fetcher(url: str):
            seen_urls.append(url)
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise HTTPStatusError(429, url, "Too Many Requests", retry_after="2")
            return {
                "products": [
                    {
                        "title": "AMD Ryzen 7 9800X3D Processor",
                        "vendor": "AMD",
                        "handle": "amd-ryzen-7-9800x3d",
                        "body_html": "<p>8 Core AM5</p>",
                        "images": [{"src": "https://cdn.example.com/cpu.png"}],
                        "variants": [{"price": "43999.00", "compare_at_price": "49999.00", "available": True, "sku": "R7-9800"}],
                    }
                ]
            }

        shopify_res = sync_shopify_store(
            self.db,
            el_store,
            fetcher=shopify_flaky_fetcher,
            request_delay=1.8,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(shopify_res["status"], "ok")
        self.assertGreaterEqual(shopify_res["imported"], 1)
        self.assertTrue(all("limit=100" in u for u in seen_urls))
        self.assertIn(2.0, sleeps)  # Retry-After backoff honored
        self.assertIn(1.8, sleeps)  # 1.8s inter-request delay honored

        # WooCommerce Store API
        wc_store = self.db.get_store("primeabgb")
        wc_res = sync_woocommerce_store(
            self.db,
            wc_store,
            fetcher=lambda url: [
                {
                    "name": "Sapphire Pulse RX 9070 XT 16GB Graphics Card",
                    "prices": {"price": "5899900", "regular_price": "6500000", "currency_minor_unit": 2},
                    "is_in_stock": True,
                    "permalink": "https://www.primeabgb.com/product/rx-9070-xt",
                    "sku": "RX9070XT",
                    "categories": [{"slug": "graphics-card"}],
                    "images": [],
                }
            ] if "page=1" in url else [],
        )
        self.assertEqual(wc_res["status"], "ok")
        self.assertEqual(wc_res["imported"], 1)

        # HTML JSON-LD
        ld_store = self.db.get_store("mdcomputers")
        sample_html = '''
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Product","name":"G.Skill Flare X5 32GB (2x16GB) DDR5-6000 CL30",
         "url":"https://mdcomputers.in/gskill-flare-x5-32gb.html",
         "brand":{"name":"G.Skill"},"offers":{"price":"9299","priceCurrency":"INR","availability":"https://schema.org/InStock"}}
        </script>
        '''
        ld_res = sync_html_jsonld_store(self.db, ld_store, fetcher=lambda url: sample_html)
        self.assertEqual(ld_res["status"], "ok")
        self.assertGreaterEqual(ld_res["imported"], 1)

        # docyx dataset emits search-only placeholder URLs -> strictly rejected (0 imported)
        ds_store = self.db.get_store("docyx_us")
        ds_res = sync_docyx_dataset(
            self.db,
            ds_store,
            fetcher=lambda url: [
                {"name": "AMD Ryzen 5 7600X", "price": 195.0, "core_count": 6, "tdp": 105}
            ] if "cpu.json" in url else [],
        )
        self.assertEqual(ds_res["imported"], 0)

        # Universal URL importer
        imp = import_product_url(
            self.db,
            "https://example-pc-store.in/product/rtx-5070",
            region="IN",
            save_to_db=True,
            fetcher=lambda url: '<meta property="og:title" content="Zotac GeForce RTX 5070 Twin Edge 12GB"/><span>₹55,499</span>',
        )
        self.assertTrue(imp["saved"])
        self.assertEqual(imp["offer"]["price_native"], 55499.0)

        # Live FX refresher
        fx_res = refresh_fx_rates(self.db, fetcher=lambda url: {"rates": {"INR": 86.2, "GBP": 0.78, "EUR": 0.91}})
        self.assertEqual(fx_res["status"], "ok")
        self.assertAlmostEqual(self.db.get_fx_rates()["INR"], 86.2, places=2)

    def test_exports_currency_and_checklist(self) -> None:
        _insert_test_fixtures(self.db)
        self.assertEqual(format_currency(124999, "INR"), "₹1,24,999")
        self.assertEqual(format_currency(1499.5, "USD"), "$1,499.50")

        pmap = self.db.get_parts_map(["ryzen-7-9800x3d", "rtx-5080-windforce", "arctic-lf3-360", "ddr5-64g-6000-cl30"])
        checklist = generate_dynamic_checklist(
            {"cpu": pmap["ryzen-7-9800x3d"], "gpu": pmap["rtx-5080-windforce"], "cooler": pmap["arctic-lf3-360"], "ram": pmap["ddr5-64g-6000-cl30"]},
            analyze_compatibility({"cpu": pmap["ryzen-7-9800x3d"], "gpu": pmap["rtx-5080-windforce"]}),
        )
        flat = " ".join(it["text"] for g in checklist for it in g["items"])
        self.assertIn("EXPO", flat)
        self.assertIn("12V-2x6", flat)
        self.assertIn("AIO_PUMP", flat)

        resolved_items = [
            {
                "slot": "cpu",
                "part": pmap["ryzen-7-9800x3d"],
                "effective_price": 44999,
                "selected_store_id": "elitehubs",
                "selected_store_name": "EliteHubs",
                "shipping_display": 0,
                "in_stock": True,
                "url": "https://elitehubs.com/products/ryzen-7-9800x3d",
            }
        ]
        cart = optimize_cart(resolved_items, self.db, "IN", "INR", tax_pct=0, combo_discount_pct=5)
        self.assertAlmostEqual(cart["split"]["discount"], 2249.95, places=1)
        md = export_markdown("Test Rig", resolved_items, {"compatibility": {"status": "ok", "error_count": 0, "warning_count": 0, "power": {}}, "performance": {"avg_fps": {}}, "cart": cart}, "INR")
        self.assertIn("### Test Rig", md)
        csv_text = export_csv(resolved_items, "INR")
        self.assertIn("AMD Ryzen 7 9800X3D", csv_text)

    def test_http_api_and_static_serving(self) -> None:
        _insert_test_fixtures(self.db)
        server, srv_db, _ = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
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
            # Static SPA files
            for asset in ("/", "/css/styles.css", "/js/api.js", "/js/app.js", "/js/builder.js", "/js/autobuilder.js", "/js/catalog.js", "/js/analytics.js", "/js/compare_tools.js"):
                with urllib.request.urlopen(f"{base}{asset}", timeout=5) as resp:
                    self.assertEqual(resp.status, 200, f"Asset failed: {asset}")

            # Bootstrap
            st, boot = req_json("/api/bootstrap")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(boot["total_parts"], 25)
            self.assertEqual(len(boot["builds"]), 2)

            # Parts listing & detail
            st, parts_res = req_json("/api/parts?category=gpu&region=IN&sort=cost_per_fps")
            self.assertEqual(st, 200)
            first_id = parts_res["items"][0]["id"]
            st, detail = req_json(f"/api/parts/{first_id}?region=IN")
            self.assertEqual(st, 200)
            self.assertEqual(detail["part"]["id"], first_id)

            # Analyze
            starter = boot["builds"][0]
            st, an = req_json("/api/analyze", "POST", {"parts": starter["parts"], "region": "IN", "currency": "INR", "resolution": "1440p"})
            self.assertEqual(st, 200)
            self.assertIn("compatibility", an)
            self.assertIn("performance", an)
            self.assertIn("cart", an)

            # Autobuild
            st, ab = req_json("/api/autobuild", "POST", {"budget": 150000, "region": "IN", "currency": "INR", "use_case": "1440p_gaming"})
            self.assertEqual(st, 200)
            self.assertEqual(len(ab["variants"]), 3)

            # Dynamic Presets endpoint
            st, pr = req_json("/api/presets?region=IN&currency=INR")
            self.assertEqual(st, 200)
            self.assertTrue(pr["available"])
            self.assertGreaterEqual(len(pr["presets"]), 1)

            # Laptops endpoint
            st, lap_res = req_json("/api/parts?category=laptop&region=IN")
            self.assertEqual(st, 200)
            self.assertEqual(lap_res["total"], 0)

            # Builds CRUD
            st, created = req_json("/api/builds", "POST", {"name": "API Test Build", "region": "IN", "budget_native": 95000, "parts": starter["parts"]})
            self.assertEqual(st, 201)
            bid = created["id"]
            st, updated = req_json(f"/api/builds/{bid}", "PUT", {"name": "API Test Build Updated", "region": "IN", "budget_native": 98000, "parts": starter["parts"]})
            self.assertEqual(updated["name"], "API Test Build Updated")

            # Compare
            st, cmp_res = req_json("/api/compare", "POST", {"build_ids": [boot["builds"][0]["id"], boot["builds"][1]["id"]], "region": "IN", "currency": "INR"})
            self.assertEqual(st, 200)
            self.assertEqual(len(cmp_res["compared"]), 2)

            # Export
            st, exp_res = req_json("/api/export", "POST", {"format": "markdown", "name": "Test", "parts": starter["parts"], "region": "IN", "currency": "INR"})
            self.assertEqual(st, 200)
            self.assertIn("| **CPU** |", exp_res["content"])

            # Alerts CRUD
            st, al = req_json("/api/alerts", "POST", {"part_id": first_id, "region": "IN", "target_price": 15000, "currency": "INR"})
            self.assertEqual(st, 201)
            aid = al["alert"]["id"]
            st, _ = req_json(f"/api/alerts/{aid}", "DELETE")
            self.assertEqual(st, 200)

            # Cleanup build
            st, _ = req_json(f"/api/builds/{bid}", "DELETE")
            self.assertEqual(st, 200)
        finally:
            server.shutdown()
            server.server_close()
            srv_db.close_all()

    def test_http_concurrency_cors_health_and_error_handling(self) -> None:
        _insert_test_fixtures(self.db)
        server, srv_db, _ = create_server(host="localhost", port=0, db_path=self.db_path)
        self.assertTrue(server.daemon_threads)
        self.assertTrue(server.allow_reuse_address)
        # localhost must normalize cleanly to explicit IPv4 127.0.0.1
        self.assertEqual(server.server_address[0], "127.0.0.1")

        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def raw_req(path: str, method: str = "GET", body: bytes | None = None, headers: dict | None = None):
            hdrs = dict(headers or {})
            if body is not None and "Content-Type" not in hdrs:
                hdrs["Content-Type"] = "application/json"
            req = urllib.request.Request(f"{base}{path}", data=body, headers=hdrs, method=method)
            try:
                with opener.open(req, timeout=10) as resp:
                    return resp.status, dict(resp.headers.items()), resp.read()
            except urllib.error.HTTPError as err:
                try:
                    return err.code, dict(err.headers.items()), err.read()
                finally:
                    err.close()

        try:
            # 1. /api/health returns 200 JSON with Content-Length & CORS headers
            st, hdrs, raw = raw_req("/api/health")
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
            self.assertEqual(int(hdrs.get("Content-Length", "0")), len(raw))
            health = json.loads(raw.decode("utf-8"))
            self.assertEqual(health["status"], "ok")
            self.assertGreaterEqual(health["parts"], 25)

            # 2. OPTIONS preflight always returns valid JSON with Content-Length & CORS headers
            for opt_path in ("/api/parts", "/api/analyze", "/api/autobuild", "/api/sync/status"):
                st, hdrs, raw = raw_req(opt_path, method="OPTIONS")
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
                self.assertIn("POST", hdrs.get("Access-Control-Allow-Methods", ""))
                self.assertEqual(int(hdrs.get("Content-Length", "0")), len(raw))
                self.assertTrue(json.loads(raw.decode("utf-8")).get("ok"))

            # 3. Gzipped /api/parts payload + compact mode
            st, hdrs, raw = raw_req(
                "/api/parts?category=all&region=IN&limit=200&compact=1",
                headers={"Accept-Encoding": "gzip"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("Content-Encoding"), "gzip")
            self.assertEqual(int(hdrs.get("Content-Length", "0")), len(raw))
            payload = json.loads(gzip.decompress(raw).decode("utf-8"))
            self.assertGreaterEqual(len(payload["items"]), 25)
            self.assertNotIn("offers", payload["items"][0])

            # 4. Concurrent burst across all core endpoints (zero dropped sockets / lock errors)
            starter = srv_db.get_build("fixture-white-1440p")
            analyze_body = json.dumps({"parts": starter["parts"], "region": "IN", "currency": "INR"}).encode("utf-8")
            autobuild_body = json.dumps({"budget": 150000, "region": "IN", "currency": "INR", "use_case": "1440p_gaming"}).encode("utf-8")

            jobs = [
                ("GET", "/api/health", None),
                ("GET", "/api/bootstrap", None),
                ("GET", "/api/parts?category=gpu&region=IN&compact=1&limit=100", None),
                ("GET", "/api/parts?category=all&region=IN&compact=1&limit=100", None),
                ("GET", "/api/builds/fixture-white-1440p", None),
                ("GET", "/api/sync/status", None),
                ("POST", "/api/analyze", analyze_body),
                ("POST", "/api/autobuild", autobuild_body),
            ] * 3

            def run_job(job):
                method, path, body = job
                st_c, hdrs_c, raw_c = raw_req(path, method=method, body=body)
                return method, path, st_c, hdrs_c, raw_c

            with ThreadPoolExecutor(max_workers=12) as pool:
                results = list(pool.map(run_job, jobs))

            for method, path, st_c, hdrs_c, raw_c in results:
                self.assertEqual(st_c, 200, f"Concurrent {method} {path} returned {st_c}: {raw_c[:200]!r}")
                self.assertEqual(hdrs_c.get("Access-Control-Allow-Origin"), "*")
                self.assertEqual(int(hdrs_c.get("Content-Length", "0")), len(raw_c))
                parsed_json = json.loads(raw_c.decode("utf-8"))
                self.assertIsInstance(parsed_json, dict)

            # 5. Malformed requests & unhandled backend exceptions return valid HTTP JSON (never drop socket)
            st, hdrs, raw = raw_req("/api/analyze", method="POST", body=b"{bad json")
            self.assertEqual(st, 400)
            self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
            self.assertEqual(int(hdrs.get("Content-Length", "0")), len(raw))
            self.assertIn("error", json.loads(raw.decode("utf-8")))

            st, hdrs, raw = raw_req("/api/parts?min_price=notanumber")
            self.assertEqual(st, 400)
            self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
            self.assertEqual(int(hdrs.get("Content-Length", "0")), len(raw))
            self.assertIn("error", json.loads(raw.decode("utf-8")))

            orig_list_builds = srv_db.list_builds
            try:
                def _boom():
                    raise RuntimeError("simulated database failure")

                srv_db.list_builds = _boom  # type: ignore[assignment]
                st, hdrs, raw = raw_req("/api/builds")
                self.assertEqual(st, 500)
                self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
                self.assertEqual(int(hdrs.get("Content-Length", "0")), len(raw))
                err_json = json.loads(raw.decode("utf-8"))
                self.assertIn("simulated database failure", err_json["error"])
            finally:
                srv_db.list_builds = orig_list_builds  # type: ignore[assignment]

            # Server remains healthy and responsive after injected error
            st, _, raw = raw_req("/api/health")
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw.decode("utf-8"))["status"], "ok")
        finally:
            server.shutdown()
            server.server_close()
            srv_db.close_all()

    def test_zero_seed_live_only_partial_autobuilder_and_dynamic_presets(self) -> None:
        # 1. Empty zero-seed DB: presets cleanly report "Sync stores to populate presets" and autobuilder never crashes
        empty_presets = generate_dynamic_presets(self.db, region="IN", currency="INR")
        self.assertFalse(empty_presets["available"])
        self.assertEqual(empty_presets["message"], "Sync stores to populate presets")
        self.assertEqual(empty_presets["presets"], [])

        empty_auto = generate_builds(self.db, 120000, "IN", "INR", "1440p_gaming")
        self.assertEqual(len(empty_auto["variants"]), 3)
        self.assertTrue(empty_auto["partial_catalog"])
        self.assertGreaterEqual(len(empty_auto["missing_categories"]), 7)

        # 2. Partial live-only catalog (missing case & cooler, sparse specs/zero scores, plus a leaked laptop)
        sync_mgr = SyncManager(self.db)
        live_listings = [
            StoreListing("elitehubs", "AMD Ryzen 5 7600 Desktop Processor", 17499, True, "https://elitehubs.com/products/r5-7600", category="cpu"),
            StoreListing("elitehubs", "Zotac GeForce RTX 5070 Twin Edge 12GB", 56999, True, "https://elitehubs.com/products/rtx-5070", category="gpu"),
            StoreListing("elitehubs", "MSI PRO B650M-A WiFi DDR5 Motherboard", 14999, True, "https://elitehubs.com/products/b650m", category="motherboard"),
            StoreListing("elitehubs", "G.Skill Flare X5 32GB (2x16GB) DDR5-6000 CL30", 9499, True, "https://elitehubs.com/products/flare-x5", category="ram"),
            StoreListing("elitehubs", "Kingston NV3 1TB NVMe Gen4 SSD", 4999, True, "https://elitehubs.com/products/nv3-1tb", category="storage"),
            StoreListing("elitehubs", "MSI MAG A750GL 750W 80+ Gold ATX 3.0", 7999, True, "https://elitehubs.com/products/a750gl", category="psu"),
            # Laptop mistakenly tagged as GPU by retailer -> must be classified as laptop and excluded from autobuilder
            StoreListing("elitehubs", "Lenovo LOQ 15IRX9 Core i5-13450HX 16GB DDR5 RAM 512GB SSD GeForce RTX 3050 6GB 15.6 inch 144Hz Windows 11", 68999, True, "https://elitehubs.com/products/lenovo-loq-15", category="gpu"),
            # Pre-built desktop -> must be strictly excluded
            StoreListing("elitehubs", "ASUS ROG Gaming Desktop G700TF Tower PC Core Ultra 7 265KF RTX 5080 32GB DDR5", 249999, True, "https://elitehubs.com/products/rog-g700tf", category="gpu"),
        ]
        ing = sync_mgr.ingest_listings("elitehubs", "EliteHubs", live_listings)
        self.assertEqual(ing["imported"], 7)  # 6 desktop parts + 1 laptop; 1 prebuilt skipped
        self.assertEqual(ing["skipped"], 1)

        # Partial catalog (missing case & cooler) must NOT crash autobuilder and must never include laptop
        partial_auto = generate_builds(self.db, 125000, "IN", "INR", "1440p_gaming")
        self.assertTrue(partial_auto["partial_catalog"])
        self.assertIn("case", partial_auto["missing_categories"])
        self.assertIn("cooler", partial_auto["missing_categories"])
        for v in partial_auto["variants"]:
            self.assertIn("cpu", v["resolved_parts"])
            self.assertIn("gpu", v["resolved_parts"])
            self.assertIn("psu", v["resolved_parts"])
            self.assertNotIn("case", v["resolved_parts"])
            self.assertNotIn("laptop", v["resolved_parts"])
            for p in v["resolved_parts"].values():
                self.assertNotEqual(p["category"], "laptop")

        # Presets still wait until required core slot (case) is synced
        still_missing = generate_dynamic_presets(self.db, region="IN", currency="INR")
        self.assertFalse(still_missing["available"])
        self.assertEqual(still_missing["message"], "Sync stores to populate presets")
        self.assertIn("case", still_missing["missing_categories"])

        # Add a live case & cooler -> dynamic presets now populate cleanly with live IDs
        sync_mgr.ingest_listings(
            "elitehubs",
            "EliteHubs",
            [
                StoreListing("elitehubs", "Lian Li Lancool 216 RX ARGB Mid Tower PC Cabinet", 8499, True, "https://elitehubs.com/products/lancool-216", category="case"),
                StoreListing("elitehubs", "DeepCool AG400 Air CPU Cooler", 1999, True, "https://elitehubs.com/products/ag400", category="cooler"),
            ],
        )
        live_presets = generate_dynamic_presets(self.db, region="IN", currency="INR")
        self.assertTrue(live_presets["available"])
        self.assertGreaterEqual(len(live_presets["presets"]), 1)
        for pr in live_presets["presets"]:
            self.assertGreater(pr["total_price"], 0)
            self.assertIn("cpu", pr["parts"])
            self.assertIn("gpu", pr["parts"])
            self.assertTrue(all(self.db.get_part(v["part_id"]) is not None for v in pr["parts"].values()))

    def test_sparse_live_parts_benchmarks_compatibility_deals_and_saved_build_resilience(self) -> None:
        # Insert sparse live-scraped parts with ZERO pre-seeded perf/work/tdp/specs/mrp
        conn = self.db.connect()
        now = "2026-12-21T12:00:00+00:00"
        sparse_parts = [
            ("live-cpu-12100f", "cpu", "Intel Core i3-12100F Desktop Processor", "Intel", "https://elitehubs.com/products/i3-12100f", 6499.0),
            ("live-gpu-5080", "gpu", "MSI GeForce RTX 5080 Gaming Trio OC 16GB Graphics Card", "MSI", "https://elitehubs.com/products/rtx-5080", 79999.0),
            ("live-mobo-am4", "motherboard", "MSI B550M Pro-VDH WiFi DDR4 Micro-ATX Motherboard", "MSI", "https://elitehubs.com/products/b550m-vdh", 8999.0),
            ("live-ram-ddr5", "ram", "Corsair Vengeance 32GB (2x16GB) DDR5-6000 CL30 Desktop RAM", "Corsair", "https://elitehubs.com/products/ddr5-32g", 9999.0),
            ("live-psu-450", "psu", "Cooler Master MWE 450W 80+ Bronze Power Supply", "Cooler Master", "https://elitehubs.com/products/mwe-450", 2999.0),
        ]
        for pid, cat, name, brand, url, price in sparse_parts:
            conn.execute(
                """
                INSERT INTO parts (id, category, name, brand, model_key, specs_json, perf_score, work_score, tdp_watts, source, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, '{}', 0, 0, 0, 'live_sync', ?, ?)
                """,
                (pid, cat, name, brand, f"{cat}:{pid}", now, now),
            )
            conn.execute(
                """
                INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, mrp_native, price_usd, in_stock, url, last_checked)
                VALUES (?, 'elitehubs', 'EliteHubs', 'IN', ?, 'INR', 0, ?, 1, ?, ?)
                """,
                (pid, price, round(price / 85.5, 2), url, now),
            )
        conn.commit()

        # 1. Rule-based scoring & spec inference work even before migration runs
        raw_cpu = self.db.get_part("live-cpu-12100f")
        raw_gpu = self.db.get_part("live-gpu-5080")
        raw_mobo = self.db.get_part("live-mobo-am4")
        raw_ram = self.db.get_part("live-ram-ddr5")
        raw_psu = self.db.get_part("live-psu-450")
        assert raw_cpu and raw_gpu and raw_mobo and raw_ram and raw_psu

        scored_gpu = estimate_part_scores(raw_gpu)
        self.assertGreater(scored_gpu["gaming_score"], 750)
        self.assertGreater(scored_gpu["productivity_score"], 750)
        self.assertEqual(scored_gpu["tdp_w"], 360)

        # Bottleneck analyzer accurately detects CPU bottleneck for i3-12100F + RTX 5080 at 1080p
        perf = analyze_performance({"cpu": raw_cpu, "gpu": raw_gpu, "ram": raw_ram}, total_cost_display=96497, resolution="1080p")
        self.assertEqual(perf["bottleneck"]["side"], "cpu")
        self.assertEqual(len(perf["games"]), 10)
        self.assertGreater(perf["avg_fps"]["1080p"], 50)

        # Compatibility engine infers socket, DDR4 vs DDR5, and 450W underpowered PSU from sparse titles
        compat = analyze_compatibility({"cpu": raw_cpu, "gpu": raw_gpu, "motherboard": raw_mobo, "ram": raw_ram, "psu": raw_psu})
        self.assertEqual(compat["status"], "error")
        issue_titles = " | ".join(i["title"] for i in compat["issues"])
        self.assertIn("Socket Mismatch", issue_titles)
        self.assertIn("RAM Type Mismatch", issue_titles)
        self.assertIn("PSU Underpowered", issue_titles)

        # Estimated MSRP discount badge triggers for RTX 5080 priced below reference MSRP even when store mrp_native=0
        gpu_list = self.db.list_parts_with_offers(category="gpu", region="IN", currency="INR")["items"]
        self.assertEqual(len(gpu_list), 1)
        self.assertGreater(gpu_list[0]["discount_pct"], 10.0)
        self.assertTrue(gpu_list[0]["mrp_estimated"])
        self.assertTrue(bool(gpu_list[0]["deal_badge"]))

        # Price history synthesizes baseline live snapshot even before multiple historical rows exist
        hist, hstats = self.db.get_price_history("live-gpu-5080", "IN")
        self.assertEqual(len(hist), 1)
        self.assertEqual(hstats["min"], 79999.0)

        # 2. Saved build resilience: purged part_id (missing from DB) + 0-offer part both resolve cleanly as "No live listing"
        resolved_dict, resolved_items, subtotal = resolve_build_parts(
            self.db,
            {
                "cpu": {"part_id": "purged-old-seed-ryzen-7800x3d"},
                "gpu": {"part_id": "live-gpu-5080"},
            },
            region="IN",
            currency="INR",
        )
        self.assertEqual(len(resolved_items), 2)
        cpu_item = next(i for i in resolved_items if i["slot"] == "cpu")
        self.assertEqual(cpu_item["selected_store_name"], "No live listing")
        self.assertTrue(cpu_item["no_live_listing"])
        self.assertTrue(cpu_item["missing_from_catalog"])
        self.assertEqual(cpu_item["effective_price"], 0.0)
        self.assertNotIn("cpu", resolved_dict)
        self.assertIn("gpu", resolved_dict)
        self.assertEqual(subtotal, 79999.0)
        cart = optimize_cart(resolved_items, self.db, "IN", "INR")
        self.assertEqual(cart["split"]["subtotal"], 79999.0)

    def test_laptop_detection_prebuilt_exclusion_and_startup_migration(self) -> None:
        # 1. Laptop-first detection across major laptop lines (even with misleading desktop category hints)
        laptop_titles = [
            ("ASUS Vivobook 16 Ryzen 5 7530U 16GB RAM 512GB SSD 16 inch FHD Windows 11", "gpu"),
            ("ASUS ROG Zephyrus G14 Ryzen 9 8945HS RTX 4070 8GB 32GB RAM 1TB SSD 14\" OLED 120Hz", "gpu"),
            ("ASUS ROG Strix G16 Intel Core i7-14650HX RTX 4060 8GB 16GB DDR5 1TB SSD 16\" 165Hz", "gpu"),
            ("ASUS TUF Gaming A15 Ryzen 7 7435HS RTX 4050 6GB 16GB RAM 512GB SSD 15.6\" 144Hz", "gpu"),
            ("Lenovo Legion Slim 5 Ryzen 7 8845HS RTX 4070 16GB 1TB SSD 16 inch 165Hz", "gpu"),
            ("Lenovo IdeaPad Slim 5 Core Ultra 5 16GB 512GB SSD 14\" OLED", "monitor"),
            ("Lenovo LOQ 15IRX9 Core i5-13450HX 16GB DDR5 512GB SSD RTX 3050 6GB 15.6 inch", "gpu"),
            ("HP Victus 15 Ryzen 5 8645HS RTX 4050 16GB 512GB SSD 15.6\" 144Hz", "gpu"),
            ("HP OMEN 16 Core i7-14700HX RTX 4070 8GB 16GB DDR5 1TB SSD 16.1 inch 165Hz", "gpu"),
            ("Acer Predator Helios Neo 16 Core i7 14650HX 16GB RAM 1TB SSD RTX 5060 8GB", "gpu"),
            ("Acer Nitro 5 Core i5 14450HX RTX 5050 8GB 16GB RAM 1TB SSD 15.6 inch 144Hz", "gpu"),
            ("Apple MacBook Pro 14\" M4 Pro 24GB 1TB SSD", "cpu"),
            ("Lenovo ThinkPad E14 Core i5-13420H 16GB 512GB SSD 14\"", "cpu"),
            ("MSI Katana 15 Core i7-13620H RTX 4060 16GB 1TB SSD 15.6\" 144Hz", "gpu"),
            ("MSI Thin 15 Core i5-12450H RTX 3050 16GB 512GB SSD 15.6\" 144Hz", "gpu"),
            ("MSI Bravo 15 Ryzen 7 7735HS RX 7600S 16GB 512GB SSD 15.6\"", "gpu"),
        ]
        for title, noisy_hint in laptop_titles:
            self.assertTrue(is_laptop_title(title), f"Expected laptop: {title}")
            parsed = parse_product(title, category_hint=noisy_hint)
            self.assertIsNotNone(parsed, f"Expected parsed laptop: {title}")
            self.assertEqual(parsed["category"], "laptop", f"Misclassified laptop: {title}")
            self.assertIn("cpu", parsed["specs"])
            self.assertIn("gpu", parsed["specs"])
            self.assertIn("ram_gb", parsed["specs"])
            self.assertIn("storage_gb", parsed["specs"])
            self.assertIn("screen_size", parsed["specs"])
            self.assertIn("refresh_rate", parsed["specs"])
            self.assertGreater(parsed["perf_score"], 0)
            self.assertGreater(parsed["work_score"], 0)

        # 2. Desktop components sharing sub-brands MUST stay in desktop categories (zero false positives)
        desktop_controls = [
            ("ASUS ROG STRIX B850-I Gaming WIFI DDR5 AMD Motherboard", "motherboard"),
            ("ASUS TUF Gaming Z890-Plus WIFI Motherboard", "motherboard"),
            ("ASUS GeForce RTX 5070 Strix OC Graphic Card ROG-STRIX-RTX5070-O12G-GAMING", "gpu"),
            ("ASUS TUF Gaming 650B 650W 80+ Bronze Power Supply", "psu"),
            ("ASUS TUF Gaming GT302 ARGB Mid Tower PC Cabinet", "case"),
            ("Acer Predator GM7000 2TB M.2 NVMe Gen4 SSD", "storage"),
            ("Acer Predator Pallas II 32GB (2x16GB) DDR5 6000MHz CL30 Desktop RAM", "ram"),
            ("Acer Nitro VG270U 27 Inch QHD 180Hz IPS Gaming Monitor", "monitor"),
            ("ADATA XPG Levante II 240 ARGB All-in-One Liquid CPU Cooler", "cooler"),
        ]
        for title, expected_cat in desktop_controls:
            self.assertFalse(is_laptop_title(title), f"False laptop positive: {title}")
            self.assertFalse(is_prebuilt_desktop(title), f"False prebuilt positive: {title}")
            parsed = parse_product(title)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["category"], expected_cat, f"Wrong desktop category for: {title}")

        # 3. Pre-built desktops / mini PCs / All-in-One desktop PCs MUST be rejected
        for prebuilt in (
            "ASUS ROG Gaming Desktop G700TF Tower PC Core Ultra 7 265KF RTX 5080",
            "MSI EdgeMesa N AI+ Mini PC NVIDIA RTX 64GB RAM 1TB SSD Windows 11",
            "HP 27 All-in-One Core i3-1315U 8GB DDR4 512GB SSD 27 inch Win11",
            "Custom Pre-built Gaming PC RTX 4060 Ryzen 5 7600",
        ):
            self.assertTrue(is_prebuilt_desktop(prebuilt), f"Expected pre-built: {prebuilt}")
            self.assertIsNone(parse_product(prebuilt, category_hint="gpu"))

        # 4. PartMatcher enforces laptop-first classification & pre-built rejection
        matcher = PartMatcher(self.db)
        m_lap = matcher.normalize_listing(
            StoreListing("elitehubs", "HP OMEN 15 Ryzen 7 8845HS RTX 4060 8GB 16GB RAM 1TB SSD 15.6 inch 165Hz", 112999, True, "https://elitehubs.com/products/hp-omen-15", category="gpu")
        )
        self.assertIsNotNone(m_lap)
        self.assertEqual(m_lap["category"], "laptop")
        self.assertIsNone(
            matcher.normalize_listing(
                StoreListing("elitehubs", "ASUS NUC 14 Pro Mini PC Intel Core 3-100U 16GB RAM 256GB SSD", 45999, True, "https://elitehubs.com/products/nuc-14", category="ram")
            )
        )

        # 5. Startup migration in init_schema() re-classifies already-synced laptops & removes leaked pre-builts
        conn = self.db.connect()
        now = "2026-12-21T12:00:00+00:00"
        conn.execute(
            """
            INSERT INTO parts (id, category, name, brand, model_key, specs_json, perf_score, work_score, tdp_watts, source, created_at, updated_at)
            VALUES ('leaked-laptop-1', 'gpu', 'Acer Predator Helios Neo 16 Core i7-14650HX 16GB RAM 1TB SSD RTX 5060 8GB 16 inch 165Hz Windows 11', 'Acer', 'gpu:leaked-laptop-1', '{}', 0, 0, 0, 'live_sync', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, in_stock, url, last_checked)
            VALUES ('leaked-laptop-1', 'elitehubs', 'EliteHubs', 'IN', 129999, 'INR', 1520, 1, 'https://elitehubs.com/products/helios-neo-16', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO parts (id, category, name, brand, model_key, specs_json, perf_score, work_score, tdp_watts, source, created_at, updated_at)
            VALUES ('leaked-minipc-1', 'gpu', 'MSI AI Mini PC Core Ultra 7 64GB RAM 1TB SSD Windows 11', 'MSI', 'gpu:leaked-minipc-1', '{}', 0, 0, 0, 'live_sync', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO offers (part_id, store_id, store_name, region, price_native, currency, price_usd, in_stock, url, last_checked)
            VALUES ('leaked-minipc-1', 'elitehubs', 'EliteHubs', 'IN', 189999, 'INR', 2222, 1, 'https://elitehubs.com/products/msi-minipc', ?)
            """,
            (now,),
        )
        conn.commit()

        # Run startup migration
        self.db.init_schema()

        migrated = self.db.get_part("leaked-laptop-1")
        self.assertIsNotNone(migrated)
        self.assertEqual(migrated["category"], "laptop")
        self.assertEqual(migrated["specs"]["ram_gb"], 16)
        self.assertEqual(migrated["specs"]["storage_gb"], 1000)
        self.assertEqual(migrated["specs"]["screen_size"], 16.0)
        self.assertEqual(migrated["specs"]["refresh_rate"], 165)
        self.assertIn("5060", migrated["specs"]["gpu"])
        self.assertGreater(migrated["perf_score"], 400)
        self.assertIsNone(self.db.get_part("leaked-minipc-1"))

        # Laptops appear in category='laptop' and are hidden from desktop category='all' and 'gpu'
        self.assertEqual(self.db.list_parts_with_offers(category="gpu", region="IN")["total"], 0)
        self.assertEqual(self.db.list_parts_with_offers(category="all", region="IN")["total"], 0)
        laptops_res = self.db.list_parts_with_offers(category="laptop", region="IN")
        self.assertEqual(laptops_res["total"], 1)
        self.assertEqual(laptops_res["items"][0]["id"], "leaked-laptop-1")
        self.assertIn("laptop", CATEGORIES)
        self.assertNotIn("laptop", DESKTOP_CATEGORIES)

    def test_private_network_cors_and_static_export(self) -> None:
        from pathlib import Path
        import build as build_mod

        _insert_test_fixtures(self.db)
        server, srv_db, _ = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # Verify PNA + CORS headers on GET and OPTIONS preflight
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
                self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")
                self.assertEqual(resp.headers.get("Access-Control-Allow-Private-Network"), "true")

            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/health", method="OPTIONS")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")
                self.assertEqual(resp.headers.get("Access-Control-Allow-Private-Network"), "true")
        finally:
            server.shutdown()
            server.server_close()
            srv_db.close_all()

        # Verify build.py static exporter generates relative docs/ + all 4 JSON snapshots
        out_dir = Path(self.tmpdir.name) / "docs_out"
        rc = build_mod.export_static_site(
            docs_dir=out_dir,
            region="IN",
            db_path=Path(self.db_path),
            skip_sync=True,
        )
        self.assertEqual(rc, 0)
        self.assertTrue((out_dir / ".nojekyll").is_file())
        html = (out_dir / "index.html").read_text(encoding="utf-8")
        self.assertIn("./css/styles.css", html)
        self.assertIn("./js/app.js", html)
        self.assertNotIn('href="/css/', html)
        self.assertNotIn('src="/js/', html)
        for fname in ("bootstrap.json", "parts.json", "stores.json", "presets.json"):
            fpath = out_dir / "data" / fname
            self.assertTrue(fpath.is_file(), f"Missing {fname}")
            parsed = json.loads(fpath.read_text(encoding="utf-8"))
            self.assertIsInstance(parsed, dict)
        parts_json = json.loads((out_dir / "data" / "parts.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(parts_json["total"], 20)


if __name__ == "__main__":
    unittest.main()
