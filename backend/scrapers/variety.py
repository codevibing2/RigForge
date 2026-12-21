"""Variety Infotech (India) WooCommerce store scraper plugin for RigForge."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import base as _base
from .base import (
    HAS_BS4,
    BaseScraper,
    HTTPStatusError,
    StoreListing,
    clean_price,
    extract_jsonld_products,
)

logger = logging.getLogger(__name__)

_VOID_TAGS: Set[str] = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

_CARD_CLASSES: Set[str] = {
    "product-grid-item",
    "product-small",
    "type-product",
}

_OOS_CLASSES: Set[str] = {
    "outofstock",
    "out-of-stock",
    "sold-out",
    "soldout",
}

_OOS_TEXT_RE = re.compile(
    r"\b(?:out[\s_-]*of[\s_-]*stock|sold[\s_-]*out|currently\s+unavailable|discontinued)\b",
    flags=re.IGNORECASE,
)

_JSONLD_OOS_RE = re.compile(
    r"(?:out[\s_-]*of[\s_-]*stock|outofstock|sold[\s_-]*out|soldout|discontinued|unavailable)",
    flags=re.IGNORECASE,
)

_JSONLD_INSTOCK_RE = re.compile(
    r"(?:in[\s_-]*stock|instock|limitedavailability|onlineonly|preorder|backorder)",
    flags=re.IGNORECASE,
)

_CLOUDFLARE_RE = re.compile(
    r"(?:cf-browser-verification|challenge-platform|_cf_chl_opt|"
    r"attention\s+required!\s*\|\s*cloudflare|"
    r"checking\s+your\s+browser\s+before\s+accessing|"
    r"ddos\s+protection\s+by\s+cloudflare|"
    r"<title>\s*just\s+a\s+moment\.\.\.\s*</title>)",
    flags=re.IGNORECASE,
)

_NON_MPN_RE = re.compile(
    r"^(?:"
    r"\d+x\d+\s*(?:gb|mb|tb)"
    r"|\d+(?:\.\d+)?\s*(?:gb|mb|tb|mhz|ghz|mm|cm|w|hz|khz|v|a|rpm|dba|in|inch)"
    r"|ddr[345x]?"
    r"|pcie\s*\d(?:\.\d)?"
    r"|gen\s*\d(?:\.\d)?"
    r"|wifi\s*\d[a-z]?"
    r"|atx\s*\d(?:\.\d)?"
    r"|am[45]|lga\s*\d{4}"
    r"|hdmi\s*\d(?:\.\d)?|dp\s*\d(?:\.\d)?|usb\s*\d(?:\.\d)?"
    r"|cl\d{2}"
    r"|80\+?\s*(?:white|bronze|silver|gold|platinum|titanium)"
    r")$",
    flags=re.IGNORECASE,
)

_PAREN_GROUP_RE = re.compile(r"\(([^()]{3,48})\)")
_MPN_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_.-]{3,39}$")


def _clean_text(value: Any) -> str:
    """Decode HTML entities and collapse whitespace."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", html.unescape(str(value))).strip()


def _normalize_title_key(title: str) -> str:
    """Normalize a product title into a deduplication key."""
    cleaned = _clean_text(title).lower()
    return re.sub(r"[^a-z0-9]+", " ", cleaned).strip()


def _extract_mpn_from_title(title: str) -> str:
    """Extract a parenthesized manufacturer part number (MPN) from a product title."""
    if not title:
        return ""
    candidates: List[str] = []
    for match in _PAREN_GROUP_RE.finditer(title):
        token = match.group(1).strip()
        if not _MPN_TOKEN_RE.match(token):
            continue
        if not (re.search(r"[A-Za-z]", token) and re.search(r"\d", token)):
            continue
        if _NON_MPN_RE.match(token):
            continue
        candidates.append(token)
    if not candidates:
        return ""
    # Prefer the last code containing a hyphen/separator, else the last valid code.
    for token in reversed(candidates):
        if "-" in token or "/" in token or "_" in token:
            return token
    return candidates[-1]


def _parse_srcset_first(srcset: str) -> str:
    """Return the first URL from an HTML srcset attribute."""
    if not srcset:
        return ""
    first_entry = srcset.split(",")[0].strip()
    if not first_entry:
        return ""
    return first_entry.split()[0].strip()


def _is_usable_image_url(url: str) -> bool:
    """Reject empty strings and inline data: placeholder images."""
    if not url:
        return False
    lower = url.strip().lower()
    if not lower or lower.startswith("data:") or lower.startswith("javascript:"):
        return False
    return True


def _is_product_link_href(href: str) -> bool:
    """Return True if href looks like a navigable product link rather than a cart/anchor action."""
    if not href:
        return False
    cleaned = href.strip()
    lower = cleaned.lower()
    if (
        not cleaned
        or cleaned.startswith("#")
        or lower.startswith("javascript:")
        or lower.startswith("mailto:")
        or lower.startswith("tel:")
    ):
        return False
    if "add-to-cart=" in lower:
        return False
    return True


class _MiniNode:
    """Lightweight stdlib DOM node for pure-stdlib HTML parsing when BeautifulSoup is unavailable."""

    __slots__ = ("tag", "attrs", "classes", "children")

    def __init__(self, tag: str, attrs: Optional[Dict[str, str]] = None) -> None:
        self.tag: str = tag
        self.attrs: Dict[str, str] = attrs or {}
        raw_cls = self.attrs.get("class", "")
        self.classes: Set[str] = {c.lower() for c in raw_cls.split() if c}
        self.children: List[Any] = []  # _MiniNode or str

    def has_class(self, name: str) -> bool:
        return name.lower() in self.classes

    def get_attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name.lower(), default)

    def has_attr(self, name: str) -> bool:
        return name.lower() in self.attrs

    def get_text(self, sep: str = " ") -> str:
        parts: List[str] = []

        def _walk(node: "_MiniNode") -> None:
            if node.tag in ("script", "style", "noscript"):
                return
            for child in node.children:
                if isinstance(child, str):
                    txt = child.strip()
                    if txt:
                        parts.append(txt)
                else:
                    _walk(child)

        _walk(self)
        return _clean_text(sep.join(parts))

    def iter_descendants(self, *, include_self: bool = False) -> Iterable["_MiniNode"]:
        if include_self:
            yield self
        stack: List[_MiniNode] = [
            c for c in reversed(self.children) if isinstance(c, _MiniNode)
        ]
        while stack:
            cur = stack.pop()
            yield cur
            for child in reversed(cur.children):
                if isinstance(child, _MiniNode):
                    stack.append(child)

    def find_first(
        self, predicate: Callable[["_MiniNode"], bool], *, include_self: bool = False
    ) -> Optional["_MiniNode"]:
        for node in self.iter_descendants(include_self=include_self):
            if predicate(node):
                return node
        return None

    def find_all(
        self, predicate: Callable[["_MiniNode"], bool], *, include_self: bool = False
    ) -> List["_MiniNode"]:
        return [
            node
            for node in self.iter_descendants(include_self=include_self)
            if predicate(node)
        ]


class _MiniDOMParser(HTMLParser):
    """Pure-stdlib HTML parser producing a resilient tree of ``_MiniNode`` objects."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _MiniNode("document")
        self._stack: List[_MiniNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = "" if v is None else str(v)
        node = _MiniNode(t, attr_map)
        self._stack[-1].children.append(node)
        if t not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = "" if v is None else str(v)
        node = _MiniNode(t, attr_map)
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data and self._stack:
            self._stack[-1].children.append(data)


class VarietyInfotechScraper(BaseScraper):
    """Scraper plugin for Variety Infotech (https://varietyinfotech.in)."""

    store_id = "variety"
    retailer_name = "Variety Infotech"
    base_url = "https://varietyinfotech.in"
    LIVE_BASE_URL = "https://varietyinfotech.com"
    region = "IN"
    currency = "INR"

    enabled = True
    is_template = False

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
        "monitor",
    )

    CATEGORY_PATHS: Dict[str, str] = {
        "cpu": "/product-category/processor/",
        "gpu": "/product-category/graphics-card/",
        "motherboard": "/product-category/motherboard/",
        "ram": "/product-category/memory-ram/",
        "storage": "/product-category/storage/",
        "psu": "/product-category/power-supply/",
        "case": "/product-category/cabinet-case/",
        "cooler": "/product-category/cooling-system/",
        "monitor": "/product-category/monitor/",
    }

    CATEGORY_FALLBACK_PATHS: Dict[str, Tuple[str, ...]] = {
        "cpu": ("/product-category/processor/amd-processor/", "/product-category/processor/intel-processor/"),
        "gpu": ("/product-category/graphic-card/", "/product-category/graphics-cards/"),
        "motherboard": ("/product-category/motherboards/",),
        "ram": ("/product-category/ram/",),
        "storage": ("/product-category/ssd/",),
        "psu": ("/product-category/smps/",),
        "case": ("/product-category/cabinet/",),
        "cooler": ("/product-category/cpu-cooler/",),
        "monitor": ("/product-category/monitors/",),
    }

    WC_CATEGORY_SEARCH_TERMS: Dict[str, str] = {
        "cpu": "processor",
        "gpu": "graphics card",
        "motherboard": "motherboard",
        "ram": "ddr5 ram",
        "storage": "nvme ssd",
        "psu": "power supply",
        "case": "cabinet",
        "cooler": "cpu cooler",
        "monitor": "monitor",
    }

    # ------------------------------------------------------------------
    # URL, block-page & deduplication helpers
    # ------------------------------------------------------------------

    def _active_base_url(self) -> str:
        """Return the live storefront base URL (varietyinfotech.com for live HTTP, base_url for mocked tests)."""
        cfg_base = str(self.config.get("base_url") or "").strip()
        if cfg_base.startswith(("http://", "https://")):
            return cfg_base.rstrip("/")
        if self._sync_fetcher is None and self._async_fetcher is None:
            return self.LIVE_BASE_URL.rstrip("/")
        return self.base_url.rstrip("/")

    def _canonicalize_url(
        self,
        raw_url: str,
        *,
        allow_fallback: bool = False,
        base_override: Optional[str] = None,
    ) -> str:
        """Resolve a URL against ``base_url`` and strip ``utm_*`` parameters and fragments."""
        fallback_base = (base_override or self.base_url).rstrip("/")
        cleaned = _clean_text(raw_url)
        if not cleaned or cleaned.startswith("#"):
            return fallback_base if allow_fallback else ""
        lower = cleaned.lower()
        if lower.startswith(("javascript:", "mailto:", "tel:", "data:")):
            return fallback_base if allow_fallback else ""

        base = fallback_base + "/"
        joined = urllib.parse.urljoin(base, cleaned)
        parsed = urllib.parse.urlsplit(joined)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return fallback_base if allow_fallback else ""

        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_")
        ]
        query = urllib.parse.urlencode(query_pairs)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))

    def _is_blocked_html(self, html_text: str) -> bool:
        """Detect Cloudflare or anti-bot challenge pages when no store markup is present."""
        if not html_text:
            return True
        if not _CLOUDFLARE_RE.search(html_text):
            return False
        lower = html_text.lower()
        has_store_markers = (
            "application/ld+json" in lower
            or "woocommerce-loop-product__title" in lower
            or "product-grid-item" in lower
            or "type-product" in lower
        )
        return not has_store_markers

    def _deduplicate_listings(self, listings: List[StoreListing]) -> List[StoreListing]:
        """Deduplicate valid listings per page by canonical URL or normalized title."""
        deduped: List[StoreListing] = []
        seen_urls: Dict[str, StoreListing] = {}
        seen_titles: Dict[str, StoreListing] = {}
        base_norm = self.base_url.rstrip("/").lower()

        for item in listings:
            if not item.is_valid():
                continue

            url_norm = item.url.rstrip("/").lower() if item.url else ""
            url_key = url_norm if (url_norm and url_norm != base_norm) else ""
            title_key = _normalize_title_key(item.title)

            existing = (
                seen_urls.get(url_key)
                if url_key and url_key in seen_urls
                else (seen_titles.get(title_key) if title_key and title_key in seen_titles else None)
            )
            if existing is not None:
                # Enrich any missing optional metadata on the retained listing.
                if existing.mrp_inr <= 0 and item.mrp_inr > existing.price_inr:
                    existing.mrp_inr = item.mrp_inr
                if not existing.sku and item.sku:
                    existing.sku = item.sku
                if not existing.mpn and item.mpn:
                    existing.mpn = item.mpn
                if not existing.image_url and item.image_url:
                    existing.image_url = item.image_url
                if not existing.vendor and item.vendor:
                    existing.vendor = item.vendor
                continue

            if url_key:
                seen_urls[url_key] = item
            if title_key:
                seen_titles[title_key] = item
            deduped.append(item)
        return deduped

    # ------------------------------------------------------------------
    # Primary extraction: JSON-LD
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_jsonld_brand(node: Dict[str, Any]) -> str:
        raw_brand = node.get("brand") or node.get("manufacturer")
        if isinstance(raw_brand, str):
            return _clean_text(raw_brand)
        if isinstance(raw_brand, dict):
            return _clean_text(raw_brand.get("name") or raw_brand.get("@id") or "")
        if isinstance(raw_brand, list):
            for entry in raw_brand:
                if isinstance(entry, str) and entry.strip():
                    return _clean_text(entry)
                if isinstance(entry, dict) and entry.get("name"):
                    return _clean_text(entry.get("name"))
        return ""

    def _extract_jsonld_image(self, node: Dict[str, Any]) -> str:
        raw_image = node.get("image")
        candidates: List[str] = []

        def _collect(val: Any) -> None:
            if isinstance(val, str):
                candidates.append(val)
            elif isinstance(val, dict):
                for key in ("url", "contentUrl", "@id"):
                    v = val.get(key)
                    if isinstance(v, str):
                        candidates.append(v)
            elif isinstance(val, list):
                for item in val:
                    _collect(item)

        _collect(raw_image)
        for cand in candidates:
            if _is_usable_image_url(cand):
                resolved = self._canonicalize_url(cand, allow_fallback=False)
                if resolved:
                    return resolved
        return ""

    @staticmethod
    def _parse_jsonld_availability(avail_raw: Any, offer: Dict[str, Any]) -> Tuple[bool, str]:
        avail = _clean_text(avail_raw)
        if avail:
            if _JSONLD_OOS_RE.search(avail):
                return False, "Out of Stock"
            if _JSONLD_INSTOCK_RE.search(avail):
                if "preorder" in avail.lower():
                    return True, "Pre-Order"
                return True, "In Stock"
        offer_count = offer.get("offerCount")
        if offer_count is not None:
            try:
                if int(offer_count) == 0:
                    return False, "Out of Stock"
            except (TypeError, ValueError):
                pass
        return True, "In Stock"

    @classmethod
    def _extract_jsonld_offer_details(
        cls, node: Dict[str, Any]
    ) -> Tuple[float, float, bool, str, str]:
        """Extract ``(price_inr, mrp_inr, in_stock, stock_text, offer_url)`` from JSON-LD offers."""
        raw_offers = node.get("offers")
        offer_dicts: List[Dict[str, Any]] = []

        def _flatten(obj: Any) -> None:
            if isinstance(obj, dict):
                offer_dicts.append(obj)
                nested = obj.get("offers")
                if nested is not None and nested is not obj:
                    _flatten(nested)
            elif isinstance(obj, list):
                for item in obj:
                    _flatten(item)

        _flatten(raw_offers)

        parsed_offers: List[Tuple[float, float, bool, str, str]] = []
        for offer in offer_dicts:
            price = clean_price(offer.get("price"))
            if price <= 0:
                price = clean_price(offer.get("lowPrice"))

            mrp = clean_price(offer.get("highPrice"))

            specs = offer.get("priceSpecification")
            spec_list = specs if isinstance(specs, list) else ([specs] if isinstance(specs, dict) else [])
            for spec in spec_list:
                if not isinstance(spec, dict):
                    continue
                spec_type = str(spec.get("priceType") or "").lower()
                spec_price = clean_price(spec.get("price") or spec.get("minPrice"))
                spec_max = clean_price(spec.get("maxPrice"))
                if any(k in spec_type for k in ("listprice", "srp", "msrp", "regular")):
                    if spec_price > mrp:
                        mrp = spec_price
                elif price <= 0 and spec_price > 0:
                    price = spec_price
                if spec_max > mrp:
                    mrp = spec_max

            if price <= 0:
                continue

            in_stock, stock_text = cls._parse_jsonld_availability(
                offer.get("availability"), offer
            )
            offer_url = str(offer.get("url") or "").strip()
            if mrp <= price:
                mrp = 0.0
            parsed_offers.append((price, mrp, in_stock, stock_text, offer_url))

        if not parsed_offers:
            fallback_price = clean_price(node.get("price"))
            if fallback_price > 0:
                in_stock, stock_text = cls._parse_jsonld_availability(
                    node.get("availability"), node
                )
                return fallback_price, 0.0, in_stock, stock_text, ""
            return 0.0, 0.0, False, "Out of Stock", ""

        # Prefer the lowest-priced in-stock offer; fall back to lowest-priced overall.
        in_stock_offers = [o for o in parsed_offers if o[2]]
        pool = in_stock_offers or parsed_offers
        best = min(pool, key=lambda o: o[0])
        max_mrp = max((o[1] for o in parsed_offers), default=0.0)
        mrp_final = max_mrp if max_mrp > best[0] else 0.0
        return best[0], mrp_final, best[2], best[3], best[4]

    def _parse_jsonld(self, html_text: str, category: str) -> List[StoreListing]:
        products = extract_jsonld_products(html_text)
        listings: List[StoreListing] = []
        for node in products:
            if not isinstance(node, dict):
                continue
            title = _clean_text(node.get("name"))
            if not title:
                continue

            price_inr, mrp_inr, in_stock, stock_text, offer_url = (
                self._extract_jsonld_offer_details(node)
            )
            if price_inr <= 0:
                continue

            raw_url = str(node.get("url") or offer_url or "").strip()
            if not raw_url:
                node_id = str(node.get("@id") or "").strip()
                if node_id.startswith(("http://", "https://", "/")):
                    raw_url = node_id
            url = self._canonicalize_url(raw_url, allow_fallback=True)

            sku = _clean_text(node.get("sku"))
            mpn = _clean_text(node.get("mpn") or node.get("productID"))
            if not mpn:
                mpn = _extract_mpn_from_title(title)

            brand = self._extract_jsonld_brand(node)
            image_url = self._extract_jsonld_image(node)

            raw_specs: Dict[str, Any] = {"source": "jsonld"}
            if brand:
                raw_specs["brand"] = brand
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku
            gtin = _clean_text(
                node.get("gtin13") or node.get("gtin12") or node.get("gtin") or node.get("ean")
            )
            if gtin:
                raw_specs["gtin"] = gtin

            listings.append(
                self.make_listing(
                    title=title,
                    price_inr=price_inr,
                    in_stock=in_stock,
                    url=url,
                    sku=sku,
                    category=category,
                    raw_specs=raw_specs,
                    mrp_inr=mrp_inr,
                    stock_text=stock_text,
                    image_url=image_url,
                    vendor=brand,
                    mpn=mpn,
                )
            )
        return listings

    # ------------------------------------------------------------------
    # HTML fallback (BeautifulSoup path)
    # ------------------------------------------------------------------

    @staticmethod
    def _bs4_extract_prices(card: Any) -> Tuple[float, float]:
        """Extract ``(price_inr, mrp_inr)`` from a WooCommerce product card soup."""
        price_box = card.select_one(".price") or card

        ins_el = price_box.select_one("ins")
        del_el = price_box.select_one("del")

        def _el_price(el: Any) -> float:
            if el is None:
                return 0.0
            amount = el.select_one(".woocommerce-Price-amount, bdi, .amount")
            target = amount if amount is not None else el
            return clean_price(target.get_text(" ", strip=True))

        ins_price = _el_price(ins_el)
        del_price = _el_price(del_el)

        if ins_price > 0:
            mrp = del_price if del_price > ins_price else 0.0
            return ins_price, mrp

        # No <ins> sale price: check standard WooCommerce price amounts outside <del>.
        amounts: List[float] = []
        for amt in price_box.select(".woocommerce-Price-amount, .amount"):
            if amt.find_parent("del") is not None:
                continue
            val = clean_price(amt.get_text(" ", strip=True))
            if val > 0:
                amounts.append(val)

        if amounts:
            price = min(amounts)
            mrp = del_price if del_price > price else 0.0
            return price, mrp

        if del_price > 0:
            return del_price, 0.0

        # Final fallback: parse text of .price element directly or data-price attribute.
        price_el = card.select_one(".price")
        if price_el is not None:
            val = clean_price(price_el.get_text(" ", strip=True))
            if val > 0:
                return val, 0.0

        for attr in ("data-price", "data-product-price"):
            val = clean_price(card.get(attr))
            if val > 0:
                return val, 0.0
        return 0.0, 0.0

    @staticmethod
    def _bs4_extract_stock(card: Any) -> Tuple[bool, str]:
        """Determine stock status from WooCommerce classes, labels, text, and buttons."""
        card_classes = {str(c).lower() for c in (card.get("class") or [])}
        if card_classes & _OOS_CLASSES:
            return False, "Out of Stock"

        oos_el = card.select_one(".out-of-stock, .outofstock, .sold-out, .soldout")
        if oos_el is not None:
            txt = _clean_text(oos_el.get_text(" ", strip=True))
            return False, txt or "Out of Stock"

        # Check disabled action buttons.
        for btn in card.select("button, a.button, a.add_to_cart_button, input[type='submit']"):
            btn_classes = {str(c).lower() for c in (btn.get("class") or [])}
            is_disabled = (
                btn.has_attr("disabled")
                or str(btn.get("aria-disabled") or "").lower() == "true"
                or "disabled" in btn_classes
            )
            if is_disabled:
                return False, "Out of Stock"

        # Check card text for explicit out-of-stock / sold-out wording.
        full_text = _clean_text(card.get_text(" ", strip=True))
        match = _OOS_TEXT_RE.search(full_text)
        if match:
            matched = match.group(0).lower()
            if "sold" in matched:
                return False, "Sold Out"
            return False, "Out of Stock"

        return True, "In Stock"

    def _parse_html_bs4(self, html_text: str, category: str) -> List[StoreListing]:
        soup = self.parse_html(html_text)
        raw_cards = soup.select(
            "li.product, .product-grid-item, .product-small, .type-product"
        )
        if not raw_cards:
            return []

        # Avoid double-counting nested product wrappers (keep outermost card container).
        card_ids = {id(c) for c in raw_cards}
        cards = [
            c
            for c in raw_cards
            if not any(id(parent) in card_ids for parent in c.parents)
        ]

        listings: List[StoreListing] = []
        title_selectors = (
            "h2.woocommerce-loop-product__title",
            ".woocommerce-loop-product__title",
            ".product-title a",
            ".wd-entities-title a",
            ".product-title",
            ".wd-entities-title",
            "h2 a",
            "h3 a",
            "h2",
            "h3",
        )
        link_selectors = (
            ".product-title a[href]",
            ".wd-entities-title a[href]",
            "h2 a[href]",
            "h3 a[href]",
            "a.woocommerce-LoopProduct-link[href]",
            "a.woocommerce-loop-product__link[href]",
            "a.product-image-link[href]",
            "a[href]",
        )

        for card in cards:
            title = ""
            for sel in title_selectors:
                el = card.select_one(sel)
                if el is not None:
                    cand = _clean_text(el.get_text(" ", strip=True))
                    if cand:
                        title = cand
                        break
            if not title:
                continue

            price_inr, mrp_inr = self._bs4_extract_prices(card)
            if price_inr <= 0:
                continue

            in_stock, stock_text = self._bs4_extract_stock(card)

            href = ""
            for sel in link_selectors:
                for link in card.select(sel):
                    cand_href = str(link.get("href") or "").strip()
                    if _is_product_link_href(cand_href):
                        href = cand_href
                        break
                if href:
                    break
            url = self._canonicalize_url(href, allow_fallback=True)

            sku = ""
            for attr in ("data-product_sku", "data-sku"):
                val = _clean_text(card.get(attr))
                if val:
                    sku = val
                    break
            if not sku:
                sku_holder = card.select_one("[data-product_sku], [data-sku]")
                if sku_holder is not None:
                    sku = _clean_text(
                        sku_holder.get("data-product_sku") or sku_holder.get("data-sku")
                    )
            if not sku:
                sku_el = card.select_one(".sku")
                if sku_el is not None:
                    sku = re.sub(
                        r"^sku\s*[:#-]*\s*",
                        "",
                        _clean_text(sku_el.get_text(" ", strip=True)),
                        flags=re.IGNORECASE,
                    ).strip()

            mpn = _clean_text(card.get("data-mpn") or card.get("data-product_mpn"))
            if not mpn:
                mpn = _extract_mpn_from_title(title)

            image_url = ""
            img_el = (
                card.select_one("img.wp-post-image")
                or card.select_one("img.attachment-woocommerce_thumbnail")
                or card.select_one("img")
            )
            if img_el is not None:
                for attr in (
                    "data-src",
                    "data-lazy-src",
                    "data-original",
                    "data-wood-src",
                    "src",
                ):
                    cand_img = str(img_el.get(attr) or "").strip()
                    if _is_usable_image_url(cand_img):
                        image_url = self._canonicalize_url(cand_img, allow_fallback=False)
                        if image_url:
                            break
                if not image_url:
                    for attr in ("data-srcset", "srcset"):
                        cand_img = _parse_srcset_first(str(img_el.get(attr) or ""))
                        if _is_usable_image_url(cand_img):
                            image_url = self._canonicalize_url(
                                cand_img, allow_fallback=False
                            )
                            if image_url:
                                break

            raw_specs: Dict[str, Any] = {"source": "html_bs4"}
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listings.append(
                self.make_listing(
                    title=title,
                    price_inr=price_inr,
                    in_stock=in_stock,
                    url=url,
                    sku=sku,
                    category=category,
                    raw_specs=raw_specs,
                    mrp_inr=mrp_inr,
                    stock_text=stock_text,
                    image_url=image_url,
                    mpn=mpn,
                )
            )
        return listings

    # ------------------------------------------------------------------
    # HTML fallback (pure-stdlib HTMLParser path when HAS_BS4 is False)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_stdlib_card(node: _MiniNode) -> bool:
        if node.tag == "li" and "product" in node.classes:
            return True
        return bool(node.classes & _CARD_CLASSES)

    @classmethod
    def _stdlib_find_cards(cls, root: _MiniNode) -> List[_MiniNode]:
        cards: List[_MiniNode] = []

        def _walk(node: _MiniNode) -> None:
            for child in node.children:
                if not isinstance(child, _MiniNode):
                    continue
                if cls._is_stdlib_card(child):
                    cards.append(child)
                    # Do not recurse into matched cards to avoid nested duplicates.
                    continue
                _walk(child)

        _walk(root)
        return cards

    @staticmethod
    def _stdlib_extract_prices(card: _MiniNode) -> Tuple[float, float]:
        price_box = card.find_first(lambda n: n.has_class("price")) or card

        ins_el = price_box.find_first(lambda n: n.tag == "ins")
        del_el = price_box.find_first(lambda n: n.tag == "del")

        def _node_price(el: Optional[_MiniNode]) -> float:
            if el is None:
                return 0.0
            amt = el.find_first(
                lambda n: n.has_class("woocommerce-price-amount")
                or n.tag == "bdi"
                or n.has_class("amount")
            )
            target = amt if amt is not None else el
            return clean_price(target.get_text())

        ins_price = _node_price(ins_el)
        del_price = _node_price(del_el)

        if ins_price > 0:
            mrp = del_price if del_price > ins_price else 0.0
            return ins_price, mrp

        # Collect non-<del> amount nodes.
        amounts: List[float] = []

        def _collect_amounts(node: _MiniNode) -> None:
            if node.tag == "del":
                return
            if node.has_class("woocommerce-price-amount") or node.has_class("amount"):
                val = clean_price(node.get_text())
                if val > 0:
                    amounts.append(val)
                return
            for child in node.children:
                if isinstance(child, _MiniNode):
                    _collect_amounts(child)

        _collect_amounts(price_box)
        if amounts:
            price = min(amounts)
            mrp = del_price if del_price > price else 0.0
            return price, mrp

        if del_price > 0:
            return del_price, 0.0

        price_node = card.find_first(lambda n: n.has_class("price"))
        if price_node is not None:
            val = clean_price(price_node.get_text())
            if val > 0:
                return val, 0.0

        for attr in ("data-price", "data-product-price"):
            val = clean_price(card.get_attr(attr))
            if val > 0:
                return val, 0.0
        return 0.0, 0.0

    @staticmethod
    def _stdlib_extract_stock(card: _MiniNode) -> Tuple[bool, str]:
        if card.classes & _OOS_CLASSES:
            return False, "Out of Stock"

        oos_node = card.find_first(lambda n: bool(n.classes & _OOS_CLASSES))
        if oos_node is not None:
            txt = oos_node.get_text()
            return False, txt or "Out of Stock"

        def _is_disabled_button(n: _MiniNode) -> bool:
            is_action = (
                n.tag == "button"
                or (n.tag == "a" and (n.has_class("button") or n.has_class("add_to_cart_button")))
                or (n.tag == "input" and n.get_attr("type").lower() == "submit")
            )
            if not is_action:
                return False
            return (
                n.has_attr("disabled")
                or n.get_attr("aria-disabled").lower() == "true"
                or n.has_class("disabled")
            )

        if card.find_first(_is_disabled_button) is not None:
            return False, "Out of Stock"

        full_text = card.get_text()
        match = _OOS_TEXT_RE.search(full_text)
        if match:
            if "sold" in match.group(0).lower():
                return False, "Sold Out"
            return False, "Out of Stock"

        return True, "In Stock"

    def _parse_html_stdlib(self, html_text: str, category: str) -> List[StoreListing]:
        parser = _MiniDOMParser()
        parser.feed(html_text)
        parser.close()

        cards = self._stdlib_find_cards(parser.root)
        if not cards:
            return []

        listings: List[StoreListing] = []
        for card in cards:
            title = ""
            title_candidates: List[Optional[_MiniNode]] = [
                card.find_first(
                    lambda n: n.tag == "h2" and n.has_class("woocommerce-loop-product__title")
                ),
                card.find_first(lambda n: n.has_class("woocommerce-loop-product__title")),
            ]
            for container_cls in ("product-title", "wd-entities-title"):
                box = card.find_first(lambda n, c=container_cls: n.has_class(c))
                if box is not None:
                    a_el = box.find_first(lambda n: n.tag == "a")
                    title_candidates.append(a_el or box)
            for heading in ("h2", "h3"):
                h_el = card.find_first(lambda n, t=heading: n.tag == t)
                if h_el is not None:
                    a_el = h_el.find_first(lambda n: n.tag == "a")
                    title_candidates.append(a_el or h_el)

            for cand_node in title_candidates:
                if cand_node is not None:
                    cand_txt = cand_node.get_text()
                    if cand_txt:
                        title = cand_txt
                        break
            if not title:
                continue

            price_inr, mrp_inr = self._stdlib_extract_prices(card)
            if price_inr <= 0:
                continue

            in_stock, stock_text = self._stdlib_extract_stock(card)

            href = ""
            # Prefer links inside title containers, then WooCommerce product links, then any valid link.
            prioritized_links: List[_MiniNode] = []
            for container_cls in ("product-title", "wd-entities-title"):
                box = card.find_first(lambda n, c=container_cls: n.has_class(c))
                if box is not None:
                    prioritized_links.extend(
                        box.find_all(lambda n: n.tag == "a" and n.has_attr("href"))
                    )
            for heading in ("h2", "h3"):
                h_el = card.find_first(lambda n, t=heading: n.tag == t)
                if h_el is not None:
                    prioritized_links.extend(
                        h_el.find_all(lambda n: n.tag == "a" and n.has_attr("href"))
                    )
            prioritized_links.extend(
                card.find_all(
                    lambda n: n.tag == "a"
                    and n.has_attr("href")
                    and (
                        n.has_class("woocommerce-loopproduct-link")
                        or n.has_class("woocommerce-loop-product__link")
                        or n.has_class("product-image-link")
                    )
                )
            )
            prioritized_links.extend(
                card.find_all(lambda n: n.tag == "a" and n.has_attr("href"))
            )
            for link in prioritized_links:
                cand_href = link.get_attr("href").strip()
                if _is_product_link_href(cand_href):
                    href = cand_href
                    break
            url = self._canonicalize_url(href, allow_fallback=True)

            sku = _clean_text(card.get_attr("data-product_sku") or card.get_attr("data-sku"))
            if not sku:
                sku_holder = card.find_first(
                    lambda n: bool(n.get_attr("data-product_sku") or n.get_attr("data-sku"))
                )
                if sku_holder is not None:
                    sku = _clean_text(
                        sku_holder.get_attr("data-product_sku")
                        or sku_holder.get_attr("data-sku")
                    )
            if not sku:
                sku_el = card.find_first(lambda n: n.has_class("sku"))
                if sku_el is not None:
                    sku = re.sub(
                        r"^sku\s*[:#-]*\s*",
                        "",
                        sku_el.get_text(),
                        flags=re.IGNORECASE,
                    ).strip()

            mpn = _clean_text(card.get_attr("data-mpn") or card.get_attr("data-product_mpn"))
            if not mpn:
                mpn = _extract_mpn_from_title(title)

            image_url = ""
            img_el = (
                card.find_first(lambda n: n.tag == "img" and n.has_class("wp-post-image"))
                or card.find_first(
                    lambda n: n.tag == "img"
                    and n.has_class("attachment-woocommerce_thumbnail")
                )
                or card.find_first(lambda n: n.tag == "img")
            )
            if img_el is not None:
                for attr in (
                    "data-src",
                    "data-lazy-src",
                    "data-original",
                    "data-wood-src",
                    "src",
                ):
                    cand_img = img_el.get_attr(attr).strip()
                    if _is_usable_image_url(cand_img):
                        image_url = self._canonicalize_url(cand_img, allow_fallback=False)
                        if image_url:
                            break
                if not image_url:
                    for attr in ("data-srcset", "srcset"):
                        cand_img = _parse_srcset_first(img_el.get_attr(attr))
                        if _is_usable_image_url(cand_img):
                            image_url = self._canonicalize_url(
                                cand_img, allow_fallback=False
                            )
                            if image_url:
                                break

            raw_specs: Dict[str, Any] = {"source": "html_stdlib"}
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listings.append(
                self.make_listing(
                    title=title,
                    price_inr=price_inr,
                    in_stock=in_stock,
                    url=url,
                    sku=sku,
                    category=category,
                    raw_specs=raw_specs,
                    mrp_inr=mrp_inr,
                    stock_text=stock_text,
                    image_url=image_url,
                    mpn=mpn,
                )
            )
        return listings

    # ------------------------------------------------------------------
    # Public parsing & scraping API
    # ------------------------------------------------------------------

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse a Variety Infotech category page into deduplicated ``StoreListing`` objects."""
        if not html_text or not isinstance(html_text, str) or not html_text.strip():
            return []

        norm_cat = str(category or "").strip().lower()

        try:
            if self._is_blocked_html(html_text):
                return []

            # 1. Primary extraction via JSON-LD structured product data.
            jsonld_listings = self._deduplicate_listings(
                self._parse_jsonld(html_text, norm_cat)
            )
            if jsonld_listings:
                return jsonld_listings

            # 2. WooCommerce HTML card fallback (BeautifulSoup when available, else stdlib).
            use_bs4 = bool(HAS_BS4 and _base.HAS_BS4)
            html_listings: List[StoreListing] = []
            if use_bs4:
                try:
                    html_listings = self._parse_html_bs4(html_text, norm_cat)
                except RuntimeError:
                    html_listings = self._parse_html_stdlib(html_text, norm_cat)
            else:
                html_listings = self._parse_html_stdlib(html_text, norm_cat)

            return self._deduplicate_listings(html_listings)
        except Exception as exc:
            logger.debug("VarietyInfotechScraper parse error for category=%s: %s", norm_cat, exc)
            return []

    def _resolve_targets(
        self,
        categories: Optional[Sequence[str]] = None,
        *,
        base_override: Optional[str] = None,
    ) -> List[Tuple[str, str]]:
        """Resolve requested categories into ``(category, url)`` pairs."""
        cat_map: Dict[str, str] = dict(self.CATEGORY_PATHS)
        cfg_paths = self.config.get("category_paths")
        if isinstance(cfg_paths, dict):
            for k, v in cfg_paths.items():
                ck = str(k).strip().lower()
                cv = str(v).strip()
                if ck and cv:
                    cat_map[ck] = cv

        raw_cats = (
            list(categories)
            if categories is not None
            else list(self.supported_categories)
        )
        seen: Set[str] = set()
        targets: List[Tuple[str, str]] = []
        base = (base_override or self._active_base_url()).rstrip("/")

        for raw_cat in raw_cats:
            cat = str(raw_cat or "").strip().lower()
            if not cat or cat in seen:
                continue
            path = cat_map.get(cat)
            if not path:
                continue
            seen.add(cat)
            url = (
                path
                if path.startswith(("http://", "https://"))
                else f"{base}/{path.lstrip('/')}"
            )
            targets.append((cat, url))
        return targets

    def _parse_wc_store_api_json(self, raw_text: str, category: str) -> List[StoreListing]:
        """Parse WooCommerce public Store API (/wp-json/wc/store/v1/products) JSON payload."""
        if not raw_text:
            return []
        try:
            data = json.loads(raw_text)
        except Exception:
            return []
        if not isinstance(data, list):
            return []
        active_base = self._active_base_url()
        listings: List[StoreListing] = []
        for prod in data:
            if not isinstance(prod, dict):
                continue
            title = _clean_text(prod.get("name"))
            if not title:
                continue
            prices = prod.get("prices") or {}
            minor = int(prices.get("currency_minor_unit", 2) or 0)
            div = float(10 ** minor)
            raw_p = clean_price(prices.get("price"))
            price_inr = round(raw_p / div, 2) if raw_p > 0 else 0.0
            if price_inr <= 0:
                continue
            raw_reg = clean_price(prices.get("regular_price"))
            mrp_inr = round(raw_reg / div, 2) if raw_reg > raw_p else 0.0
            in_stock = bool(prod.get("is_in_stock", True))
            permalink = self._canonicalize_url(
                str(prod.get("permalink") or ""),
                allow_fallback=False,
                base_override=active_base,
            )
            if not permalink:
                continue
            sku = _clean_text(prod.get("sku"))
            mpn = _extract_mpn_from_title(title)
            images = prod.get("images") or []
            img_url = ""
            if images and isinstance(images[0], dict):
                raw_img = str(images[0].get("src") or "").strip()
                if _is_usable_image_url(raw_img):
                    img_url = self._canonicalize_url(raw_img, allow_fallback=False, base_override=active_base)
            listing = self.make_listing(
                title=title,
                price_inr=price_inr,
                in_stock=in_stock,
                url=permalink,
                sku=sku,
                category=category,
                raw_specs={"source": "wc_store_api", **({"mpn": mpn} if mpn else {})},
                mrp_inr=mrp_inr,
                stock_text="In Stock" if in_stock else "Out of Stock",
                image_url=img_url,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)
        return self._deduplicate_listings(listings)

    @staticmethod
    def _is_blocked_exc(exc: Exception) -> bool:
        return isinstance(exc, HTTPStatusError) and exc.status_code in (401, 403, 429)

    def _max_pages(self) -> int:
        try:
            default_pages = 2 if (self._sync_fetcher is None and self._async_fetcher is None) else 1
            return max(1, min(3, int(self.config.get("max_pages", default_pages) or default_pages)))
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def _page_url(url: str, page: int) -> str:
        if page <= 1:
            return url
        return f"{url.rstrip('/')}/page/{page}/"

    def _scrape_url_pages(self, cat: str, url: str, max_pages: int) -> Tuple[List[StoreListing], bool]:
        items: List[StoreListing] = []
        seen_urls: Set[str] = set()
        blocked = False

        for page in range(1, max_pages + 1):
            page_u = self._page_url(url, page)
            try:
                html_text = self.fetch_text(page_u)
            except Exception as exc:
                if page == 1:
                    logger.warning(
                        "VarietyInfotechScraper failed category=%s url=%s: %s", cat, page_u, exc
                    )
                    if self._is_blocked_exc(exc):
                        blocked = True
                break
            if page == 1 and self._is_blocked_html(html_text):
                blocked = True
                break
            page_items = self.parse_category_html(html_text, cat)
            if not page_items:
                break
            added = 0
            for item in page_items:
                key = item.url.rstrip("/").lower() if item.url else _normalize_title_key(item.title)
                if key in seen_urls:
                    continue
                seen_urls.add(key)
                items.append(item)
                added += 1
            if added == 0:
                break
        return items, blocked

    def _try_wc_api_fallback(self, base: str, cat: str) -> List[StoreListing]:
        term = self.WC_CATEGORY_SEARCH_TERMS.get(cat, cat)
        api_url = f"{base}/wp-json/wc/store/v1/products"
        try:
            raw = self.fetch_text(
                api_url,
                params={"per_page": 50, "page": 1, "search": term},
                accept="application/json,text/plain,*/*;q=0.8",
            )
            return self._parse_wc_store_api_json(raw, cat)
        except Exception:
            return []

    async def _atry_wc_api_fallback(self, base: str, cat: str) -> List[StoreListing]:
        term = self.WC_CATEGORY_SEARCH_TERMS.get(cat, cat)
        api_url = f"{base}/wp-json/wc/store/v1/products"
        try:
            raw = await self.afetch_text(
                api_url,
                params={"per_page": 50, "page": 1, "search": term},
                accept="application/json,text/plain,*/*;q=0.8",
            )
            return self._parse_wc_store_api_json(raw, cat)
        except Exception:
            return []

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously fetch and parse requested Variety Infotech categories."""
        active_base = self._active_base_url()
        targets = self._resolve_targets(categories, base_override=active_base)
        max_pages = self._max_pages()
        listings: List[StoreListing] = []
        any_blocked = False

        for cat, url in targets:
            items, blocked = self._scrape_url_pages(cat, url, max_pages)
            if blocked:
                any_blocked = True
            if not items and not blocked:
                for fb_path in self.CATEGORY_FALLBACK_PATHS.get(cat, ()):
                    fb_url = f"{active_base}/{fb_path.lstrip('/')}"
                    fb_items, fb_blocked = self._scrape_url_pages(cat, fb_url, 1)
                    if fb_items:
                        items = fb_items
                        break
                    if fb_blocked:
                        any_blocked = True
                        break
            if not items and not blocked:
                items = self._try_wc_api_fallback(active_base, cat)
            listings.extend(items)

        # Final /shop/ fallback only if every category yielded 0 non-blocked results
        if not listings and not any_blocked and targets:
            shop_items, _ = self._scrape_url_pages("", f"{active_base}/shop/", 1)
            listings.extend(shop_items)

        return self._deduplicate_listings(listings)

    async def _ascrape_url_pages(self, cat: str, url: str, max_pages: int) -> Tuple[List[StoreListing], bool]:
        items: List[StoreListing] = []
        seen_urls: Set[str] = set()
        blocked = False

        for page in range(1, max_pages + 1):
            page_u = self._page_url(url, page)
            try:
                html_text = await self.afetch_text(page_u)
            except Exception as exc:
                if page == 1:
                    logger.warning(
                        "VarietyInfotechScraper async failed category=%s url=%s: %s",
                        cat,
                        page_u,
                        exc,
                    )
                    if self._is_blocked_exc(exc):
                        blocked = True
                break
            if page == 1 and self._is_blocked_html(html_text):
                blocked = True
                break
            page_items = self.parse_category_html(html_text, cat)
            if not page_items:
                break
            added = 0
            for item in page_items:
                key = item.url.rstrip("/").lower() if item.url else _normalize_title_key(item.title)
                if key in seen_urls:
                    continue
                seen_urls.add(key)
                items.append(item)
                added += 1
            if added == 0:
                break
        return items, blocked

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Asynchronously fetch and parse requested Variety Infotech categories."""
        active_base = self._active_base_url()
        targets = self._resolve_targets(categories, base_override=active_base)
        if not targets:
            return []
        max_pages = self._max_pages()

        async def _scrape_one(cat: str, url: str) -> Tuple[List[StoreListing], bool]:
            items, blocked = await self._ascrape_url_pages(cat, url, max_pages)
            if not items and not blocked:
                for fb_path in self.CATEGORY_FALLBACK_PATHS.get(cat, ()):
                    fb_url = f"{active_base}/{fb_path.lstrip('/')}"
                    fb_items, fb_blocked = await self._ascrape_url_pages(cat, fb_url, 1)
                    if fb_items:
                        return fb_items, False
                    if fb_blocked:
                        return [], True
                api_items = await self._atry_wc_api_fallback(active_base, cat)
                if api_items:
                    return api_items, False
            return items, blocked

        results = await asyncio.gather(
            *(_scrape_one(cat, url) for cat, url in targets),
            return_exceptions=True,
        )
        listings: List[StoreListing] = []
        any_blocked = False
        for res in results:
            if isinstance(res, tuple) and len(res) == 2:
                batch, blk = res
                if blk:
                    any_blocked = True
                if isinstance(batch, list):
                    listings.extend(batch)

        if not listings and not any_blocked:
            shop_items, _ = await self._ascrape_url_pages("", f"{active_base}/shop/", 1)
            listings.extend(shop_items)

        return self._deduplicate_listings(listings)
