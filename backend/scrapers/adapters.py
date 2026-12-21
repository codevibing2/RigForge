"""Built-in generic platform adapters (Shopify, WooCommerce, JSON-LD, docyx), URL importer & FX refresher."""

from __future__ import annotations

import gzip
import json
import random
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html import unescape
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from ..db import Database, REGION_CURRENCY, is_valid_offer, is_valid_product_url
from ..spec_parser import parse_product
from .base import BROWSER_USER_AGENTS, DEFAULT_HEADERS, HTTPStatusError, clean_price, extract_jsonld_products
from .matcher import PartMatcher

DOCYX_CATEGORY_MAP: Dict[str, str] = {
    "cpu": "cpu",
    "video-card": "gpu",
    "motherboard": "motherboard",
    "memory": "ram",
    "internal-hard-drive": "storage",
    "power-supply": "psu",
    "case": "case",
    "cpu-cooler": "cooler",
    "monitor": "monitor",
}

DEFAULT_SHOPIFY_FALLBACK_COLLECTIONS: Tuple[Tuple[str, str], ...] = (
    ("processors", "cpu"),
    ("graphic-cards", "gpu"),
    ("graphics-cards", "gpu"),
    ("motherboards", "motherboard"),
    ("ram", "ram"),
    ("ssd", "storage"),
    ("power-supply", "psu"),
    ("cabinets", "case"),
    ("cpu-air-cooler", "cooler"),
    ("liquid-cooler", "cooler"),
    ("cpu-cooler", "cooler"),
    ("monitors", "monitor"),
)

_UA_COUNTER = 0
_SHOPIFY_HTML_PRICE_RE = re.compile(
    r"(?:₹|&#8377;|&\#x20b9;|rs\.?|inr|\$|£|€)\s*([0-9][0-9,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_SHOPIFY_PRODUCT_LINK_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']*/products/([a-zA-Z0-9][a-zA-Z0-9_-]*)(?:\?[^"\']*)?)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def _next_browser_ua() -> str:
    global _UA_COUNTER
    ua = BROWSER_USER_AGENTS[_UA_COUNTER % len(BROWSER_USER_AGENTS)]
    _UA_COUNTER += 1
    return ua


def _decode_http_body(raw: bytes, headers: Any) -> str:
    enc = (headers.get("Content-Encoding") or "").lower().strip() if headers else ""
    if "gzip" in enc:
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    elif "deflate" in enc:
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            try:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                pass
    charset = (headers.get_content_charset() if headers else None) or "utf-8"
    return raw.decode(charset, errors="replace")


def _http_get_text(url: str, timeout: int = 12, extra_headers: Optional[Dict[str, str]] = None) -> str:
    headers = dict(DEFAULT_HEADERS)
    headers["User-Agent"] = _next_browser_ua()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme and parsed.netloc:
        headers.setdefault("Referer", f"{parsed.scheme}://{parsed.netloc}/")
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw = resp.read()
        return _decode_http_body(raw, resp.headers)


def _http_get_json(url: str, timeout: int = 12) -> Any:
    text = _http_get_text(
        url,
        timeout=timeout,
        extra_headers={
            "Accept": "application/json, text/javascript, */*; q=0.9",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    return json.loads(text)


def _clean_price(val: Any) -> float:
    return clean_price(val)


def _extract_jsonld_products(html_text: str) -> List[Dict[str, Any]]:
    return extract_jsonld_products(html_text)


def _shipping_for_store(store: Dict[str, Any], price_native: float) -> float:
    cfg = store.get("config") or {}
    fee = float(cfg.get("shipping_fee", 0) or 0)
    free_above = float(cfg.get("free_shipping_above", 0) or 0)
    if free_above > 0 and price_native >= free_above:
        return 0.0
    return fee


def _upsert_with_matcher(
    db: Database,
    matcher: PartMatcher,
    parsed: Dict[str, Any],
    offer: Dict[str, Any],
    *,
    record_history: bool = True,
) -> Tuple[Optional[str], bool]:
    """Match a parsed product against existing catalog parts before upserting."""
    if not is_valid_offer(offer):
        return None, False
    match = matcher.match_parsed(
        parsed,
        sku=str(offer.get("sku") or ""),
        retailer=str(offer.get("store_id") or ""),
    )
    if match.matched and match.part_id:
        upserted_id = db.upsert_matched_offer(
            match.part_id,
            offer,
            extra_specs=parsed.get("specs") or {},
            mpns=match.extracted_mpns,
            image_url=str(parsed.get("image_url") or ""),
            record_history=record_history,
        )
        return upserted_id, False

    if match.extracted_mpns:
        parsed.setdefault("specs", {})
        parsed["specs"].setdefault("mpn", match.extracted_mpns[0])
        parsed["specs"]["mpns"] = match.extracted_mpns
    part_id, is_new = db.upsert_part_and_offer(parsed, offer, record_history=record_history)
    if is_new:
        indexed = dict(parsed)
        indexed["id"] = part_id
        matcher.index_part(indexed, offer_skus=[(str(offer.get("store_id") or ""), str(offer.get("sku") or ""))])
    return part_id, is_new


def _parse_retry_after(val: Any, default_wait: float) -> float:
    if val is not None:
        try:
            parsed = float(str(val).strip())
            if parsed >= 0:
                return min(parsed, 30.0)
        except (TypeError, ValueError):
            pass
    return min(default_wait, 30.0)


def _is_429_error(exc: Exception) -> Tuple[bool, Optional[str]]:
    if isinstance(exc, urllib.error.HTTPError):
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        return exc.code == 429, retry_after
    if isinstance(exc, HTTPStatusError):
        return exc.status_code == 429, exc.retry_after
    return False, None


def _compute_429_wait(retry_after: Optional[str], attempt: int) -> float:
    """Honor Retry-After when present; otherwise use 3s–6s jittered exponential backoff."""
    jittered_default = random.uniform(3.0, 6.0) * (2 ** attempt)
    return _parse_retry_after(retry_after, jittered_default)


def _extract_shopify_collection_html_products(html_text: str, base: str) -> List[Dict[str, Any]]:
    """Extract Shopify-shaped product dicts from a collection HTML page (JSON-LD + card fallback)."""
    if not html_text:
        return []
    extracted: List[Dict[str, Any]] = []
    seen_handles: Set[str] = set()

    # 1. JSON-LD Product nodes
    for node in _extract_jsonld_products(html_text):
        if not isinstance(node, dict):
            continue
        title = unescape(str(node.get("name") or "").strip())
        if not title:
            continue
        offers = node.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if not isinstance(offers, dict):
            offers = {}
        price = _clean_price(offers.get("price") or offers.get("lowPrice"))
        if price <= 0:
            continue
        raw_url = str(node.get("url") or offers.get("url") or "").strip()
        m_handle = re.search(r"/products/([a-zA-Z0-9][a-zA-Z0-9_-]*)", raw_url)
        if not m_handle:
            continue
        handle = m_handle.group(1)
        if handle in seen_handles:
            continue
        seen_handles.add(handle)
        avail = str(offers.get("availability") or "InStock").lower()
        in_stock = "outofstock" not in avail and "soldout" not in avail
        img = node.get("image") or ""
        if isinstance(img, list):
            img = img[0] if img else ""
        if isinstance(img, dict):
            img = img.get("url", "")
        brand_obj = node.get("brand") or ""
        vendor = brand_obj.get("name", "") if isinstance(brand_obj, dict) else str(brand_obj or "")
        extracted.append(
            {
                "title": title,
                "handle": handle,
                "vendor": vendor,
                "body_html": str(node.get("description") or ""),
                "images": [{"src": str(img)}] if img else [],
                "variants": [
                    {
                        "price": str(price),
                        "compare_at_price": str(_clean_price(offers.get("highPrice")) or ""),
                        "available": in_stock,
                        "sku": str(node.get("sku") or node.get("mpn") or ""),
                    }
                ],
            }
        )

    if extracted:
        return extracted

    # 2. HTML product card / anchor fallback for Shopify themes without collection JSON-LD
    for m in _SHOPIFY_PRODUCT_LINK_RE.finditer(html_text):
        handle = m.group(2).strip()
        if not handle or handle in seen_handles:
            continue
        inner_html = m.group(3)
        title = unescape(re.sub(r"<[^>]+>", " ", inner_html))
        title = re.sub(r"\s+", " ", title).strip()
        if not title or len(title) < 4:
            # Try aria-label or title attribute on the anchor tag itself
            tag_open = m.group(0)[: m.group(0).find(">") + 1]
            m_attr = re.search(r'(?:title|aria-label)=["\']([^"\']{4,180})["\']', tag_open, re.I)
            if m_attr:
                title = unescape(re.sub(r"\s+", " ", m_attr.group(1)).strip())
        if not title or len(title) < 4:
            continue

        # Look for nearby price & stock tokens within the surrounding card slice
        win_start = max(0, m.start() - 200)
        win_end = min(len(html_text), m.end() + 1400)
        window = html_text[win_start:win_end]
        prices = [_clean_price(p) for p in _SHOPIFY_HTML_PRICE_RE.findall(window)]
        prices = [p for p in prices if p > 0]
        if not prices:
            continue
        price = min(prices)
        mrp = max(prices) if len(prices) > 1 and max(prices) > price else 0.0
        low_win = window.lower()
        in_stock = not any(tok in low_win for tok in ("sold out", "out of stock", "sold-out", "out-of-stock"))

        m_img = re.search(r'<img[^>]+(?:data-src|src)=["\']([^"\']+)["\']', window, re.I)
        img_url = ""
        if m_img:
            raw_img = m_img.group(1).strip()
            if raw_img and not raw_img.startswith("data:"):
                img_url = urllib.parse.urljoin(base.rstrip("/") + "/", raw_img)

        seen_handles.add(handle)
        extracted.append(
            {
                "title": title,
                "handle": handle,
                "vendor": "",
                "body_html": "",
                "images": [{"src": img_url}] if img_url else [],
                "variants": [
                    {
                        "price": str(price),
                        "compare_at_price": str(mrp) if mrp > price else "",
                        "available": in_stock,
                        "sku": "",
                    }
                ],
            }
        )

    return extracted


def _resolve_shopify_fallback_collections(cfg: Dict[str, Any]) -> List[Tuple[str, str]]:
    raw = cfg.get("fallback_collections")
    if isinstance(raw, dict):
        return [(str(k).strip(), str(v).strip()) for k, v in raw.items() if str(k).strip()]
    if isinstance(raw, (list, tuple)):
        out: List[Tuple[str, str]] = []
        for entry in raw:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                slug, hint = str(entry[0]).strip(), str(entry[1]).strip()
                if slug:
                    out.append((slug, hint))
            elif isinstance(entry, str) and entry.strip():
                out.append((entry.strip(), ""))
        if out:
            return out
    return list(DEFAULT_SHOPIFY_FALLBACK_COLLECTIONS)


def sync_shopify_store(
    db: Database,
    store: Dict[str, Any],
    fetcher: Callable[[str], Any] = _http_get_json,
    matcher: Optional[PartMatcher] = None,
    *,
    request_delay: Optional[float] = None,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
    html_fetcher: Callable[[str], str] = _http_get_text,
) -> Dict[str, Any]:
    """Fetch live products & variant stock from any Shopify storefront JSON endpoint.

    Uses browser-like headers, 3s–6s jittered backoff on HTTP 429, and falls back to
    per-collection ``/collections/<slug>/products.json`` and HTML collection scraping
    when root ``/products.json`` or collection JSON endpoints return HTTP 429.
    """
    base = store["base_url"].rstrip("/")
    cfg = store.get("config") or {}
    region = store["region"]
    currency = store["currency"]
    collections: Dict[str, str] = cfg.get("collections") or {}
    part_matcher = matcher or PartMatcher(db)
    is_live_http = fetcher is _http_get_json
    explicit_delay = request_delay is not None
    delay = (2.0 if is_live_http else 0.0) if request_delay is None else max(0.0, float(request_delay))
    imported = 0
    new_parts = 0
    matched_existing = 0
    errors: List[str] = []
    seen_handles: Set[str] = set()
    req_count = 0

    def _pace_request() -> None:
        nonlocal req_count
        if req_count == 0:
            if is_live_http and not explicit_delay:
                sleep_fn(random.uniform(0.3, 0.8))
        elif delay > 0:
            if explicit_delay:
                sleep_fn(delay)
            else:
                sleep_fn(delay + random.uniform(0.35, 0.95))
        req_count += 1

    def _fetch_with_retries(url: str, fn: Callable[[str], Any]) -> Tuple[Any, Optional[Exception], bool]:
        _pace_request()
        last_exc: Optional[Exception] = None
        saw_429 = False
        attempts = max(1, int(max_retries) + 1)
        for attempt in range(attempts):
            try:
                return fn(url), None, saw_429
            except Exception as exc:
                last_exc = exc
                is_429, retry_after = _is_429_error(exc)
                if is_429:
                    saw_429 = True
                    if attempt < max_retries:
                        wait_s = _compute_429_wait(retry_after, attempt)
                        if wait_s > 0:
                            sleep_fn(wait_s)
                        continue
                break
        return None, last_exc, saw_429

    def _ingest_products(products: Sequence[Dict[str, Any]], cat_hint: str) -> int:
        nonlocal imported, new_parts, matched_existing
        batch_imported = 0
        for prod in products:
            if not isinstance(prod, dict):
                continue
            title = str(prod.get("title", "")).strip()
            body = str(prod.get("body_html", "") or "")
            vendor = str(prod.get("vendor", "") or "")
            handle = str(prod.get("handle", "") or "").strip()
            if not handle or handle in seen_handles:
                continue
            product_url = f"{base}/products/{handle}"
            if not is_valid_product_url(product_url):
                continue
            images = prod.get("images") or []
            img_url = str(images[0].get("src", "")) if images and isinstance(images[0], dict) else ""
            variants = prod.get("variants") or []
            if not variants:
                continue
            v = next((x for x in variants if x.get("available")), variants[0])
            price = _clean_price(v.get("price"))
            if price <= 0:
                continue
            mrp = _clean_price(v.get("compare_at_price"))
            in_stock = bool(v.get("available", True))
            sku = str(v.get("sku", "") or "")
            price_usd = db.convert_price(price, currency, "USD")

            parsed = parse_product(
                title=title,
                description=body,
                category_hint=cat_hint,
                vendor=vendor,
                price_usd=price_usd,
                image_url=img_url,
                source="live_sync",
            )
            if not parsed:
                continue

            offer = {
                "store_id": store["id"],
                "store_name": store["name"],
                "region": region,
                "price_native": price,
                "currency": currency,
                "mrp_native": mrp if mrp > price else 0.0,
                "price_usd": round(price_usd, 2),
                "in_stock": in_stock,
                "stock_text": "In Stock" if in_stock else "Out of Stock",
                "shipping_native": _shipping_for_store(store, price),
                "url": product_url,
                "sku": sku,
            }
            part_id, is_new = _upsert_with_matcher(db, part_matcher, parsed, offer)
            if not part_id:
                continue
            seen_handles.add(handle)
            imported += 1
            batch_imported += 1
            if is_new:
                new_parts += 1
            else:
                matched_existing += 1
        return batch_imported

    def _scrape_collection_html_fallback(slug: str, cat_hint: str) -> int:
        html_url = f"{base}/collections/{slug}"
        html_body, html_exc, _ = _fetch_with_retries(html_url, html_fetcher)
        if html_exc is not None or not isinstance(html_body, str):
            if html_exc is not None:
                errors.append(f"{html_url}: {html_exc}")
            return 0
        html_prods = _extract_shopify_collection_html_products(html_body, base)
        if not html_prods:
            return 0
        return _ingest_products(html_prods, cat_hint)

    def _sync_collections(collection_pairs: Sequence[Tuple[str, str]]) -> None:
        for slug, cat_hint in collection_pairs:
            col_url = f"{base}/collections/{slug}/products.json?limit=100&page=1"
            payload, last_exc, saw_429 = _fetch_with_retries(col_url, fetcher)
            if last_exc is not None:
                errors.append(f"{col_url}: {last_exc}")
                if saw_429:
                    _scrape_collection_html_fallback(slug, cat_hint)
                continue
            products = payload.get("products", []) if isinstance(payload, dict) else []
            if products:
                _ingest_products(products, cat_hint)

    if collections:
        _sync_collections(list(collections.items()))
    else:
        max_pages = int(cfg.get("max_pages", 3))
        root_blocked_429 = False
        for page in range(1, max_pages + 1):
            url = f"{base}/products.json?limit=100&page={page}"
            payload, last_exc, saw_429 = _fetch_with_retries(url, fetcher)
            if last_exc is not None:
                errors.append(f"{url}: {last_exc}")
                if saw_429:
                    root_blocked_429 = True
                    break
                continue
            products = payload.get("products", []) if isinstance(payload, dict) else []
            if not products:
                break
            _ingest_products(products, "")

        # Fall back to per-collection JSON (and HTML collection scraping on 429) if root /products.json hit 429
        if root_blocked_429 and imported == 0:
            _sync_collections(_resolve_shopify_fallback_collections(cfg))

    if imported == 0 and errors:
        return {"status": "error", "imported": 0, "new_parts": 0, "matched_existing": 0, "error": errors[0][:240]}
    return {
        "status": "ok",
        "imported": imported,
        "new_parts": new_parts,
        "matched_existing": matched_existing,
        "error": "; ".join(errors[:2]),
    }


def sync_woocommerce_store(
    db: Database,
    store: Dict[str, Any],
    fetcher: Callable[[str], Any] = _http_get_json,
    matcher: Optional[PartMatcher] = None,
) -> Dict[str, Any]:
    """Fetch live products from WooCommerce public Store API (/wp-json/wc/store/v1/products)."""
    base = store["base_url"].rstrip("/")
    cfg = store.get("config") or {}
    region = store["region"]
    currency = store["currency"]
    max_pages = int(cfg.get("max_pages", 3))
    part_matcher = matcher or PartMatcher(db)
    imported = 0
    new_parts = 0
    matched_existing = 0
    errors: List[str] = []

    for page in range(1, max_pages + 1):
        url = f"{base}/wp-json/wc/store/v1/products?per_page=100&page={page}"
        try:
            products = fetcher(url)
        except Exception as exc:
            errors.append(str(exc))
            break
        if not isinstance(products, list) or not products:
            break
        for prod in products:
            title = unescape(str(prod.get("name", "")).strip())
            desc = str(prod.get("short_description", "") or prod.get("description", "") or "")
            prices = prod.get("prices") or {}
            minor = int(prices.get("currency_minor_unit", 2) or 0)
            div = float(10 ** minor)
            raw_p = _clean_price(prices.get("price"))
            price = round(raw_p / div, 2) if raw_p > 0 else 0.0
            if price <= 0:
                continue
            raw_reg = _clean_price(prices.get("regular_price"))
            mrp = round(raw_reg / div, 2) if raw_reg > raw_p else 0.0
            in_stock = bool(prod.get("is_in_stock", True))
            permalink = str(prod.get("permalink", "") or "").strip()
            if not is_valid_product_url(permalink):
                continue
            sku = str(prod.get("sku", "") or "")
            images = prod.get("images") or []
            img_url = str(images[0].get("src", "")) if images and isinstance(images[0], dict) else ""
            cats = prod.get("categories") or []
            cat_hint = str(cats[0].get("slug", "")) if cats and isinstance(cats[0], dict) else ""
            price_usd = db.convert_price(price, currency, "USD")

            parsed = parse_product(
                title=title,
                description=desc,
                category_hint=cat_hint,
                vendor="",
                price_usd=price_usd,
                image_url=img_url,
                source="live_sync",
            )
            if not parsed:
                continue
            offer = {
                "store_id": store["id"],
                "store_name": store["name"],
                "region": region,
                "price_native": price,
                "currency": currency,
                "mrp_native": mrp,
                "price_usd": round(price_usd, 2),
                "in_stock": in_stock,
                "stock_text": "In Stock" if in_stock else "Out of Stock",
                "shipping_native": _shipping_for_store(store, price),
                "url": permalink,
                "sku": sku,
            }
            part_id, is_new = _upsert_with_matcher(db, part_matcher, parsed, offer)
            if not part_id:
                continue
            imported += 1
            if is_new:
                new_parts += 1
            else:
                matched_existing += 1
        if len(products) < 100:
            break

    if imported == 0 and errors:
        return {
            "status": "blocked_or_offline",
            "imported": 0,
            "new_parts": 0,
            "matched_existing": 0,
            "error": errors[0][:240],
        }
    return {
        "status": "ok",
        "imported": imported,
        "new_parts": new_parts,
        "matched_existing": matched_existing,
        "error": "; ".join(errors[:2]),
    }


def sync_html_jsonld_store(
    db: Database,
    store: Dict[str, Any],
    fetcher: Callable[[str], str] = _http_get_text,
    matcher: Optional[PartMatcher] = None,
) -> Dict[str, Any]:
    """Extract products from OpenCart/HTML stores using JSON-LD Product schemas."""
    cfg = store.get("config") or {}
    cat_urls = cfg.get("category_urls") or []
    region = store["region"]
    currency = store["currency"]
    part_matcher = matcher or PartMatcher(db)
    imported = 0
    new_parts = 0
    matched_existing = 0
    errors: List[str] = []

    for entry in cat_urls:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            url, cat_hint = str(entry[0]), str(entry[1])
        else:
            url, cat_hint = str(entry), ""
        try:
            html_text = fetcher(url)
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            continue
        ld_items = _extract_jsonld_products(html_text)
        for item in ld_items:
            name = unescape(str(item.get("name", "")).strip())
            offers = item.get("offers")
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if not isinstance(offers, dict):
                offers = {}
            price = _clean_price(offers.get("price") or offers.get("lowPrice"))
            if not name or price <= 0:
                continue
            avail = str(offers.get("availability", "InStock")).lower()
            in_stock = "outofstock" not in avail and "soldout" not in avail
            prod_url = str(item.get("url") or offers.get("url") or url)
            img = item.get("image", "")
            if isinstance(img, list):
                img = img[0] if img else ""
            if isinstance(img, dict):
                img = img.get("url", "")
            brand_obj = item.get("brand", "")
            vendor = brand_obj.get("name", "") if isinstance(brand_obj, dict) else str(brand_obj or "")
            price_usd = db.convert_price(price, currency, "USD")

            parsed = parse_product(
                title=name,
                description=str(item.get("description", "")),
                category_hint=cat_hint,
                vendor=vendor,
                price_usd=price_usd,
                image_url=str(img or ""),
                source="live_sync",
            )
            if not parsed:
                continue
            offer = {
                "store_id": store["id"],
                "store_name": store["name"],
                "region": region,
                "price_native": price,
                "currency": currency,
                "mrp_native": 0.0,
                "price_usd": round(price_usd, 2),
                "in_stock": in_stock,
                "stock_text": "In Stock" if in_stock else "Out of Stock",
                "shipping_native": _shipping_for_store(store, price),
                "url": prod_url,
                "sku": str(item.get("sku", "") or item.get("mpn", "") or ""),
            }
            part_id, is_new = _upsert_with_matcher(db, part_matcher, parsed, offer)
            if not part_id:
                continue
            imported += 1
            if is_new:
                new_parts += 1
            else:
                matched_existing += 1

    if imported == 0 and errors:
        return {
            "status": "blocked_or_offline",
            "imported": 0,
            "new_parts": 0,
            "matched_existing": 0,
            "error": errors[0][:240],
        }
    if imported == 0:
        return {
            "status": "no_jsonld",
            "imported": 0,
            "new_parts": 0,
            "matched_existing": 0,
            "error": "Store page did not expose structured JSON-LD product data.",
        }
    return {
        "status": "ok",
        "imported": imported,
        "new_parts": new_parts,
        "matched_existing": matched_existing,
        "error": "; ".join(errors[:2]),
    }


def sync_docyx_dataset(
    db: Database,
    store: Dict[str, Any],
    fetcher: Callable[[str], Any] = _http_get_json,
    matcher: Optional[PartMatcher] = None,
) -> Dict[str, Any]:
    """Import structured PCPartPicker hardware records from GitHub docyx/pc-part-dataset."""
    base = store["base_url"].rstrip("/")
    limit = int((store.get("config") or {}).get("per_category_limit", 220))
    part_matcher = matcher or PartMatcher(db)
    imported = 0
    new_parts = 0
    matched_existing = 0
    errors: List[str] = []

    for gh_name, cat in DOCYX_CATEGORY_MAP.items():
        url = f"{base}/{gh_name}.json"
        try:
            rows = fetcher(url)
        except Exception as exc:
            errors.append(f"{gh_name}: {exc}")
            continue
        if not isinstance(rows, list):
            continue
        valid = [r for r in rows if isinstance(r, dict) and _clean_price(r.get("price")) > 0 and r.get("name")]
        valid.sort(key=lambda r: _clean_price(r.get("price")), reverse=True)
        chosen = valid[:limit]
        for row in chosen:
            name = str(row.get("name", "")).strip()
            price_usd = _clean_price(row.get("price"))
            if price_usd <= 0:
                continue
            parsed = parse_product(
                title=name,
                description=json.dumps(row)[:400],
                category_hint=cat,
                vendor=name.split()[0] if name else "",
                price_usd=price_usd,
                source="docyx",
            )
            if not parsed:
                continue
            if cat == "cpu" and row.get("core_count"):
                parsed["specs"]["cores"] = int(row["core_count"])
                parsed["specs"]["threads"] = int(row["core_count"]) * 2
            if cat == "cpu" and row.get("tdp"):
                parsed["tdp_watts"] = int(row["tdp"])
                parsed["specs"]["tdp_watts"] = int(row["tdp"])
            if cat == "gpu" and row.get("memory"):
                parsed["specs"]["vram_gb"] = int(row["memory"])
            if cat == "gpu" and row.get("length"):
                parsed["specs"]["length_mm"] = int(row["length"])
            if cat == "motherboard" and row.get("socket"):
                parsed["specs"]["socket"] = str(row["socket"])
            if cat == "motherboard" and row.get("form_factor"):
                ff = str(row["form_factor"])
                parsed["specs"]["form_factor"] = (
                    "ITX" if "ITX" in ff else ("mATX" if "Micro" in ff else ("E-ATX" if "EATX" in ff else "ATX"))
                )
            if cat == "psu" and row.get("wattage"):
                parsed["specs"]["wattage"] = int(row["wattage"])

            offer = {
                "store_id": store["id"],
                "store_name": "PCPartPicker US",
                "region": "US",
                "price_native": round(price_usd, 2),
                "currency": "USD",
                "mrp_native": 0.0,
                "price_usd": round(price_usd, 2),
                "in_stock": True,
                "stock_text": "Dataset Estimate",
                "shipping_native": 0.0,
                "url": f"https://pcpartpicker.com/search/?q={urllib.parse.quote_plus(name)}",
                "sku": "",
            }
            part_id, is_new = _upsert_with_matcher(db, part_matcher, parsed, offer, record_history=False)
            if not part_id:
                continue
            imported += 1
            if is_new:
                new_parts += 1
            else:
                matched_existing += 1

    if imported == 0 and errors:
        return {"status": "error", "imported": 0, "new_parts": 0, "matched_existing": 0, "error": errors[0][:240]}
    return {
        "status": "ok",
        "imported": imported,
        "new_parts": new_parts,
        "matched_existing": matched_existing,
        "error": "; ".join(errors[:2]),
    }


def import_product_url(
    db: Database,
    url: str,
    region: str = "IN",
    category_hint: str = "",
    save_to_db: bool = True,
    fetcher: Callable[[str], str] = _http_get_text,
    matcher: Optional[PartMatcher] = None,
) -> Dict[str, Any]:
    """Universal custom store URL importer using JSON-LD, OpenGraph, and price regex fallback."""
    url = url.strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("URL must start with http:// or https://")

    html_text = fetcher(url)
    host = urllib.parse.urlparse(url).netloc.replace("www.", "")
    store_name = host.split(".")[0].title() if host else "Custom Store"
    store_id = re.sub(r"[^a-z0-9]+", "_", host.lower()).strip("_") or "custom_url"
    default_curr = REGION_CURRENCY.get(region, "USD")

    title = ""
    price = 0.0
    currency = default_curr
    in_stock = True
    img_url = ""
    brand = ""
    description = ""
    sku = ""

    ld_products = _extract_jsonld_products(html_text)
    if ld_products:
        p = ld_products[0]
        title = unescape(str(p.get("name", "")).strip())
        description = str(p.get("description", "") or "")
        sku = str(p.get("sku", "") or p.get("mpn", "") or "")
        brand_obj = p.get("brand", "")
        brand = brand_obj.get("name", "") if isinstance(brand_obj, dict) else str(brand_obj or "")
        img = p.get("image", "")
        if isinstance(img, list):
            img = img[0] if img else ""
        if isinstance(img, dict):
            img = img.get("url", "")
        img_url = str(img or "")
        offers = p.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if isinstance(offers, dict):
            price = _clean_price(offers.get("price") or offers.get("lowPrice"))
            curr_raw = str(offers.get("priceCurrency", "")).upper()
            if curr_raw in ("INR", "USD", "GBP", "EUR"):
                currency = curr_raw
            avail = str(offers.get("availability", "InStock")).lower()
            in_stock = "outofstock" not in avail and "soldout" not in avail

    if not title:
        m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.I)
        if not m:
            m = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.I | re.S)
        if m:
            title = unescape(re.sub(r"\s+", " ", m.group(1)).strip())
    if not img_url:
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.I)
        if m:
            img_url = m.group(1).strip()
    if price <= 0:
        m = re.search(r'<meta[^>]+property=["\']product:price:amount["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.I)
        if m:
            price = _clean_price(m.group(1))
    if price <= 0:
        sym_patterns = [
            (r"₹\s*([0-9][0-9,]{2,8}(?:\.\d{1,2})?)", "INR"),
            (r"Rs\.?\s*([0-9][0-9,]{2,8}(?:\.\d{1,2})?)", "INR"),
            (r"\$\s*([0-9][0-9,]{1,6}(?:\.\d{1,2})?)", "USD"),
            (r"£\s*([0-9][0-9,]{1,6}(?:\.\d{1,2})?)", "GBP"),
            (r"€\s*([0-9][0-9,]{1,6}(?:\.\d{1,2})?)", "EUR"),
        ]
        for pat, curr_code in sym_patterns:
            m = re.search(pat, html_text)
            if m:
                price = _clean_price(m.group(1))
                currency = curr_code
                break

    if not title:
        raise ValueError("Could not detect product title from this page.")

    price_usd = db.convert_price(price, currency, "USD") if price > 0 else 0.0
    parsed = parse_product(
        title=title,
        description=description,
        category_hint=category_hint,
        vendor=brand,
        price_usd=price_usd,
        image_url=img_url,
        source="custom_url",
    )
    if not parsed:
        cat = category_hint or "gpu"
        parsed = {
            "category": cat,
            "name": title[:120],
            "brand": brand or store_name,
            "model_key": f"{cat}:{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:48]}",
            "specs": {},
            "perf_score": 400.0,
            "work_score": 400.0,
            "tdp_watts": 0,
            "color": "black",
            "has_rgb": False,
            "sff_friendly": False,
            "image_url": img_url,
            "release_year": 2025,
            "used_multiplier": 0.72,
            "source": "custom_url",
        }

    offer = {
        "store_id": store_id,
        "store_name": store_name,
        "region": region,
        "price_native": price,
        "currency": currency,
        "mrp_native": 0.0,
        "price_usd": round(price_usd, 2),
        "in_stock": in_stock,
        "stock_text": "In Stock" if in_stock else "Out of Stock",
        "shipping_native": 0.0,
        "url": url,
        "sku": sku,
    }

    part_id = None
    if save_to_db and price > 0:
        part_matcher = matcher or PartMatcher(db)
        part_id, _ = _upsert_with_matcher(db, part_matcher, parsed, offer)

    return {
        "part_id": part_id,
        "part": parsed,
        "offer": offer,
        "saved": bool(part_id),
    }


def refresh_fx_rates(
    db: Database,
    fetcher: Callable[[str], Any] = _http_get_json,
) -> Dict[str, Any]:
    """Refresh live USD/INR/GBP/EUR exchange rates without an API key."""
    sources = [
        ("https://open.er-api.com/v6/latest/USD", "open.er-api.com"),
        ("https://api.frankfurter.dev/v1/latest?base=USD&symbols=INR,GBP,EUR", "frankfurter.dev"),
    ]
    last_err = ""
    for url, label in sources:
        try:
            data = fetcher(url)
            rates_obj = data.get("rates") if isinstance(data, dict) else None
            if isinstance(rates_obj, dict) and rates_obj.get("INR"):
                new_rates = {
                    "USD": 1.0,
                    "INR": round(float(rates_obj["INR"]), 4),
                    "GBP": round(float(rates_obj.get("GBP", 0.79)), 4),
                    "EUR": round(float(rates_obj.get("EUR", 0.92)), 4),
                }
                db.update_fx_rates(new_rates)
                return {"status": "ok", "source": label, "rates": new_rates}
        except Exception as exc:
            last_err = str(exc)
    return {"status": "error", "error": last_err or "Failed to fetch live FX rates", "rates": db.get_fx_rates()}
