"""MDComputers India (OpenCart) store scraper plugin for RigForge.

Implements ``MDComputersScraper(BaseScraper)`` using only ``BaseScraper``
helpers and Python standard library modules for full ``.pyz`` portability
even when optional packages like ``beautifulsoup4`` are absent.
"""

from __future__ import annotations

import asyncio
import html
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import base as _base
from .base import (
    BaseScraper,
    HAS_BS4,
    HTTPStatusError,
    StoreListing,
    clean_price,
    extract_jsonld_products,
)

# ---------------------------------------------------------------------------
# Constants & compiled patterns
# ---------------------------------------------------------------------------

_CARD_CLASSES: Tuple[str, ...] = (
    "product-grid-item",
    "product-wrapper",
    "product-item-container",
    "product-layout",
    "product-thumb",
    "product-grid",
)

_CARD_CSS_SELECTOR = ", ".join(f".{cls}" for cls in _CARD_CLASSES)
_NAV_CHROME_TAGS: Set[str] = {"header", "nav", "footer"}

_OOS_CLASSES: Set[str] = {
    "out-of-stock",
    "out_of_stock",
    "outofstock",
    "sold-out",
    "sold_out",
    "soldout",
    "stock-out",
    "unavailable",
}

_STOCK_LABEL_CLASSES: Set[str] = {
    "label-stock",
    "stock-status",
    "stock",
    "availability",
    "product-stock",
    "product-label",
}

_OOS_TEXT_RE = re.compile(
    r"\b(?:out\s*[-]?\s*of\s*[-]?\s*stock|sold\s*[-]?\s*out|notify(?:\s+me)?|"
    r"currently\s+unavailable|unavailable|discontinued|coming\s+soon)\b",
    re.IGNORECASE,
)

_IN_STOCK_TEXT_RE = re.compile(
    r"\b(?:in\s*[-]?\s*stock|available|ready\s+to\s+ship)\b",
    re.IGNORECASE,
)

_BLOCKED_HTML_MARKERS: Tuple[str, ...] = (
    "cf-browser-verification",
    "cf_chl_opt",
    "challenge-platform",
    "just a moment...",
    "one moment, please...",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "ddos protection by cloudflare",
    "imunify360",
)

_ANCHOR_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)

_NAV_CATEGORY_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("cpu", ("processor", "processors", "cpu")),
    ("gpu", ("graphics-card", "graphic-card", "graphics card", "gpu")),
    ("motherboard", ("motherboard", "motherboards")),
    ("ram", ("/ram", "memory-ram", "memory", "ram")),
    ("storage", ("storage", "ssd", "solid-state", "nvme")),
    ("psu", ("smps", "power-supply", "power supply", "psu")),
    ("case", ("cabinet", "pc-case", "chassis")),
    ("cooler", ("cpu-cooler", "cooling-system", "liquid-cooler", "air-cooler", "cooler")),
    ("monitor", ("monitor", "monitors")),
)

_PRICE_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
_PLAIN_NUM_RE = re.compile(r"\b(\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d{3,7}(?:\.\d{1,2})?)\b")
_EX_TAX_RE = re.compile(r"ex\s*\.?\s*tax\s*:?.*$", re.IGNORECASE | re.DOTALL)

_CART_ADD_ID_RE = re.compile(r"cart\.add\(\s*['\"]?(\d+)['\"]?", re.IGNORECASE)
_LABEL_PREFIX_RE = re.compile(
    r"^(?:sku|mpn|model|product\s*code|part\s*(?:no\.?|number|#))\s*(?:[:#]\s*|\s+)",
    re.IGNORECASE,
)

_PAREN_GROUPS_RE = re.compile(r"\(([^()]{4,48})\)")
_MPN_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{4,38}$")
_NON_MPN_SPEC_RE = re.compile(
    r"^(?:"
    r"\d+(?:x\d+)?(?:gb|tb|mb|kb|mhz|mts|ghz|hz|w|mm|cm|v|a|pin|nm|rpm|dba|ms|cd|nits)"
    r"|ddr[345x]?(?:-\d+)?"
    r"|pcie\s*[345](?:\.\d)?"
    r"|gen\s*[345]"
    r"|cl\d+"
    r"|lga\s*\d+"
    r"|am[45]"
    r"|atx\s*\d(?:\.\d)?"
    r"|m-?atx|e-?atx|mini-?itx|itx|sfx-?l?"
    r"|usb\s*\d(?:\.\d)?"
    r"|wi-?fi\s*\d[a-z]?"
    r"|bt\s*\d(?:\.\d)?"
    r"|80\s*\+.*"
    r"|(?:rtx|gtx|rx)\s*\d{3,4}(?:\s*(?:ti|xt|xtx|super|gre))?"
    r"|\d{3,4}x\d{3,4}"
    r"|\d+k|fhd|qhd|uhd|wqhd"
    r")$",
    re.IGNORECASE,
)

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

_SKIP_TEXT_TAGS: Set[str] = {"script", "style", "noscript", "template"}


# ---------------------------------------------------------------------------
# Lightweight stdlib DOM tree (used when HAS_BS4 is False)
# ---------------------------------------------------------------------------


class _MiniNode:
    """Minimal HTML element node for pure-stdlib OpenCart card parsing."""

    __slots__ = ("tag", "attrs", "classes", "children", "text_parts", "parent")

    def __init__(
        self,
        tag: str,
        attrs: Dict[str, str],
        parent: Optional["_MiniNode"] = None,
    ) -> None:
        self.tag: str = tag
        self.attrs: Dict[str, str] = attrs
        cls_raw = attrs.get("class", "")
        self.classes: Set[str] = {c.strip().lower() for c in cls_raw.split() if c.strip()}
        self.children: List["_MiniNode"] = []
        self.text_parts: List[str] = []
        self.parent: Optional["_MiniNode"] = parent

    def has_class(self, name: str) -> bool:
        return name.lower() in self.classes

    def has_any_class(self, names: Iterable[str]) -> bool:
        return any(n.lower() in self.classes for n in names)

    def get(self, attr: str, default: str = "") -> str:
        return self.attrs.get(attr.lower(), default)

    def has_attr(self, attr: str) -> bool:
        return attr.lower() in self.attrs

    def iter_descendants(self) -> Iterable["_MiniNode"]:
        stack: List[_MiniNode] = list(reversed(self.children))
        while stack:
            node = stack.pop()
            yield node
            if node.children:
                stack.extend(reversed(node.children))

    def get_text(self, exclude_classes: Optional[Set[str]] = None) -> str:
        parts: List[str] = []

        def _walk(n: "_MiniNode") -> None:
            if n.tag in _SKIP_TEXT_TAGS:
                return
            if exclude_classes and n.classes.intersection(exclude_classes):
                return
            if n.text_parts:
                parts.extend(n.text_parts)
            for child in n.children:
                _walk(child)

        _walk(self)
        return _clean_text(" ".join(parts))


class _MiniDOMParser(HTMLParser):
    """Tolerant stdlib HTMLParser building a lightweight ``_MiniNode`` tree."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _MiniNode("document", {})
        self._stack: List[_MiniNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = "" if v is None else str(v)
        parent = self._stack[-1]
        node = _MiniNode(tag_l, attr_map, parent=parent)
        parent.children.append(node)
        if tag_l not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = "" if v is None else str(v)
        parent = self._stack[-1]
        node = _MiniNode(tag_l, attr_map, parent=parent)
        parent.children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in _VOID_TAGS:
            return
        # Unwind to nearest matching tag (tolerates unclosed tags in broken HTML)
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_l:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if not data or not self._stack:
            return
        cur = self._stack[-1]
        if cur.tag not in _SKIP_TEXT_TAGS:
            cur.text_parts.append(data)


# ---------------------------------------------------------------------------
# Pure helper functions
# ---------------------------------------------------------------------------


def _clean_text(text: Any) -> str:
    if text is None:
        return ""
    unescaped = html.unescape(str(text))
    return re.sub(r"\s+", " ", unescaped).strip()


def _normalize_title_key(title: str) -> str:
    return re.sub(r"\s+", " ", _clean_text(title).lower()).strip()


def _extract_mpn_from_title(title: str) -> str:
    """Extract a parenthesized manufacturer part number from a product title."""
    if not title:
        return ""
    candidates: List[str] = []
    for raw_group in _PAREN_GROUPS_RE.findall(title):
        token = raw_group.strip()
        if not token or " " in token:
            continue
        if not _MPN_TOKEN_RE.match(token):
            continue
        if not re.search(r"\d", token):
            continue
        if _NON_MPN_SPEC_RE.match(token):
            continue
        # Require at least 6 chars OR an internal hyphen/slash separator
        if len(token) < 6 and "-" not in token and "/" not in token:
            continue
        candidates.append(token)
    return candidates[-1] if candidates else ""


def _clean_code_field(val: Any, *, strip_label: bool = False) -> str:
    text = _clean_text(val)
    if not text:
        return ""
    if strip_label:
        text = _LABEL_PREFIX_RE.sub("", text).strip()
    return text


def _extract_prices_from_text(text: str) -> List[float]:
    """Extract ordered positive prices from a price block string (ignoring Ex Tax)."""
    if not text:
        return []
    cleaned = _EX_TAX_RE.sub("", _clean_text(text))
    matches = _PRICE_RE.findall(cleaned)
    if not matches:
        matches = _PLAIN_NUM_RE.findall(cleaned)
    prices: List[float] = []
    for m in matches:
        val = clean_price(m)
        if val > 0:
            prices.append(val)
    return prices


def _parse_availability(avail_raw: Any) -> Tuple[bool, str]:
    """Interpret schema.org availability values into ``(in_stock, stock_text)``."""
    raw = _clean_text(avail_raw)
    if not raw:
        return True, "In Stock"
    compact = re.sub(r"[^a-z]", "", raw.lower())
    if any(tok in compact for tok in ("outofstock", "soldout", "discontinued", "unavailable")):
        return False, "Out of Stock"
    if "preorder" in compact:
        return False, "Pre-Order"
    if "backorder" in compact:
        return False, "Backorder"
    if "limitedavailability" in compact:
        return True, "Limited Stock"
    if "instoreonly" in compact:
        return True, "In Store Only"
    return True, "In Stock"


def _is_placeholder_image(url: str) -> bool:
    low = url.strip().lower()
    if not low or low.startswith("data:"):
        return True
    return any(tok in low for tok in ("placeholder", "loading.gif", "loader.gif", "no_image", "blank.gif"))


def _is_likely_blocked_html(html_text: str) -> bool:
    """Detect Cloudflare / bot-challenge interstitials when no product markup exists."""
    low = html_text.lower()
    if "application/ld+json" in low:
        return False
    if any(cls in low for cls in _CARD_CLASSES):
        return False
    return any(marker in low for marker in _BLOCKED_HTML_MARKERS)


# ---------------------------------------------------------------------------
# MDComputersScraper plugin
# ---------------------------------------------------------------------------


class MDComputersScraper(BaseScraper):
    """Store scraper plugin for MDComputers India (https://mdcomputers.in)."""

    store_id = "mdcomputers"
    retailer_name = "MDComputers"
    base_url = "https://mdcomputers.in"
    region = "IN"
    currency = "INR"
    enabled = True
    is_template = False

    rate_limit_rps = 1.0
    max_retries = 3
    backoff_base = 1.0

    supported_categories: Tuple[str, ...] = (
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
        "cpu": "/catalog/processor",
        "gpu": "/catalog/graphics-card",
        "motherboard": "/catalog/motherboard",
        "ram": "/catalog/ram",
        "storage": "/catalog/storage",
        "psu": "/catalog/smps",
        "case": "/catalog/cabinet",
        "cooler": "/catalog/cpu-cooler",
        "monitor": "/catalog/monitor",
    }

    CATEGORY_FALLBACK_PATHS: Dict[str, Tuple[str, ...]] = {
        "cpu": (
            "/processor",
            "/index.php?route=product/category&path=1",
            "/index.php?route=product/search&search=processor",
        ),
        "gpu": (
            "/graphics-card",
            "/index.php?route=product/category&path=2",
            "/index.php?route=product/search&search=graphics+card",
        ),
        "motherboard": (
            "/index.php?route=product/category&path=3",
            "/index.php?route=product/search&search=motherboard",
        ),
        "ram": (
            "/memory",
            "/index.php?route=product/category&path=4",
            "/index.php?route=product/search&search=ddr5+ram",
        ),
        "storage": (
            "/storage",
            "/index.php?route=product/category&path=5",
            "/index.php?route=product/search&search=nvme+ssd",
        ),
        "psu": (
            "/smps",
            "/index.php?route=product/category&path=6",
            "/index.php?route=product/search&search=power+supply",
        ),
        "case": (
            "/cabinet",
            "/index.php?route=product/category&path=7",
            "/index.php?route=product/search&search=cabinet",
        ),
        "cooler": (
            "/cooling-system",
            "/index.php?route=product/category&path=8",
            "/index.php?route=product/search&search=cpu+cooler",
        ),
        "monitor": (
            "/monitors",
            "/index.php?route=product/category&path=9",
            "/index.php?route=product/search&search=monitor",
        ),
    }

    # ------------------------------------------------------------------
    # URL & image normalization
    # ------------------------------------------------------------------

    def _canonicalize_url(self, raw_url: Any) -> str:
        """Convert a product link into a canonical absolute URL (stripping utm_* & #fragment)."""
        raw = _clean_text(raw_url)
        if not raw or raw.startswith("#") or raw.lower().startswith("javascript:"):
            return ""
        base = self.base_url.rstrip("/") + "/"
        try:
            joined = urllib.parse.urljoin(base, raw)
            parsed = urllib.parse.urlsplit(joined)
        except Exception:
            return ""
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""

        query_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_")
        ]
        query = urllib.parse.urlencode(query_pairs)
        path = parsed.path
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/")
        return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, query, ""))

    def _normalize_image_url(self, raw_url: Any) -> str:
        raw = _clean_text(raw_url)
        if not raw or _is_placeholder_image(raw):
            return ""
        base = self.base_url.rstrip("/") + "/"
        try:
            joined = urllib.parse.urljoin(base, raw)
            parsed = urllib.parse.urlsplit(joined)
        except Exception:
            return ""
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))

    def _is_product_url(self, url: str) -> bool:
        if not url:
            return False
        base_clean = self._canonicalize_url(self.base_url)
        return url.rstrip("/").lower() != base_clean.rstrip("/").lower()

    # ------------------------------------------------------------------
    # JSON-LD extraction (Primary)
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_jsonld_brand(node: Dict[str, Any]) -> str:
        brand = node.get("brand")
        if isinstance(brand, list):
            brand = brand[0] if brand else ""
        if isinstance(brand, dict):
            return _clean_text(brand.get("name") or brand.get("@id") or "")
        return _clean_text(brand)

    def _extract_jsonld_image(self, node: Dict[str, Any]) -> str:
        img = node.get("image")
        candidates: List[Any] = img if isinstance(img, list) else [img]
        for item in candidates:
            if isinstance(item, dict):
                raw = item.get("url") or item.get("contentUrl") or item.get("@id") or ""
            else:
                raw = item
            normalized = self._normalize_image_url(raw)
            if normalized:
                return normalized
        return ""

    @staticmethod
    def _extract_offer_price(offer: Dict[str, Any]) -> Tuple[float, float]:
        """Return ``(sale_price, mrp_price)`` from a schema.org Offer or AggregateOffer."""
        price = clean_price(offer.get("price") or offer.get("lowPrice"))
        mrp = clean_price(offer.get("highPrice"))

        price_spec = offer.get("priceSpecification")
        specs: List[Dict[str, Any]] = []
        if isinstance(price_spec, dict):
            specs = [price_spec]
        elif isinstance(price_spec, list):
            specs = [x for x in price_spec if isinstance(x, dict)]

        for spec in specs:
            spec_price = clean_price(spec.get("price") or spec.get("minPrice"))
            price_type = str(spec.get("priceType") or "").lower()
            if "listprice" in price_type or "strikethrough" in price_type or "mrp" in price_type:
                if spec_price > mrp:
                    mrp = spec_price
            elif price <= 0 and spec_price > 0:
                price = spec_price

        if mrp <= price:
            mrp = 0.0
        return price, mrp

    def _select_best_offer(self, offers_raw: Any) -> Tuple[float, float, bool, str, str, str]:
        """Extract ``(price, mrp, in_stock, stock_text, offer_url, offer_sku)`` from JSON-LD offers."""
        flat_offers: List[Dict[str, Any]] = []

        def _collect(obj: Any) -> None:
            if isinstance(obj, list):
                for entry in obj:
                    _collect(entry)
            elif isinstance(obj, dict):
                flat_offers.append(obj)
                nested = obj.get("offers")
                if nested is not None and nested is not obj:
                    _collect(nested)

        _collect(offers_raw)
        if not flat_offers:
            return 0.0, 0.0, True, "In Stock", "", ""

        best_in_stock: Optional[Tuple[float, float, bool, str, str, str]] = None
        best_any: Optional[Tuple[float, float, bool, str, str, str]] = None
        aggregate_high: float = 0.0

        for offer in flat_offers:
            offer_type = str(offer.get("@type") or "").lower()
            if "aggregateoffer" in offer_type:
                high = clean_price(offer.get("highPrice"))
                if high > aggregate_high:
                    aggregate_high = high

            price, mrp = self._extract_offer_price(offer)
            if price <= 0:
                continue
            in_stock, stock_text = _parse_availability(offer.get("availability"))
            offer_url = self._canonicalize_url(offer.get("url") or "")
            offer_sku = _clean_code_field(offer.get("sku") or "")
            candidate = (price, mrp, in_stock, stock_text, offer_url, offer_sku)

            if best_any is None or price < best_any[0]:
                best_any = candidate
            if in_stock and (best_in_stock is None or price < best_in_stock[0]):
                best_in_stock = candidate

        chosen = best_in_stock or best_any
        if chosen is None:
            return 0.0, 0.0, True, "In Stock", "", ""

        price, mrp, in_stock, stock_text, offer_url, offer_sku = chosen
        if mrp <= 0 and aggregate_high > price:
            mrp = aggregate_high
        return price, mrp, in_stock, stock_text, offer_url, offer_sku

    def _parse_jsonld_listings(self, html_text: str, category: str) -> List[StoreListing]:
        listings: List[StoreListing] = []
        try:
            products = extract_jsonld_products(html_text)
        except Exception:
            return listings

        for node in products:
            if not isinstance(node, dict):
                continue
            title = _clean_text(node.get("name"))
            if not title:
                continue

            price, mrp, in_stock, stock_text, offer_url, offer_sku = self._select_best_offer(
                node.get("offers")
            )
            if price <= 0:
                continue

            raw_url = node.get("url") or offer_url
            if not raw_url:
                node_id = str(node.get("@id") or "").strip()
                if node_id.startswith(("http://", "https://", "/")):
                    raw_url = node_id
            prod_url = self._canonicalize_url(raw_url) or self.base_url

            sku = _clean_code_field(node.get("sku") or offer_sku)
            mpn = _clean_code_field(node.get("mpn") or node.get("model") or node.get("productID"))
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
            desc = _clean_text(node.get("description"))
            if desc:
                raw_specs["description"] = desc[:300]

            listing = self.make_listing(
                title=title,
                price_inr=price,
                in_stock=in_stock,
                url=prod_url,
                sku=sku,
                category=category,
                raw_specs=raw_specs,
                mrp_inr=mrp if mrp > price else 0.0,
                stock_text=stock_text,
                image_url=image_url,
                vendor=brand,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)

        return listings

    # ------------------------------------------------------------------
    # HTML fallback — BeautifulSoup path (when HAS_BS4 is True)
    # ------------------------------------------------------------------

    @staticmethod
    def _select_bs4_cards(soup: Any) -> List[Any]:
        """Select one top-most single-product wrapper per OpenCart card without nesting duplicates."""
        candidates = soup.select(_CARD_CSS_SELECTOR)
        if not candidates:
            return []
        cand_ids = {id(el) for el in candidates}

        # Identify leaf card elements (those with no descendant card candidate)
        leaf_cards: List[Any] = []
        for el in candidates:
            has_child_cand = any(id(desc) in cand_ids for desc in el.find_all(True))
            if not has_child_cand:
                leaf_cards.append(el)

        # Count how many leaf cards live inside each candidate ancestor
        leaf_counts: Dict[int, int] = {id(el): 0 for el in candidates}
        for leaf in leaf_cards:
            leaf_counts[id(leaf)] += 1
            parent = leaf.parent
            while parent is not None:
                pid = id(parent)
                if pid in leaf_counts:
                    leaf_counts[pid] += 1
                parent = parent.parent

        # Promote each leaf to the outermost candidate wrapping only that single leaf
        promoted: List[Any] = []
        seen_ids: Set[int] = set()
        for leaf in leaf_cards:
            chosen = leaf
            parent = leaf.parent
            while parent is not None:
                pid = id(parent)
                if pid in leaf_counts:
                    if leaf_counts[pid] == 1:
                        chosen = parent
                    else:
                        break
                parent = parent.parent
            if id(chosen) not in seen_ids:
                seen_ids.add(id(chosen))
                promoted.append(chosen)

        # Prefer cards outside site header/nav/footer chrome when main-content cards exist
        non_chrome = [
            el for el in promoted
            if not any(getattr(p, "name", "") in _NAV_CHROME_TAGS for p in el.parents)
        ]
        return non_chrome or promoted

    @staticmethod
    def _bs4_pick_title_and_href(card: Any) -> Tuple[str, str]:
        link_selectors = (
            ".product-entities-title a",
            "h3.product-entities-title a",
            ".wd-entities-title a",
            ".caption h4 a",
            "h4 a",
            ".product-name a",
            ".title a",
            ".name a",
            "a.product-title",
            "h3 a",
            "h5 a",
        )
        link_el = None
        for sel in link_selectors:
            found = card.select_one(sel)
            if found is not None:
                link_el = found
                break

        title = ""
        href = ""
        if link_el is not None:
            href = str(link_el.get("href") or "").strip()
            visible = _clean_text(link_el.get_text(" ", strip=True))
            attr_title = _clean_text(link_el.get("title"))
            if not visible:
                title = attr_title
            elif attr_title and (visible.endswith(("...", "…")) or attr_title.lower().startswith(visible.lower())):
                title = attr_title
            else:
                title = visible

        if not title:
            for sel in (
                ".product-entities-title",
                ".wd-entities-title",
                ".caption h4",
                "h4",
                ".product-name",
                ".title",
                ".name",
                "h3",
            ):
                el = card.select_one(sel)
                if el is not None:
                    text = _clean_text(el.get_text(" ", strip=True))
                    if text:
                        title = text
                        break

        if not href:
            for a_el in card.select("a[href]"):
                cand = str(a_el.get("href") or "").strip()
                if cand and not cand.startswith("#") and not cand.lower().startswith("javascript:"):
                    href = cand
                    break

        return title, href

    @staticmethod
    def _bs4_extract_prices(card: Any) -> Tuple[float, float]:
        price_inr = 0.0
        mrp_inr = 0.0

        new_el = card.select_one(".price-new, .special-price, .sale-price, .ins .amount, .ins, ins .amount, ins")
        if new_el is not None:
            price_inr = clean_price(new_el.get_text(" ", strip=True))

        old_el = card.select_one(".price-old, .old-price, .del .amount, .del, del .amount, del, s")
        if old_el is not None:
            mrp_inr = clean_price(old_el.get_text(" ", strip=True))

        if price_inr <= 0:
            price_el = card.select_one(".price, .product-price, [itemprop='price']")
            if price_el is not None:
                # Check content attribute on itemprop='price'
                content_val = clean_price(price_el.get("content"))
                if content_val > 0:
                    price_inr = content_val
                else:
                    # Collect text excluding .price-old, .price-tax, .del, and .mr-off children
                    pieces: List[str] = []
                    for child in price_el.descendants:
                        if isinstance(child, str):
                            parent = child.parent
                            skip = False
                            while parent is not None and parent is not price_el:
                                p_classes = {c.lower() for c in (parent.get("class") or [])}
                                if p_classes.intersection({"price-old", "old-price", "price-tax", "del", "mr-off"}):
                                    skip = True
                                    break
                                parent = parent.parent
                            if not skip:
                                pieces.append(child)
                    extracted = _extract_prices_from_text(" ".join(pieces))
                    if extracted:
                        price_inr = extracted[0]
                        if mrp_inr <= 0 and len(extracted) > 1 and extracted[1] > price_inr:
                            mrp_inr = extracted[1]

        if mrp_inr <= price_inr:
            mrp_inr = 0.0
        return price_inr, mrp_inr

    @staticmethod
    def _bs4_extract_stock(card: Any) -> Tuple[bool, str]:
        # 1. Explicit out-of-stock classes on card or descendants
        card_classes = {c.lower() for c in (card.get("class") or [])}
        if card_classes.intersection(_OOS_CLASSES):
            return False, "Out of Stock"

        oos_sel = ", ".join(f".{cls}" for cls in sorted(_OOS_CLASSES))
        oos_el = card.select_one(oos_sel)
        if oos_el is not None:
            lbl = _clean_text(oos_el.get_text(" ", strip=True))
            return False, lbl or "Out of Stock"

        # 2. Stock label elements
        label_sel = ", ".join(f".{cls}" for cls in sorted(_STOCK_LABEL_CLASSES))
        for lbl_el in card.select(label_sel):
            lbl_text = _clean_text(lbl_el.get_text(" ", strip=True))
            if not lbl_text:
                continue
            if _OOS_TEXT_RE.search(lbl_text):
                return False, lbl_text
            if _IN_STOCK_TEXT_RE.search(lbl_text):
                return True, lbl_text

        # 3. Disabled cart button or notify/out-of-stock button
        for btn in card.select("button, a.btn, input[type='button'], input[type='submit']"):
            btn_classes = {c.lower() for c in (btn.get("class") or [])}
            onclick = str(btn.get("onclick") or "").lower()
            btn_text = _clean_text(btn.get_text(" ", strip=True) or btn.get("value") or "")
            is_cart_btn = (
                "cart" in onclick
                or any("cart" in c or "buy" in c for c in btn_classes)
                or "cart" in btn_text.lower()
                or "buy" in btn_text.lower()
                or "notify" in btn_text.lower()
                or "stock" in btn_text.lower()
            )
            if not is_cart_btn:
                continue
            is_disabled = (
                btn.has_attr("disabled")
                or str(btn.get("aria-disabled") or "").lower() == "true"
                or "disabled" in btn_classes
            )
            if is_disabled:
                return False, btn_text if _OOS_TEXT_RE.search(btn_text) else "Out of Stock"
            if _OOS_TEXT_RE.search(btn_text):
                return False, btn_text

        # 4. General card text scan for clear out-of-stock phrases
        card_text = _clean_text(card.get_text(" ", strip=True))
        m = _OOS_TEXT_RE.search(card_text)
        if m:
            matched = m.group(0).strip()
            return False, "Out of Stock" if "out" in matched.lower() else matched.title()

        return True, "In Stock"

    @staticmethod
    def _bs4_extract_sku_mpn(card: Any, title: str) -> Tuple[str, str]:
        sku = ""
        mpn = ""

        # Check attributes on card and immediate descendants
        for el in [card] + list(card.select("[data-sku], [data-mpn], [data-product-id], [data-id]")):
            if not sku:
                sku = _clean_code_field(el.get("data-sku") or "")
            if not mpn:
                mpn = _clean_code_field(el.get("data-mpn") or "")

        if not sku:
            for sel in (".sku", ".product-sku", "[itemprop='sku']"):
                el = card.select_one(sel)
                if el is not None:
                    sku = _clean_code_field(el.get("content") or el.get_text(" ", strip=True), strip_label=True)
                    if sku:
                        break

        if not mpn:
            for sel in (".mpn", ".model", ".product-model", "[itemprop='mpn']"):
                el = card.select_one(sel)
                if el is not None:
                    mpn = _clean_code_field(el.get("content") or el.get_text(" ", strip=True), strip_label=True)
                    if mpn:
                        break

        # Fallback to data-product-id / cart.add('12345') for SKU
        if not sku:
            for el in [card] + list(card.select("[data-product-id], [data-id]")):
                pid = _clean_code_field(el.get("data-product-id") or el.get("data-id") or "")
                if pid:
                    sku = pid
                    break

        if not sku:
            for btn in card.select("[onclick]"):
                m = _CART_ADD_ID_RE.search(str(btn.get("onclick") or ""))
                if m:
                    sku = m.group(1)
                    break

        if not mpn:
            mpn = _extract_mpn_from_title(title)

        return sku, mpn

    def _bs4_extract_image(self, card: Any) -> str:
        for img in card.select(".product-image-container img, .image img, img"):
            for attr in ("data-src", "data-original", "data-lazy", "data-lazy-src", "src"):
                raw = img.get(attr)
                if raw:
                    norm = self._normalize_image_url(raw)
                    if norm:
                        return norm
        return ""

    def _parse_cards_bs4(self, html_text: str, category: str) -> List[StoreListing]:
        soup = self.parse_html(html_text)
        cards = self._select_bs4_cards(soup)
        listings: List[StoreListing] = []

        for card in cards:
            title, raw_href = self._bs4_pick_title_and_href(card)
            if not title:
                continue

            price_inr, mrp_inr = self._bs4_extract_prices(card)
            if price_inr <= 0:
                continue

            in_stock, stock_text = self._bs4_extract_stock(card)
            sku, mpn = self._bs4_extract_sku_mpn(card, title)
            image_url = self._bs4_extract_image(card)
            prod_url = self._canonicalize_url(raw_href) or self.base_url

            brand = ""
            brand_el = card.select_one(".brand, .manufacturer, [itemprop='brand']")
            if brand_el is not None:
                brand = _clean_text(brand_el.get_text(" ", strip=True))
            if not brand:
                brand = _clean_text(card.get("data-brand") or card.get("data-manufacturer") or "")

            raw_specs: Dict[str, Any] = {"source": "html_bs4"}
            if brand:
                raw_specs["brand"] = brand
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listing = self.make_listing(
                title=title,
                price_inr=price_inr,
                in_stock=in_stock,
                url=prod_url,
                sku=sku,
                category=category,
                raw_specs=raw_specs,
                mrp_inr=mrp_inr,
                stock_text=stock_text,
                image_url=image_url,
                vendor=brand,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)

        return listings

    # ------------------------------------------------------------------
    # HTML fallback — Pure-stdlib path (when HAS_BS4 is False)
    # ------------------------------------------------------------------

    @staticmethod
    def _select_stdlib_cards(root: _MiniNode) -> List[_MiniNode]:
        candidates = [n for n in root.iter_descendants() if n.has_any_class(_CARD_CLASSES)]
        if not candidates:
            return []
        cand_ids = {id(n) for n in candidates}

        leaf_cards: List[_MiniNode] = []
        for node in candidates:
            has_child_cand = any(id(desc) in cand_ids for desc in node.iter_descendants())
            if not has_child_cand:
                leaf_cards.append(node)

        leaf_counts: Dict[int, int] = {id(n): 0 for n in candidates}
        for leaf in leaf_cards:
            leaf_counts[id(leaf)] += 1
            parent = leaf.parent
            while parent is not None:
                pid = id(parent)
                if pid in leaf_counts:
                    leaf_counts[pid] += 1
                parent = parent.parent

        promoted: List[_MiniNode] = []
        seen_ids: Set[int] = set()
        for leaf in leaf_cards:
            chosen = leaf
            parent = leaf.parent
            while parent is not None:
                pid = id(parent)
                if pid in leaf_counts:
                    if leaf_counts[pid] == 1:
                        chosen = parent
                    else:
                        break
                parent = parent.parent
            if id(chosen) not in seen_ids:
                seen_ids.add(id(chosen))
                promoted.append(chosen)

        def _in_chrome(node: _MiniNode) -> bool:
            p = node.parent
            while p is not None:
                if p.tag in _NAV_CHROME_TAGS:
                    return True
                p = p.parent
            return False

        non_chrome = [n for n in promoted if not _in_chrome(n)]
        return non_chrome or promoted

    @staticmethod
    def _stdlib_pick_title_and_href(card: _MiniNode) -> Tuple[str, str]:
        link_node: Optional[_MiniNode] = None

        # Priority 1: a inside .product-entities-title, .caption h4, h4, .product-name, .title, .name, h3, h5
        def _has_ancestor_with(node: _MiniNode, *, tag: str = "", cls: str = "") -> bool:
            p = node.parent
            while p is not None and p is not card.parent:
                if tag and p.tag == tag:
                    return True
                if cls and p.has_class(cls):
                    return True
                p = p.parent
            return False

        all_anchors = [n for n in card.iter_descendants() if n.tag == "a"]

        priority_checks = (
            lambda a: _has_ancestor_with(a, cls="product-entities-title"),
            lambda a: _has_ancestor_with(a, cls="wd-entities-title"),
            lambda a: _has_ancestor_with(a, tag="h4") and _has_ancestor_with(a, cls="caption"),
            lambda a: _has_ancestor_with(a, tag="h4"),
            lambda a: _has_ancestor_with(a, cls="product-name"),
            lambda a: _has_ancestor_with(a, cls="title"),
            lambda a: _has_ancestor_with(a, cls="name"),
            lambda a: a.has_class("product-title"),
            lambda a: _has_ancestor_with(a, tag="h3") or _has_ancestor_with(a, tag="h5"),
        )
        for pred in priority_checks:
            for a in all_anchors:
                if pred(a):
                    link_node = a
                    break
            if link_node is not None:
                break

        title = ""
        href = ""
        if link_node is not None:
            href = link_node.get("href").strip()
            visible = link_node.get_text()
            attr_title = _clean_text(link_node.get("title"))
            if not visible:
                title = attr_title
            elif attr_title and (visible.endswith(("...", "…")) or attr_title.lower().startswith(visible.lower())):
                title = attr_title
            else:
                title = visible

        if not title:
            for n in card.iter_descendants():
                if n.tag in ("h4", "h3") or n.has_any_class(
                    ("product-entities-title", "wd-entities-title", "product-name", "title", "name")
                ):
                    txt = n.get_text()
                    if txt:
                        title = txt
                        break

        if not href:
            for a in all_anchors:
                cand = a.get("href").strip()
                if cand and not cand.startswith("#") and not cand.lower().startswith("javascript:"):
                    href = cand
                    break

        return title, href

    @staticmethod
    def _stdlib_extract_prices(card: _MiniNode) -> Tuple[float, float]:
        price_inr = 0.0
        mrp_inr = 0.0

        for n in card.iter_descendants():
            if price_inr <= 0 and (
                n.has_any_class(("price-new", "special-price", "sale-price", "ins")) or n.tag == "ins"
            ):
                price_inr = clean_price(n.get_text())
            if mrp_inr <= 0 and (
                n.has_any_class(("price-old", "old-price", "del")) or n.tag in ("del", "s")
            ):
                mrp_inr = clean_price(n.get_text())

        if price_inr <= 0:
            for n in card.iter_descendants():
                if n.has_any_class(("price", "product-price")) or n.get("itemprop").lower() == "price":
                    content_val = clean_price(n.get("content"))
                    if content_val > 0:
                        price_inr = content_val
                        break
                    text_no_old = n.get_text(exclude_classes={"price-old", "old-price", "price-tax", "del", "mr-off"})
                    extracted = _extract_prices_from_text(text_no_old)
                    if extracted:
                        price_inr = extracted[0]
                        if mrp_inr <= 0 and len(extracted) > 1 and extracted[1] > price_inr:
                            mrp_inr = extracted[1]
                        break

        if mrp_inr <= price_inr:
            mrp_inr = 0.0
        return price_inr, mrp_inr

    @staticmethod
    def _stdlib_extract_stock(card: _MiniNode) -> Tuple[bool, str]:
        if card.classes.intersection(_OOS_CLASSES):
            return False, "Out of Stock"

        for n in card.iter_descendants():
            if n.classes.intersection(_OOS_CLASSES):
                lbl = n.get_text()
                return False, lbl or "Out of Stock"

        for n in card.iter_descendants():
            if n.classes.intersection(_STOCK_LABEL_CLASSES):
                lbl = n.get_text()
                if not lbl:
                    continue
                if _OOS_TEXT_RE.search(lbl):
                    return False, lbl
                if _IN_STOCK_TEXT_RE.search(lbl):
                    return True, lbl

        for n in card.iter_descendants():
            is_btn = n.tag == "button" or (n.tag == "a" and n.has_class("btn")) or (
                n.tag == "input" and n.get("type").lower() in ("button", "submit")
            )
            if not is_btn:
                continue
            onclick = n.get("onclick").lower()
            btn_text = _clean_text(n.get_text() or n.get("value"))
            is_cart_btn = (
                "cart" in onclick
                or any("cart" in c or "buy" in c for c in n.classes)
                or "cart" in btn_text.lower()
                or "buy" in btn_text.lower()
                or "notify" in btn_text.lower()
                or "stock" in btn_text.lower()
            )
            if not is_cart_btn:
                continue
            is_disabled = (
                n.has_attr("disabled")
                or n.get("aria-disabled").lower() == "true"
                or n.has_class("disabled")
            )
            if is_disabled:
                return False, btn_text if _OOS_TEXT_RE.search(btn_text) else "Out of Stock"
            if _OOS_TEXT_RE.search(btn_text):
                return False, btn_text

        card_text = card.get_text()
        m = _OOS_TEXT_RE.search(card_text)
        if m:
            matched = m.group(0).strip()
            return False, "Out of Stock" if "out" in matched.lower() else matched.title()

        return True, "In Stock"

    @staticmethod
    def _stdlib_extract_sku_mpn(card: _MiniNode, title: str) -> Tuple[str, str]:
        sku = ""
        mpn = ""
        nodes = [card] + list(card.iter_descendants())

        for n in nodes:
            if not sku and n.get("data-sku"):
                sku = _clean_code_field(n.get("data-sku"))
            if not mpn and n.get("data-mpn"):
                mpn = _clean_code_field(n.get("data-mpn"))

        if not sku:
            for n in nodes:
                if n.has_any_class(("sku", "product-sku")) or n.get("itemprop").lower() == "sku":
                    sku = _clean_code_field(n.get("content") or n.get_text(), strip_label=True)
                    if sku:
                        break

        if not mpn:
            for n in nodes:
                if n.has_any_class(("mpn", "model", "product-model")) or n.get("itemprop").lower() == "mpn":
                    mpn = _clean_code_field(n.get("content") or n.get_text(), strip_label=True)
                    if mpn:
                        break

        if not sku:
            for n in nodes:
                pid = _clean_code_field(n.get("data-product-id") or n.get("data-id"))
                if pid:
                    sku = pid
                    break

        if not sku:
            for n in nodes:
                onclick = n.get("onclick")
                if onclick:
                    m = _CART_ADD_ID_RE.search(onclick)
                    if m:
                        sku = m.group(1)
                        break

        if not mpn:
            mpn = _extract_mpn_from_title(title)

        return sku, mpn

    def _stdlib_extract_image(self, card: _MiniNode) -> str:
        for n in card.iter_descendants():
            if n.tag != "img":
                continue
            for attr in ("data-src", "data-original", "data-lazy", "data-lazy-src", "src"):
                raw = n.get(attr)
                if raw:
                    norm = self._normalize_image_url(raw)
                    if norm:
                        return norm
        return ""

    def _parse_cards_stdlib(self, html_text: str, category: str) -> List[StoreListing]:
        parser = _MiniDOMParser()
        try:
            parser.feed(html_text)
            parser.close()
        except Exception:
            return []

        cards = self._select_stdlib_cards(parser.root)
        listings: List[StoreListing] = []

        for card in cards:
            title, raw_href = self._stdlib_pick_title_and_href(card)
            if not title:
                continue

            price_inr, mrp_inr = self._stdlib_extract_prices(card)
            if price_inr <= 0:
                continue

            in_stock, stock_text = self._stdlib_extract_stock(card)
            sku, mpn = self._stdlib_extract_sku_mpn(card, title)
            image_url = self._stdlib_extract_image(card)
            prod_url = self._canonicalize_url(raw_href) or self.base_url

            brand = _clean_text(card.get("data-brand") or card.get("data-manufacturer"))
            if not brand:
                for n in card.iter_descendants():
                    if n.has_any_class(("brand", "manufacturer")) or n.get("itemprop").lower() == "brand":
                        brand = n.get_text()
                        if brand:
                            break

            raw_specs: Dict[str, Any] = {"source": "html_stdlib"}
            if brand:
                raw_specs["brand"] = brand
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listing = self.make_listing(
                title=title,
                price_inr=price_inr,
                in_stock=in_stock,
                url=prod_url,
                sku=sku,
                category=category,
                raw_specs=raw_specs,
                mrp_inr=mrp_inr,
                stock_text=stock_text,
                image_url=image_url,
                vendor=brand,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)

        return listings

    # ------------------------------------------------------------------
    # Public category HTML parser & deduplication
    # ------------------------------------------------------------------

    def _merge_listing_metadata(self, existing: StoreListing, incoming: StoreListing) -> None:
        """Enrich a retained listing with any missing metadata from a duplicate node/card."""
        if existing.mrp_inr <= existing.price_inr and incoming.mrp_inr > existing.price_inr:
            existing.mrp_inr = incoming.mrp_inr
        if not existing.sku and incoming.sku:
            existing.sku = incoming.sku
        if not existing.mpn and incoming.mpn:
            existing.mpn = incoming.mpn
        if not existing.vendor and incoming.vendor:
            existing.vendor = incoming.vendor
        if not existing.image_url and incoming.image_url:
            existing.image_url = incoming.image_url
        if not self._is_product_url(existing.url) and self._is_product_url(incoming.url):
            existing.url = incoming.url
        for k, v in (incoming.raw_specs or {}).items():
            if v and not existing.raw_specs.get(k):
                existing.raw_specs[k] = v

    def _deduplicate(self, items: Iterable[StoreListing]) -> List[StoreListing]:
        deduped: List[StoreListing] = []
        by_url: Dict[str, StoreListing] = {}
        by_title: Dict[str, StoreListing] = {}

        for item in items:
            if not isinstance(item, StoreListing) or not item.is_valid():
                continue
            url_key = item.url.lower() if self._is_product_url(item.url) else ""
            title_key = _normalize_title_key(item.title)

            existing: Optional[StoreListing] = None
            if url_key and url_key in by_url:
                existing = by_url[url_key]
            elif title_key and title_key in by_title:
                existing = by_title[title_key]

            if existing is not None:
                self._merge_listing_metadata(existing, item)
                if url_key and url_key not in by_url:
                    by_url[url_key] = existing
                if title_key and title_key not in by_title:
                    by_title[title_key] = existing
                continue

            if url_key:
                by_url[url_key] = item
            if title_key:
                by_title[title_key] = item
            deduped.append(item)

        return deduped

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse an MDComputers category page into deduplicated ``StoreListing`` items.

        1. Primary extraction via JSON-LD (``Product``, ``@graph``, ``ItemList``).
        2. HTML fallback for MDComputers OpenCart product cards (BS4 or pure stdlib).
        3. Deduplicates by canonical URL or normalized title; never raises on bad HTML.
        """
        if not html_text or not isinstance(html_text, str):
            return []
        if _is_likely_blocked_html(html_text):
            return []

        cat_norm = str(category or "").strip().lower()
        combined: List[StoreListing] = []

        # 1. Primary: JSON-LD structured product extraction
        try:
            combined.extend(self._parse_jsonld_listings(html_text, cat_norm))
        except Exception:
            pass

        # 2. Fallback: OpenCart HTML product cards (BS4 when available, else stdlib)
        html_items: List[StoreListing] = []
        use_bs4 = bool(HAS_BS4 and _base.HAS_BS4)
        if use_bs4:
            try:
                html_items = self._parse_cards_bs4(html_text, cat_norm)
            except Exception:
                try:
                    html_items = self._parse_cards_stdlib(html_text, cat_norm)
                except Exception:
                    html_items = []
        else:
            try:
                html_items = self._parse_cards_stdlib(html_text, cat_norm)
            except Exception:
                html_items = []

        combined.extend(html_items)
        return self._deduplicate(combined)

    # ------------------------------------------------------------------
    # Category resolution & sync / async scraping
    # ------------------------------------------------------------------

    def _resolve_category_targets(
        self,
        categories: Optional[Sequence[str]] = None,
    ) -> List[Tuple[str, str]]:
        """Build ordered ``(category, absolute_url)`` targets honoring explicit config overrides."""
        cat_map: Dict[str, str] = dict(self.CATEGORY_PATHS)

        # Only add unknown categories from legacy seed_data config["category_urls"]
        # so updated live /catalog/... paths are not overwritten by stale redirects.
        cfg_urls = self.config.get("category_urls")
        if isinstance(cfg_urls, (list, tuple)):
            for entry in cfg_urls:
                if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                    raw_url, raw_cat = str(entry[0]).strip(), str(entry[1]).strip().lower()
                    if raw_url and raw_cat and raw_cat not in cat_map:
                        cat_map[raw_cat] = raw_url

        cfg_paths = self.config.get("category_paths")
        if isinstance(cfg_paths, dict):
            for k, v in cfg_paths.items():
                ck = str(k).strip().lower()
                cv = str(v).strip()
                if ck and cv:
                    cat_map[ck] = cv

        if categories is not None:
            requested = [str(c).strip().lower() for c in categories if str(c or "").strip()]
        else:
            requested = list(self.supported_categories) + [
                c for c in cat_map.keys() if c not in self.supported_categories
            ]

        targets: List[Tuple[str, str]] = []
        seen_cats: Set[str] = set()
        base = self.base_url.rstrip("/")

        for cat in requested:
            if cat in seen_cats or cat not in cat_map:
                continue
            seen_cats.add(cat)
            target = cat_map[cat].strip()
            if target.startswith(("http://", "https://")):
                url = target
            else:
                url = f"{base}/{target.lstrip('/')}"
            targets.append((cat, url))
        return targets

    def _to_absolute_url(self, target: str) -> str:
        t = target.strip()
        if t.startswith(("http://", "https://")):
            return t
        return f"{self.base_url.rstrip('/')}/{t.lstrip('/')}"

    def _extract_homepage_categories(self, html_text: str) -> Dict[str, str]:
        """Discover live OpenCart category URLs from homepage navigation links."""
        discovered: Dict[str, str] = {}
        if not html_text or _is_likely_blocked_html(html_text):
            return discovered
        base_host = urllib.parse.urlsplit(self.base_url).netloc.lower()
        for raw_href, raw_label in _ANCHOR_RE.findall(html_text):
            abs_url = self._canonicalize_url(raw_href)
            if not abs_url:
                continue
            parts = urllib.parse.urlsplit(abs_url)
            if parts.netloc.lower() != base_host:
                continue
            low_path = urllib.parse.unquote(parts.path).lower()
            low_query = urllib.parse.unquote(parts.query).lower()
            is_cat_link = (
                "/catalog/" in low_path
                or "route=product/category" in low_query
            )
            if not is_cat_link or "/product/" in low_path:
                continue
            label = _clean_text(re.sub(r"<[^>]+>", " ", raw_label)).lower()
            haystack = f"{low_path} {low_query} {label}"
            for cat, keywords in _NAV_CATEGORY_KEYWORDS:
                if cat in discovered:
                    continue
                if any(kw in haystack for kw in keywords):
                    discovered[cat] = abs_url
        return discovered

    def _discover_homepage_categories(self) -> Dict[str, str]:
        cached = getattr(self, "_discovered_categories", None)
        if isinstance(cached, dict):
            return cached
        discovered: Dict[str, str] = {}
        try:
            home_html = self.fetch_text(self.base_url.rstrip("/") + "/")
            discovered = self._extract_homepage_categories(home_html)
        except Exception:
            discovered = {}
        self._discovered_categories = discovered
        return discovered

    async def _adiscover_homepage_categories(self) -> Dict[str, str]:
        cached = getattr(self, "_discovered_categories", None)
        if isinstance(cached, dict):
            return cached
        discovered: Dict[str, str] = {}
        try:
            home_html = await self.afetch_text(self.base_url.rstrip("/") + "/")
            discovered = self._extract_homepage_categories(home_html)
        except Exception:
            discovered = {}
        self._discovered_categories = discovered
        return discovered

    @staticmethod
    def _is_blocked_exc(exc: Exception) -> bool:
        return isinstance(exc, HTTPStatusError) and exc.status_code in (401, 403, 429)

    def _fallback_urls_for_category(self, cat: str, primary_url: str, discovered: Dict[str, str]) -> List[str]:
        candidates: List[str] = []
        seen: Set[str] = {primary_url.rstrip("/").lower()}

        def _add(raw_target: str) -> None:
            if not raw_target:
                return
            abs_u = self._to_absolute_url(raw_target)
            key = abs_u.rstrip("/").lower()
            if key not in seen:
                seen.add(key)
                candidates.append(abs_u)

        if cat in discovered:
            _add(discovered[cat])
        for path in self.CATEGORY_FALLBACK_PATHS.get(cat, ()):
            _add(path)
        return candidates

    def _max_pages(self) -> int:
        try:
            return max(1, int(self.config.get("max_pages", 1) or 1))
        except (TypeError, ValueError):
            return 1

    def _scrape_url_pages(self, cat: str, url: str, max_pages: int) -> Tuple[List[StoreListing], bool]:
        """Scrape up to ``max_pages`` from ``url``; returns ``(listings, was_blocked)``."""
        items: List[StoreListing] = []
        cat_seen_urls: Set[str] = set()
        cat_seen_titles: Set[str] = set()
        blocked = False

        for page in range(1, max_pages + 1):
            params = {"page": page} if page > 1 else None
            try:
                html_text = self.fetch_text(url, params=params)
            except Exception as exc:
                if page == 1 and self._is_blocked_exc(exc):
                    blocked = True
                break
            if page == 1 and _is_likely_blocked_html(html_text):
                blocked = True
                break
            try:
                page_items = self.parse_category_html(html_text, cat)
            except Exception:
                break
            if not page_items:
                break

            added = 0
            for item in page_items:
                ukey = item.url.lower() if self._is_product_url(item.url) else ""
                tkey = _normalize_title_key(item.title)
                if (ukey and ukey in cat_seen_urls) or (tkey and tkey in cat_seen_titles):
                    continue
                if ukey:
                    cat_seen_urls.add(ukey)
                if tkey:
                    cat_seen_titles.add(tkey)
                items.append(item)
                added += 1

            if added == 0:
                break
        return items, blocked

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously scrape MDComputers categories; failures in one category never abort others."""
        targets = self._resolve_category_targets(categories)
        max_pages = self._max_pages()
        all_listings: List[StoreListing] = []

        for cat, url in targets:
            items, blocked = self._scrape_url_pages(cat, url, max_pages)
            if not items and not blocked:
                discovered = self._discover_homepage_categories()
                for fb_url in self._fallback_urls_for_category(cat, url, discovered):
                    fb_items, fb_blocked = self._scrape_url_pages(cat, fb_url, 1)
                    if fb_items:
                        items = fb_items
                        break
                    if fb_blocked:
                        break
            all_listings.extend(items)

        return self._deduplicate(all_listings)

    async def _ascrape_url_pages(self, cat: str, url: str, max_pages: int) -> Tuple[List[StoreListing], bool]:
        cat_listings: List[StoreListing] = []
        cat_seen_urls: Set[str] = set()
        cat_seen_titles: Set[str] = set()
        blocked = False

        for page in range(1, max_pages + 1):
            params = {"page": page} if page > 1 else None
            try:
                html_text = await self.afetch_text(url, params=params)
            except Exception as exc:
                if page == 1 and self._is_blocked_exc(exc):
                    blocked = True
                break
            if page == 1 and _is_likely_blocked_html(html_text):
                blocked = True
                break
            try:
                page_items = self.parse_category_html(html_text, cat)
            except Exception:
                break
            if not page_items:
                break

            added = 0
            for item in page_items:
                ukey = item.url.lower() if self._is_product_url(item.url) else ""
                tkey = _normalize_title_key(item.title)
                if (ukey and ukey in cat_seen_urls) or (tkey and tkey in cat_seen_titles):
                    continue
                if ukey:
                    cat_seen_urls.add(ukey)
                if tkey:
                    cat_seen_titles.add(tkey)
                cat_listings.append(item)
                added += 1

            if added == 0:
                break

        return cat_listings, blocked

    async def _ascrape_category(self, cat: str, url: str, max_pages: int) -> List[StoreListing]:
        items, blocked = await self._ascrape_url_pages(cat, url, max_pages)
        if not items and not blocked:
            discovered = await self._adiscover_homepage_categories()
            for fb_url in self._fallback_urls_for_category(cat, url, discovered):
                fb_items, fb_blocked = await self._ascrape_url_pages(cat, fb_url, 1)
                if fb_items:
                    items = fb_items
                    break
                if fb_blocked:
                    break
        return items

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Asynchronously scrape MDComputers categories with per-category fault isolation."""
        targets = self._resolve_category_targets(categories)
        max_pages = self._max_pages()
        if not targets:
            return []

        tasks = [self._ascrape_category(cat, url, max_pages) for cat, url in targets]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        all_listings: List[StoreListing] = []
        for res in results:
            if isinstance(res, list):
                all_listings.extend(res)
        return self._deduplicate(all_listings)
