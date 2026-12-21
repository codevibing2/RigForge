"""Modular store scraper plugin package for RigForge PC Building Studio."""

from __future__ import annotations

from .adapters import (
    DOCYX_CATEGORY_MAP,
    import_product_url,
    refresh_fx_rates,
    sync_docyx_dataset,
    sync_html_jsonld_store,
    sync_shopify_store,
    sync_woocommerce_store,
)
from .base import (
    BROWSER_USER_AGENTS,
    DEFAULT_HEADERS,
    HAS_BS4,
    HAS_HTTPX,
    BaseScraper,
    HTTPStatusError,
    RateLimiter,
    StoreListing,
    clean_price,
    extract_jsonld_products,
)
from .matcher import (
    MatchResult,
    PartMatcher,
    extract_mpns,
    is_plausible_mpn,
    normalize_mpn,
    normalize_part_title,
)
from .registry import (
    ScraperRegistry,
    discover_scrapers,
    get_registry,
    register_scraper,
)
from .sync_manager import SyncManager

__all__ = [
    "BROWSER_USER_AGENTS",
    "BaseScraper",
    "DEFAULT_HEADERS",
    "DOCYX_CATEGORY_MAP",
    "HAS_BS4",
    "HAS_HTTPX",
    "HTTPStatusError",
    "MatchResult",
    "PartMatcher",
    "RateLimiter",
    "ScraperRegistry",
    "StoreListing",
    "SyncManager",
    "clean_price",
    "discover_scrapers",
    "extract_jsonld_products",
    "extract_mpns",
    "get_registry",
    "import_product_url",
    "is_plausible_mpn",
    "normalize_mpn",
    "normalize_part_title",
    "refresh_fx_rates",
    "register_scraper",
    "sync_docyx_dataset",
    "sync_html_jsonld_store",
    "sync_shopify_store",
    "sync_woocommerce_store",
]
