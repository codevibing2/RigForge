"""Template store scraper plugin for RigForge.

How to add a new store scraper without touching shared files:
1. Copy this file to ``backend/scrapers/<store_slug>.py`` (e.g., ``mdcomputers.py``).
2. Rename the class, set ``store_id``, ``retailer_name``, ``base_url``, and set
   ``enabled = True`` and ``is_template = False``.
3. Implement ``scrape()`` (and optionally ``ascrape()``) returning ``List[StoreListing]``.
4. ``backend.scrapers.registry`` auto-discovers the new plugin automatically on startup.
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional, Sequence

from .base import BaseScraper, StoreListing, clean_price


class ExampleStoreScraper(BaseScraper):
    """Reference template demonstrating sync & async scraping with ``BaseScraper``."""

    store_id = "example_store"
    retailer_name = "Example PC Store"
    base_url = "https://example-pc-store.in"
    region = "IN"
    currency = "INR"

    # Keep templates disabled so Sync All skips them; set enabled=True, is_template=False in real scrapers.
    enabled = False
    is_template = True

    rate_limit_rps = 1.0
    max_retries = 3
    backoff_base = 1.0
    supported_categories = (
        "cpu",
        "gpu",
        "motherboard",
        "ram",
        "storage",
        "psu",
        "case",
        "cooler",
    )

    CATEGORY_PATHS: Dict[str, str] = {
        "cpu": "/processors",
        "gpu": "/graphics-cards",
        "motherboard": "/motherboards",
        "ram": "/memory",
        "storage": "/storage",
        "psu": "/power-supplies",
        "case": "/cabinets",
        "cooler": "/cpu-coolers",
    }

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse a category listing page into normalized ``StoreListing`` objects."""
        soup = self.parse_html(html_text)
        listings: List[StoreListing] = []

        for card in soup.select(".product-card"):
            title_el = card.select_one(".product-title")
            price_el = card.select_one(".product-price")
            link_el = card.select_one("a[href]")
            if not title_el or not price_el:
                continue

            title = title_el.get_text(" ", strip=True)
            price_inr = clean_price(price_el.get_text(" ", strip=True))
            if not title or price_inr <= 0:
                continue

            href = link_el.get("href", "") if link_el else ""
            if href.startswith("/"):
                href = f"{self.base_url.rstrip('/')}{href}"

            stock_el = card.select_one(".stock-status")
            stock_text = stock_el.get_text(" ", strip=True) if stock_el else "In Stock"
            in_stock = "out of stock" not in stock_text.lower()

            sku = str(card.get("data-sku") or "").strip()
            mpn = str(card.get("data-mpn") or "").strip()

            listings.append(
                self.make_listing(
                    title=title,
                    price_inr=price_inr,
                    in_stock=in_stock,
                    url=href or self.base_url,
                    sku=sku,
                    category=category,
                    raw_specs={"mpn": mpn} if mpn else {},
                    stock_text=stock_text,
                    mpn=mpn,
                )
            )
        return listings

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously fetch and parse requested categories."""
        selected = list(categories) if categories else list(self.CATEGORY_PATHS.keys())
        listings: List[StoreListing] = []
        for cat in selected:
            path = self.CATEGORY_PATHS.get(cat)
            if not path:
                continue
            url = f"{self.base_url.rstrip('/')}{path}"
            html_text = self.fetch_text(url)
            listings.extend(self.parse_category_html(html_text, cat))
        return listings

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Optional async variant using ``BaseScraper.afetch_text``."""
        selected = list(categories) if categories else list(self.CATEGORY_PATHS.keys())
        tasks = []
        cats = []
        for cat in selected:
            path = self.CATEGORY_PATHS.get(cat)
            if not path:
                continue
            url = f"{self.base_url.rstrip('/')}{path}"
            cats.append(cat)
            tasks.append(self.afetch_text(url))

        pages = await asyncio.gather(*tasks, return_exceptions=True)
        listings: List[StoreListing] = []
        for cat, page in zip(cats, pages):
            if isinstance(page, str):
                listings.extend(self.parse_category_html(page, cat))
        return listings
