"""Store configurations and baseline FX rate seeding for RigForge (zero synthetic parts)."""

from __future__ import annotations

from typing import Any, Dict, List

from .db import DEFAULT_FX_RATES, Database

DEFAULT_STORES: List[Dict[str, Any]] = [
    # --- India (INR) ---
    {
        "id": "elitehubs",
        "name": "EliteHubs",
        "region": "IN",
        "currency": "INR",
        "platform": "shopify",
        "base_url": "https://elitehubs.com",
        "config": {
            "collections": {
                "processor": "cpu",
                "graphic-card": "gpu",
                "motherboard": "motherboard",
                "ram": "ram",
                "ssd": "storage",
                "power-supply-unit": "psu",
                "pc-cabinet": "case",
                "cpu-cooler": "cooler",
                "monitor": "monitor",
                "keyboards": "keyboard",
                "mouse": "mouse",
                "headphones": "headset",
            },
            "shipping_fee": 0,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "vishal",
        "name": "Vishal Peripherals",
        "region": "IN",
        "currency": "INR",
        "platform": "shopify",
        "base_url": "https://vishalperipherals.com",
        "config": {
            "use_all_products": True,
            "max_pages": 3,
            "shipping_fee": 250,
            "free_shipping_above": 15000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "primeabgb",
        "name": "PrimeABGB",
        "region": "IN",
        "currency": "INR",
        "platform": "woocommerce",
        "base_url": "https://www.primeabgb.com",
        "config": {
            "max_pages": 3,
            "shipping_fee": 350,
            "free_shipping_above": 25000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "variety",
        "name": "Variety Infotech",
        "region": "IN",
        "currency": "INR",
        "platform": "woocommerce",
        "base_url": "https://varietyinfotech.com",
        "config": {
            "max_pages": 3,
            "shipping_fee": 300,
            "free_shipping_above": 20000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "sclgaming",
        "name": "SCL Gaming",
        "region": "IN",
        "currency": "INR",
        "platform": "woocommerce",
        "base_url": "https://sclgaming.in",
        "config": {
            "max_pages": 2,
            "shipping_fee": 250,
            "free_shipping_above": 20000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "ezpz",
        "name": "EZPZ Solutions",
        "region": "IN",
        "currency": "INR",
        "platform": "woocommerce",
        "base_url": "https://ezpzsolutions.in",
        "config": {
            "max_pages": 2,
            "shipping_fee": 299,
            "free_shipping_above": 15000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "mdcomputers",
        "name": "MDComputers",
        "region": "IN",
        "currency": "INR",
        "platform": "html_jsonld",
        "base_url": "https://mdcomputers.in",
        "config": {
            "category_urls": [
                ("https://mdcomputers.in/processor", "cpu"),
                ("https://mdcomputers.in/graphics-card", "gpu"),
                ("https://mdcomputers.in/motherboard", "motherboard"),
                ("https://mdcomputers.in/memory", "ram"),
                ("https://mdcomputers.in/storage", "storage"),
                ("https://mdcomputers.in/smps", "psu"),
                ("https://mdcomputers.in/cabinet", "case"),
            ],
            "shipping_fee": 200,
            "free_shipping_above": 15000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "vedant",
        "name": "Vedant Computers",
        "region": "IN",
        "currency": "INR",
        "platform": "html_jsonld",
        "base_url": "https://www.vedantcomputers.com",
        "config": {
            "category_urls": [
                ("https://www.vedantcomputers.com/pc-components/processor", "cpu"),
                ("https://www.vedantcomputers.com/pc-components/graphics-cards", "gpu"),
                ("https://www.vedantcomputers.com/pc-components/motherboard", "motherboard"),
                ("https://www.vedantcomputers.com/pc-components/memory", "ram"),
                ("https://www.vedantcomputers.com/pc-components/power-supply", "psu"),
                ("https://www.vedantcomputers.com/pc-components/cabinet", "case"),
            ],
            "shipping_fee": 199,
            "free_shipping_above": 20000,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "computech",
        "name": "Computech Store",
        "region": "IN",
        "currency": "INR",
        "platform": "html_jsonld",
        "base_url": "https://computechstore.in",
        "config": {
            "category_urls": [
                ("https://computechstore.in/product-category/processor/", "cpu"),
                ("https://computechstore.in/product-category/graphics-card/", "gpu"),
                ("https://computechstore.in/product-category/motherboard/", "motherboard"),
            ],
            "shipping_fee": 0,
            "tax_note": "GST Inclusive",
        },
    },
    {
        "id": "amazon_in",
        "name": "Amazon India",
        "region": "IN",
        "currency": "INR",
        "platform": "manual",
        "base_url": "https://www.amazon.in",
        "config": {"shipping_fee": 0, "tax_note": "GST Inclusive (URL Import Supported)"},
    },
    # --- United States (USD) ---
    {
        "id": "newegg",
        "name": "Newegg",
        "region": "US",
        "currency": "USD",
        "platform": "manual",
        "base_url": "https://www.newegg.com",
        "config": {"shipping_fee": 0, "tax_note": "Pre-tax"},
    },
    {
        "id": "amazon_us",
        "name": "Amazon US",
        "region": "US",
        "currency": "USD",
        "platform": "manual",
        "base_url": "https://www.amazon.com",
        "config": {"shipping_fee": 0, "tax_note": "Pre-tax"},
    },
    {
        "id": "bestbuy",
        "name": "Best Buy",
        "region": "US",
        "currency": "USD",
        "platform": "manual",
        "base_url": "https://www.bestbuy.com",
        "config": {"shipping_fee": 0, "tax_note": "Pre-tax"},
    },
    {
        "id": "microcenter",
        "name": "Micro Center",
        "region": "US",
        "currency": "USD",
        "platform": "manual",
        "base_url": "https://www.microcenter.com",
        "config": {"shipping_fee": 0, "tax_note": "In-store / Pre-tax"},
    },
    {
        "id": "bhphoto",
        "name": "B&H Photo",
        "region": "US",
        "currency": "USD",
        "platform": "manual",
        "base_url": "https://www.bhphotovideo.com",
        "config": {"shipping_fee": 0, "tax_note": "Pre-tax"},
    },
    {
        "id": "docyx_us",
        "name": "Global PCPartPicker Dataset",
        "region": "US",
        "currency": "USD",
        "platform": "dataset",
        "base_url": "https://raw.githubusercontent.com/docyx/pc-part-dataset/main/data/json",
        "config": {"per_category_limit": 220, "tax_note": "GitHub live dataset"},
    },
    # --- United Kingdom (GBP) ---
    {
        "id": "scan_uk",
        "name": "Scan UK",
        "region": "UK",
        "currency": "GBP",
        "platform": "manual",
        "base_url": "https://www.scan.co.uk",
        "config": {"shipping_fee": 7.99, "tax_note": "VAT Inclusive"},
    },
    {
        "id": "overclockers_uk",
        "name": "Overclockers UK",
        "region": "UK",
        "currency": "GBP",
        "platform": "manual",
        "base_url": "https://www.overclockers.co.uk",
        "config": {"shipping_fee": 8.99, "tax_note": "VAT Inclusive"},
    },
    {
        "id": "amazon_uk",
        "name": "Amazon UK",
        "region": "UK",
        "currency": "GBP",
        "platform": "manual",
        "base_url": "https://www.amazon.co.uk",
        "config": {"shipping_fee": 0, "tax_note": "VAT Inclusive"},
    },
    # --- Europe (EUR) ---
    {
        "id": "mindfactory_de",
        "name": "Mindfactory",
        "region": "EU",
        "currency": "EUR",
        "platform": "manual",
        "base_url": "https://www.mindfactory.de",
        "config": {"shipping_fee": 8.99, "tax_note": "VAT Inclusive"},
    },
    {
        "id": "caseking_de",
        "name": "Caseking",
        "region": "EU",
        "currency": "EUR",
        "platform": "manual",
        "base_url": "https://www.caseking.de",
        "config": {"shipping_fee": 6.99, "tax_note": "VAT Inclusive"},
    },
    {
        "id": "amazon_de",
        "name": "Amazon EU",
        "region": "EU",
        "currency": "EUR",
        "platform": "manual",
        "base_url": "https://www.amazon.de",
        "config": {"shipping_fee": 0, "tax_note": "VAT Inclusive"},
    },
]


def seed_database(db: Database, force: bool = False) -> Dict[str, int]:
    """Seed only store configurations and baseline FX rates — never synthetic parts or offers."""
    for st in DEFAULT_STORES:
        db.upsert_store(st)

    # Ensure baseline FX rates exist without overwriting live-refreshed values
    existing_fx = db.get_fx_rates_with_meta()
    if force or not existing_fx:
        db.update_fx_rates(DEFAULT_FX_RATES)

    return {
        "stores": len(DEFAULT_STORES),
        "parts": db.count_parts(),
        "seeded": 1,
    }
