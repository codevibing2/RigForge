"""Vedant Computers (vedantcomputers.com) store scraper plugin for RigForge.

Supports OpenCart / Journal 3 category pages via:
1. Primary Schema.org JSON-LD extraction (``extract_jsonld_products``).
2. HTML product card fallback using BeautifulSoup (when available) or a
   pure-stdlib ``html.parser`` DOM fallback for zero-dependency ``.pyz`` builds.
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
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

logger = logging.getLogger(__name__)

# Tracking query parameters stripped when canonicalizing product URLs.
_TRACKING_QUERY_KEYS: Set[str] = {
    "fbclid",
    "gclid",
    "yclid",
    "mc_cid",
    "mc_eid",
    "srsltid",
}

# Void HTML5 elements that do not push onto the stdlib DOM parser stack.
_VOID_HTML_TAGS: Set[str] = {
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

# Classes identifying OpenCart / Journal 3 / modern Retrina product cards or grids.
_CARD_CLASSES: Tuple[str, ...] = (
    "product-layout",
    "product-thumb",
    "product-item",
    "product-grid-item",
    "product-wrapper",
    "product-grid",
)
_INNER_CARD_CLASSES: Set[str] = {
    "product-layout",
    "product-thumb",
    "product-item",
    "product-grid-item",
    "product-wrapper",
}
_NAV_CHROME_TAGS: Set[str] = {"header", "nav", "footer"}

# Explicit out-of-stock CSS classes / text signals.
_OOS_CLASSES: Set[str] = {
    "product-label-out-of-stock",
    "label-out-of-stock",
    "out-of-stock",
    "out_of_stock",
    "outofstock",
    "sold-out",
    "soldout",
    "no-stock",
    "stock-out",
}
_OOS_TEXT_RE = re.compile(
    r"\b(out\s+of\s+stock|sold\s+out|notify\s+me|currently\s+unavailable|temporarily\s+unavailable)\b",
    flags=re.IGNORECASE,
)
_CF_TITLE_RE = re.compile(
    r"<title[^>]*>[^<]*(?:just\s+a\s+moment|one\s+moment,\s*please|attention\s+required|access\s+denied|403\s+forbidden|cloudflare)[^<]*</title>",
    flags=re.IGNORECASE,
)
_CF_MARKER_RE = re.compile(
    r"(?:cf-browser-verification|/cdn-cgi/challenge-platform|__cf_chl_opt|enable\s+javascript\s+and\s+cookies\s+to\s+continue|imunify360|access\s+denied\s+by\s+imunify360|wsidchk)",
    flags=re.IGNORECASE,
)
_IMUNIFY_MARKER_RE = re.compile(
    r"(?:imunify360|one\s+moment,\s*please|wsidchk|/z0f76a1d14fd21a8fb5fd0d03e0fdc3d3cedae52f)",
    flags=re.IGNORECASE,
)
_BROWSER_HTML_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,image/apng,*/*;q=0.8"
)
_ANCHOR_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    flags=re.IGNORECASE | re.DOTALL,
)
_NAV_CATEGORY_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("cpu", ("processor", "processors", "cpu")),
    ("gpu", ("graphics-card", "graphic-card", "graphics card", "gpu")),
    ("motherboard", ("motherboard", "motherboards")),
    ("ram", ("memory", "/ram", "memory-ram")),
    ("storage", ("storage", "solid-state", "ssd", "nvme")),
    ("psu", ("power-supply", "power supply", "smps", "psu")),
    ("case", ("cabinet", "pc-case", "chassis")),
    ("cooler", ("fans-and-cooling", "cpu-cooler", "cooling", "liquid-cooler")),
    ("monitor", ("monitor", "monitors")),
)

# Spec tokens that appear in parentheses in titles but are NOT manufacturer part numbers.
_NON_MPN_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:DDR[345]|GDDR\dX?|AM[45]|LGA\d{4}|ATX|MATX|EATX|ITX|SFX|PCIE\d?)$", re.IGNORECASE),
    re.compile(r"^(?:RTX|GTX|RX|ARC)\s*\d{3,4}(?:TI|XT|XTX|GRE|SUPER)?$", re.IGNORECASE),
    re.compile(r"^\d{1,4}(?:GB|TB|MB|MHZ|GHZ|MTS|HZ|MM|W|RPM|DB|DBA|MS|FPS|PIN|V|IN|INCH|CORE|CORES)$", re.IGNORECASE),
    re.compile(r"^(?:1X|2X|4X)\d{1,3}GB$", re.IGNORECASE),
    re.compile(r"^(?:CL\d{2}|GEN[345]|WIFI\s*\dE?|USB\d[\d.]*|HDMI\d[\d.]*|DP\d[\d.]*|M\.?2|NVME|SATA|REV\.?\s*[\d.]+|V\d+)$", re.IGNORECASE),
    re.compile(r"^(?:1080P|1440P|2160P|4K|8K|QHD|FHD|UHD|UWQHD)$", re.IGNORECASE),
)
_PAREN_TOKEN_RE = re.compile(r"\(([A-Za-z0-9][A-Za-z0-9._/\-]{3,35})\)")
_CURRENCY_AMOUNT_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)", flags=re.IGNORECASE)
_EX_TAX_RE = re.compile(r"ex\s*tax\s*:.*$", flags=re.IGNORECASE | re.DOTALL)
_CART_ADD_ID_RE = re.compile(r"cart\.add\(\s*['\"]?(\d+)['\"]?")
_LABEL_PREFIX_RE = re.compile(r"^(?:model|sku|product\s*code|mpn|brand)\s*[:\-]\s*", flags=re.IGNORECASE)


def _clean_text(raw: Any) -> str:
    if raw is None:
        return ""
    text = html.unescape(str(raw))
    return re.sub(r"\s+", " ", text).strip()


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _is_plausible_mpn(token: str) -> bool:
    cleaned = token.strip()
    compact = re.sub(r"[^A-Za-z0-9]+", "", cleaned).upper()
    if len(compact) < 5 or len(compact) > 32:
        return False
    has_alpha = any(ch.isalpha() for ch in compact)
    has_digit = any(ch.isdigit() for ch in compact)
    if not (has_alpha and has_digit):
        # Allow hyphenated numeric codes like 100-100001084 if sufficiently long
        if not (has_digit and "-" in cleaned and len(compact) >= 8):
            return False
    for pat in _NON_MPN_PATTERNS:
        if pat.match(compact) or pat.match(cleaned):
            return False
    if re.match(r"^(?:RYZEN|CORE|INTEL|AMD)\d+[A-Z0-9]*$", compact):
        return False
    return True


def _extract_parenthesized_mpn(title: str) -> str:
    """Extract a manufacturer part number from parentheses in a product title."""
    if not title:
        return ""
    candidates = _PAREN_TOKEN_RE.findall(title)
    # Prefer the rightmost plausible MPN (OpenCart titles usually append (MPN) at the end).
    for token in reversed(candidates):
        if _is_plausible_mpn(token):
            return token.strip()
    return ""


def _parse_availability(raw_availability: Any) -> Tuple[Optional[bool], str]:
    """Map schema.org availability values to (in_stock, stock_text)."""
    if raw_availability is None:
        return None, ""
    text = str(raw_availability).strip()
    if not text:
        return None, ""
    lower = text.lower()
    if any(
        marker in lower
        for marker in (
            "outofstock",
            "out_of_stock",
            "out of stock",
            "soldout",
            "sold out",
            "discontinued",
            "unavailable",
            "backorder",
        )
    ):
        return False, "Out of Stock"
    if "preorder" in lower or "pre-order" in lower:
        return False, "Pre-Order"
    if any(
        marker in lower
        for marker in ("instock", "in_stock", "in stock", "limitedavailability", "onlineonly", "instoreonly")
    ):
        return True, "In Stock"
    return None, ""


class _MiniNode:
    """Lightweight DOM node built via stdlib ``html.parser.HTMLParser``."""

    __slots__ = ("tag", "attrs", "classes", "children", "text_parts", "parent")

    def __init__(
        self,
        tag: str,
        attrs: Optional[Dict[str, str]] = None,
        parent: Optional["_MiniNode"] = None,
    ) -> None:
        self.tag: str = tag.lower()
        self.attrs: Dict[str, str] = attrs or {}
        raw_cls = self.attrs.get("class", "")
        self.classes: Set[str] = {c.lower() for c in raw_cls.split() if c}
        self.children: List["_MiniNode"] = []
        self.text_parts: List[str] = []
        self.parent: Optional["_MiniNode"] = parent

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name.lower(), default)

    def has_attr(self, name: str) -> bool:
        return name.lower() in self.attrs

    def has_class(self, class_name: str) -> bool:
        return class_name.lower() in self.classes

    def has_any_class(self, class_names: Iterable[str]) -> bool:
        return any(c.lower() in self.classes for c in class_names)

    def iter_descendants(self) -> Iterable["_MiniNode"]:
        stack = list(reversed(self.children))
        while stack:
            node = stack.pop()
            yield node
            if node.children:
                stack.extend(reversed(node.children))

    def find_all(
        self,
        *,
        tag: Optional[str] = None,
        class_name: Optional[str] = None,
        classes: Optional[Iterable[str]] = None,
    ) -> List["_MiniNode"]:
        target_tag = tag.lower() if tag else None
        target_cls = class_name.lower() if class_name else None
        target_set = {c.lower() for c in classes} if classes else None
        out: List["_MiniNode"] = []
        for node in self.iter_descendants():
            if target_tag and node.tag != target_tag:
                continue
            if target_cls and target_cls not in node.classes:
                continue
            if target_set and not (node.classes & target_set):
                continue
            out.append(node)
        return out

    def find_first(
        self,
        *,
        tag: Optional[str] = None,
        class_name: Optional[str] = None,
        classes: Optional[Iterable[str]] = None,
    ) -> Optional["_MiniNode"]:
        target_tag = tag.lower() if tag else None
        target_cls = class_name.lower() if class_name else None
        target_set = {c.lower() for c in classes} if classes else None
        for node in self.iter_descendants():
            if target_tag and node.tag != target_tag:
                continue
            if target_cls and target_cls not in node.classes:
                continue
            if target_set and not (node.classes & target_set):
                continue
            return node
        return None

    def get_text(self, exclude_classes: Optional[Set[str]] = None) -> str:
        parts: List[str] = []
        excl = exclude_classes or set()

        def _walk(node: "_MiniNode") -> None:
            if node.tag in ("script", "style", "noscript"):
                return
            if excl and (node.classes & excl):
                return
            for part in node.text_parts:
                parts.append(part)
            for child in node.children:
                _walk(child)

        _walk(self)
        return _clean_text(" ".join(parts))


class _MiniDOMBuilder(HTMLParser):
    """Pure-stdlib HTML parser producing a fault-tolerant ``_MiniNode`` tree."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _MiniNode("document")
        self._stack: List[_MiniNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_dict: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_dict[k.lower()] = "" if v is None else v
        parent = self._stack[-1]
        node = _MiniNode(tag_l, attr_dict, parent=parent)
        parent.children.append(node)
        if tag_l not in _VOID_HTML_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_dict: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_dict[k.lower()] = "" if v is None else v
        parent = self._stack[-1]
        node = _MiniNode(tag_l, attr_dict, parent=parent)
        parent.children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_l:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data and self._stack:
            self._stack[-1].text_parts.append(data)

    @classmethod
    def parse(cls, html_text: str) -> _MiniNode:
        builder = cls()
        try:
            builder.feed(html_text)
            builder.close()
        except Exception:
            pass
        return builder.root


class VedantScraper(BaseScraper):
    """Store scraper plugin for Vedant Computers (OpenCart / Journal 3)."""

    store_id = "vedant"
    retailer_name = "Vedant Computers"
    base_url = "https://www.vedantcomputers.com"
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
        "cpu": "/pc-components/processor",
        "gpu": "/pc-components/graphics-cards",
        "motherboard": "/pc-components/motherboard",
        "ram": "/pc-components/memory",
        "storage": "/pc-components/storage",
        "psu": "/pc-components/power-supply",
        "case": "/pc-components/cabinet",
        "cooler": "/pc-components/fans-and-cooling",
        "monitor": "/pc-components/monitor",
    }

    CATEGORY_FALLBACK_PATHS: Dict[str, Tuple[str, ...]] = {
        "cpu": (
            "/processor",
            "/index.php?route=product/category&path=59_61",
            "/index.php?route=product/search&search=processor",
        ),
        "gpu": (
            "/pc-components/graphics-card",
            "/graphics-cards",
            "/index.php?route=product/category&path=59_62",
            "/index.php?route=product/search&search=graphics+card",
        ),
        "motherboard": (
            "/motherboard",
            "/index.php?route=product/category&path=59_63",
            "/index.php?route=product/search&search=motherboard",
        ),
        "ram": (
            "/pc-components/ram",
            "/memory",
            "/index.php?route=product/category&path=59_64",
            "/index.php?route=product/search&search=ddr5+ram",
        ),
        "storage": (
            "/pc-components/storage/solid-state-drive",
            "/pc-components/ssd",
            "/index.php?route=product/category&path=59_65",
            "/index.php?route=product/search&search=nvme+ssd",
        ),
        "psu": (
            "/pc-components/smps",
            "/power-supply",
            "/index.php?route=product/category&path=59_66",
            "/index.php?route=product/search&search=power+supply",
        ),
        "case": (
            "/pc-components/pc-case",
            "/cabinet",
            "/index.php?route=product/category&path=59_67",
            "/index.php?route=product/search&search=cabinet",
        ),
        "cooler": (
            "/pc-components/fans-and-cooling/cpu-cooler",
            "/pc-components/cpu-cooler",
            "/index.php?route=product/category&path=59_68",
            "/index.php?route=product/search&search=cpu+cooler",
        ),
        "monitor": (
            "/monitors",
            "/index.php?route=product/category&path=59_69",
            "/index.php?route=product/search&search=monitor",
        ),
    }

    def __init__(self, config: Optional[Dict[str, Any]] = None, **kwargs: Any) -> None:
        super().__init__(config=config, **kwargs)
        cfg_base = str(self.config.get("base_url") or "").strip()
        if cfg_base.startswith(("http://", "https://")):
            self.base_url = cfg_base.rstrip("/")
        self._session_cookie = str(
            self.config.get("cookie") or os.environ.get("RIGFORGE_VEDANT_COOKIE", "")
        ).strip()
        self._pinned_user_agent = str(
            self.config.get("user_agent") or os.environ.get("RIGFORGE_VEDANT_USER_AGENT", "")
        ).strip()
        self._last_block_reason: str = ""

    def build_headers(
        self,
        extra_headers: Optional[Dict[str, str]] = None,
        *,
        accept: Optional[str] = None,
        rotate_ua: bool = True,
    ) -> Dict[str, str]:
        """Build browser-consistent HTML headers and attach optional user-supplied session cookies."""
        use_rotate = rotate_ua and not self._pinned_user_agent
        headers = super().build_headers(
            extra_headers,
            accept=accept or _BROWSER_HTML_ACCEPT,
            rotate_ua=use_rotate,
        )
        if self._pinned_user_agent:
            headers["User-Agent"] = self._pinned_user_agent
        if headers.get("Referer") and headers.get("Sec-Fetch-Site", "").lower() == "none":
            headers["Sec-Fetch-Site"] = "same-origin"
        if self._session_cookie and not any(k.lower() == "cookie" for k in headers):
            headers["Cookie"] = self._session_cookie
        return headers

    # ------------------------------------------------------------------
    # URL, image & price normalization helpers
    # ------------------------------------------------------------------

    def _canonicalize_url(self, raw_url: Any) -> str:
        """Resolve relative URLs and strip tracking params (utm_*) and #fragments."""
        if not raw_url:
            return ""
        text = _clean_text(raw_url)
        if not text:
            return ""
        lower = text.lower()
        if lower.startswith(("javascript:", "mailto:", "tel:", "#")):
            return ""

        base = self.base_url.rstrip("/") + "/"
        resolved = urllib.parse.urljoin(base, text)
        parsed = urllib.parse.urlsplit(resolved)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return ""

        filtered_params = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_KEYS
        ]
        clean_query = urllib.parse.urlencode(filtered_params)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, clean_query, ""))

    def _normalize_image_url(self, raw_image: Any) -> str:
        """Extract and resolve a product image URL from JSON-LD or HTML attributes."""
        candidate = ""
        if isinstance(raw_image, str):
            candidate = raw_image.strip()
        elif isinstance(raw_image, list):
            for item in raw_image:
                resolved = self._normalize_image_url(item)
                if resolved:
                    return resolved
            return ""
        elif isinstance(raw_image, dict):
            for key in ("url", "contentUrl", "src"):
                val = raw_image.get(key)
                if val:
                    resolved = self._normalize_image_url(val)
                    if resolved:
                        return resolved
            return ""

        if not candidate:
            return ""
        # Handle srcset strings like "https://.../img.jpg 1x, https://.../img2.jpg 2x"
        if "," in candidate and " " in candidate:
            first_entry = candidate.split(",", 1)[0].strip()
            candidate = first_entry.split()[0] if first_entry else ""
        if not candidate or candidate.lower().startswith("data:image"):
            return ""
        base = self.base_url.rstrip("/") + "/"
        resolved = urllib.parse.urljoin(base, html.unescape(candidate))
        parsed = urllib.parse.urlsplit(resolved)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return ""
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))

    @staticmethod
    def _extract_prices_from_text(text: str) -> Tuple[float, float]:
        """Extract (price_inr, mrp_inr) from a generic OpenCart .price text block."""
        cleaned = _EX_TAX_RE.sub("", _clean_text(text))
        if not cleaned:
            return 0.0, 0.0
        matches = _CURRENCY_AMOUNT_RE.findall(cleaned)
        amounts: List[float] = []
        for token in matches:
            val = clean_price(token)
            if val > 0:
                amounts.append(val)
        if not amounts:
            single = clean_price(cleaned)
            return (single, 0.0) if single > 0 else (0.0, 0.0)
        if len(amounts) == 1:
            return amounts[0], 0.0
        low = min(amounts)
        high = max(amounts)
        return low, (high if high > low else 0.0)

    @staticmethod
    def _is_blocked_html(html_text: str) -> bool:
        """Detect Cloudflare / WAF interstitial challenge pages with no product markup."""
        if not (_CF_TITLE_RE.search(html_text) or _CF_MARKER_RE.search(html_text)):
            return False
        # Guard against false positives on legitimate Cloudflare-fronted OpenCart pages.
        lower = html_text.lower()
        has_product_hints = (
            "application/ld+json" in lower
            or "product-layout" in lower
            or "product-thumb" in lower
            or "product-item" in lower
            or "product-grid-item" in lower
        )
        return not has_product_hints

    # ------------------------------------------------------------------
    # Primary parser: Schema.org JSON-LD
    # ------------------------------------------------------------------

    def _extract_jsonld_offer(
        self, prod: Dict[str, Any]
    ) -> Tuple[float, float, bool, str, str, str]:
        """Parse single/list Offer or AggregateOffer nodes from a JSON-LD Product."""
        raw_offers = prod.get("offers")
        offer_nodes: List[Dict[str, Any]] = []
        aggregate_high = 0.0
        aggregate_avail: Tuple[Optional[bool], str] = (None, "")

        def _collect(node: Any) -> None:
            nonlocal aggregate_high, aggregate_avail
            if isinstance(node, list):
                for item in node:
                    _collect(item)
            elif isinstance(node, dict):
                node_type = str(node.get("@type", "")).lower()
                if "aggregateoffer" in node_type:
                    hp = clean_price(node.get("highPrice"))
                    if hp > aggregate_high:
                        aggregate_high = hp
                    avail = _parse_availability(node.get("availability"))
                    if avail[0] is not None and aggregate_avail[0] is None:
                        aggregate_avail = avail
                nested = node.get("offers")
                offer_nodes.append(node)
                if nested is not None and nested is not node:
                    _collect(nested)

        if raw_offers is not None:
            _collect(raw_offers)

        parsed_offers: List[Tuple[float, float, Optional[bool], str, str, str]] = []
        for off in offer_nodes:
            price = clean_price(off.get("price"))
            if price <= 0:
                price = clean_price(off.get("lowPrice"))

            mrp = clean_price(off.get("highPrice"))
            if mrp <= 0:
                mrp = clean_price(off.get("priceBeforeDiscount"))

            price_spec = off.get("priceSpecification")
            specs_list = price_spec if isinstance(price_spec, list) else ([price_spec] if isinstance(price_spec, dict) else [])
            for spec in specs_list:
                if not isinstance(spec, dict):
                    continue
                spec_price = clean_price(spec.get("price"))
                spec_type = str(spec.get("priceType") or spec.get("@type") or "").lower()
                if any(tag in spec_type for tag in ("listprice", "srp", "mrp", "strikethrough")):
                    if spec_price > mrp:
                        mrp = spec_price
                elif price <= 0 and spec_price > 0:
                    price = spec_price

            if price <= 0:
                continue

            avail_bool, avail_text = _parse_availability(off.get("availability"))
            off_url = self._canonicalize_url(off.get("url"))
            off_sku = _clean_text(off.get("sku"))
            parsed_offers.append((price, mrp, avail_bool, avail_text, off_url, off_sku))

        if not parsed_offers:
            return 0.0, 0.0, True, "In Stock", "", ""

        # Prefer the lowest-priced in-stock offer; fall back to lowest-priced offer overall.
        in_stock_offers = [o for o in parsed_offers if o[2] is not False]
        chosen = min(in_stock_offers or parsed_offers, key=lambda item: item[0])
        price_inr, mrp_inr, avail_bool, avail_text, off_url, off_sku = chosen

        if mrp_inr <= price_inr and aggregate_high > price_inr:
            mrp_inr = aggregate_high
        if mrp_inr <= price_inr:
            mrp_inr = 0.0

        if avail_bool is None:
            avail_bool, avail_text = aggregate_avail
        in_stock = True if avail_bool is None else avail_bool
        stock_text = avail_text or ("In Stock" if in_stock else "Out of Stock")
        return price_inr, mrp_inr, in_stock, stock_text, off_url, off_sku

    def _parse_jsonld(self, html_text: str, category: str) -> List[StoreListing]:
        listings: List[StoreListing] = []
        products = extract_jsonld_products(html_text)
        for prod in products:
            if not isinstance(prod, dict):
                continue
            title = _clean_text(prod.get("name"))
            if not title:
                continue

            price_inr, mrp_inr, in_stock, stock_text, off_url, off_sku = self._extract_jsonld_offer(prod)
            if price_inr <= 0:
                continue

            url = self._canonicalize_url(prod.get("url")) or off_url
            if not url:
                node_id = prod.get("@id")
                if isinstance(node_id, str) and (node_id.startswith("http") or node_id.startswith("/")):
                    url = self._canonicalize_url(node_id)

            raw_brand = prod.get("brand")
            if isinstance(raw_brand, dict):
                vendor = _clean_text(raw_brand.get("name"))
            elif isinstance(raw_brand, list) and raw_brand:
                first_b = raw_brand[0]
                vendor = _clean_text(first_b.get("name") if isinstance(first_b, dict) else first_b)
            else:
                vendor = _clean_text(raw_brand)

            sku = _clean_text(prod.get("sku")) or off_sku or _clean_text(prod.get("productID"))
            mpn = _clean_text(prod.get("mpn")) or _clean_text(prod.get("model"))
            if not mpn:
                mpn = _extract_parenthesized_mpn(title)

            image_url = self._normalize_image_url(prod.get("image"))
            raw_specs: Dict[str, Any] = {}
            if mpn:
                raw_specs["mpn"] = mpn
            if vendor:
                raw_specs["brand"] = vendor

            listing = self.make_listing(
                title=title,
                price_inr=price_inr,
                in_stock=in_stock,
                url=url or self.base_url,
                sku=sku,
                category=category,
                raw_specs=raw_specs,
                mrp_inr=mrp_inr,
                stock_text=stock_text,
                image_url=image_url,
                vendor=vendor,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # Fallback parser A: BeautifulSoup (via BaseScraper.parse_html)
    # ------------------------------------------------------------------

    @staticmethod
    def _bs4_select_cards(soup: Any) -> List[Any]:
        """Select leaf-most OpenCart/Journal3 product cards without wrapper duplication."""
        candidates = soup.select(
            ".product-layout, .product-thumb, .product-item, .product-grid-item, .product-wrapper, .product-grid"
        )
        if not candidates:
            return []

        selected: List[Any] = []
        selected_ids: Set[int] = set()

        for el in candidates:
            el_classes = {str(c).lower() for c in (el.get("class") or [])}
            inner_cards = el.select(
                ".product-layout, .product-thumb, .product-item, .product-grid-item, .product-wrapper"
            )
            # Skip grid wrappers that contain child product cards.
            if "product-grid" in el_classes and not (el_classes & _INNER_CARD_CLASSES) and inner_cards:
                continue
            # Skip outer containers wrapping multiple distinct product cards.
            if len(inner_cards) > 1:
                continue
            # Skip inner .product-thumb if its enclosing .product-layout was already kept.
            ancestor_selected = False
            parent = el.parent
            while parent is not None:
                if id(parent) in selected_ids:
                    ancestor_selected = True
                    break
                parent = getattr(parent, "parent", None)
            if ancestor_selected:
                continue

            selected.append(el)
            selected_ids.add(id(el))

        non_chrome = [
            el for el in selected
            if not any(getattr(p, "name", "") in _NAV_CHROME_TAGS for p in el.parents)
        ]
        return non_chrome or selected

    def _parse_card_bs4(self, card: Any, category: str) -> Optional[StoreListing]:
        title = ""
        raw_href = ""

        for selector in (
            ".caption .name a",
            ".name a",
            ".product-entities-title a",
            ".wd-entities-title a",
            ".caption h4 a",
            "h4 a",
            ".product-title a",
            "h3 a",
            ".title a",
        ):
            el = card.select_one(selector)
            if el is not None:
                title = _clean_text(el.get_text(" ", strip=True)) or _clean_text(el.get("title"))
                raw_href = str(el.get("href") or "").strip()
                if title:
                    break

        if not title:
            for selector in (
                ".caption .name",
                ".name",
                ".product-entities-title",
                ".wd-entities-title",
                "h4",
                ".product-title",
                "h3",
            ):
                el = card.select_one(selector)
                if el is not None:
                    title = _clean_text(el.get_text(" ", strip=True))
                    if title:
                        break

        if not title:
            return None

        if not raw_href:
            for link in card.select(".image a[href], a[href]"):
                href_cand = str(link.get("href") or "").strip()
                if href_cand and not href_cand.lower().startswith(("javascript:", "#", "mailto:")):
                    raw_href = href_cand
                    break

        url = self._canonicalize_url(raw_href)

        # Prices: .price-new (sale) vs .price-old (MRP), fallback .price (excluding .price-tax)
        price_new_el = card.select_one(".price-new, .price-special, .ins .amount, .ins, ins .amount, ins")
        price_old_el = card.select_one(".price-old, .old-price, .del .amount, .del, del .amount, del")
        price_normal_el = card.select_one(".price-normal, .price-regular")

        price_inr = clean_price(price_new_el.get_text(" ", strip=True)) if price_new_el is not None else 0.0
        mrp_inr = clean_price(price_old_el.get_text(" ", strip=True)) if price_old_el is not None else 0.0

        if price_inr <= 0 and price_normal_el is not None:
            price_inr = clean_price(price_normal_el.get_text(" ", strip=True))

        if price_inr <= 0:
            price_container = card.select_one(".price")
            if price_container is not None:
                # Collect text excluding .price-tax nodes without mutating soup in-place.
                tax_nodes = set(id(t) for t in price_container.select(".price-tax"))
                parts: List[str] = []
                for desc in price_container.descendants:
                    if isinstance(desc, str):
                        p = desc.parent
                        in_tax = False
                        while p is not None and p is not price_container:
                            if id(p) in tax_nodes:
                                in_tax = True
                                break
                            p = getattr(p, "parent", None)
                        if not in_tax:
                            parts.append(desc)
                parsed_p, parsed_mrp = self._extract_prices_from_text(" ".join(parts))
                price_inr = parsed_p
                if mrp_inr <= 0 and parsed_mrp > price_inr:
                    mrp_inr = parsed_mrp

        if price_inr <= 0:
            return None
        if mrp_inr <= price_inr:
            mrp_inr = 0.0

        # Stock status
        in_stock = True
        stock_text = "In Stock"
        card_classes = {str(c).lower() for c in (card.get("class") or [])}
        if card_classes & _OOS_CLASSES:
            in_stock = False
            stock_text = "Out of Stock"

        if in_stock:
            oos_el = card.select_one(
                ".product-label-out-of-stock, .label-out-of-stock, .out-of-stock, .outofstock, .sold-out, .stock-out"
            )
            if oos_el is not None:
                in_stock = False
                stock_text = _clean_text(oos_el.get_text(" ", strip=True)) or "Out of Stock"

        if in_stock:
            for btn in card.select("button, .btn-cart, .button-cart, a.btn-cart"):
                btn_classes = {str(c).lower() for c in (btn.get("class") or [])}
                btn_text = _clean_text(btn.get_text(" ", strip=True))
                is_cart_btn = (
                    "btn-cart" in btn_classes
                    or "button-cart" in btn_classes
                    or "cart" in str(btn.get("onclick") or "").lower()
                    or "cart" in btn_text.lower()
                    or "notify" in btn_text.lower()
                    or "stock" in btn_text.lower()
                )
                if not is_cart_btn:
                    continue
                disabled_attr = btn.has_attr("disabled") or str(btn.get("aria-disabled") or "").lower() == "true"
                if disabled_attr or ("disabled" in btn_classes) or (btn_classes & _OOS_CLASSES):
                    in_stock = False
                    stock_text = btn_text or "Out of Stock"
                    break
                if _OOS_TEXT_RE.search(btn_text):
                    in_stock = False
                    stock_text = btn_text or "Out of Stock"
                    break

        if in_stock:
            card_text = _clean_text(card.get_text(" ", strip=True))
            m_oos = _OOS_TEXT_RE.search(card_text)
            if m_oos:
                in_stock = False
                stock_text = m_oos.group(1).title()

        # SKU, MPN & Vendor (Brand)
        sku = ""
        mpn = ""
        vendor = ""

        for attr_name in ("data-sku", "data-product-sku", "data-product-id", "data-id"):
            val = _clean_text(card.get(attr_name))
            if val:
                sku = val
                break
        mpn = _clean_text(card.get("data-mpn")) or _clean_text(card.get("data-model"))

        if not sku:
            for sub in card.select("[data-sku], [data-product-sku], [data-product-id]"):
                for attr_name in ("data-sku", "data-product-sku", "data-product-id"):
                    val = _clean_text(sub.get(attr_name))
                    if val:
                        sku = val
                        break
                if sku:
                    break

        # Journal 3 .stat-2 (Model) & .stat-1 (Brand)
        stat2_spans = card.select(".stat-2 span")
        for sp in stat2_spans:
            sp_classes = {str(c).lower() for c in (sp.get("class") or [])}
            if "stats-label" in sp_classes:
                continue
            val = _LABEL_PREFIX_RE.sub("", _clean_text(sp.get_text(" ", strip=True))).strip()
            if val:
                if not sku:
                    sku = val
                if not mpn:
                    mpn = val
                break

        for selector in (".sku", ".product-sku", ".model", ".product-model"):
            el = card.select_one(selector)
            if el is not None:
                val = _LABEL_PREFIX_RE.sub("", _clean_text(el.get_text(" ", strip=True))).strip()
                if val:
                    if not sku:
                        sku = val
                    if selector in (".model", ".product-model") and not mpn:
                        mpn = val

        if not sku:
            for el in card.select("[onclick]"):
                m_cart = _CART_ADD_ID_RE.search(str(el.get("onclick") or ""))
                if m_cart:
                    sku = m_cart.group(1)
                    break

        if not mpn:
            mpn = _extract_parenthesized_mpn(title)

        for selector in (".stat-1 a", ".brand a", ".manufacturer a", ".stat-1 span"):
            el = card.select_one(selector)
            if el is not None:
                el_classes = {str(c).lower() for c in (el.get("class") or [])}
                if "stats-label" in el_classes:
                    continue
                val = _LABEL_PREFIX_RE.sub("", _clean_text(el.get_text(" ", strip=True))).strip()
                if val:
                    vendor = val
                    break

        # Image URL
        image_url = ""
        img_el = card.select_one(".image img, .product-img img, img")
        if img_el is not None:
            for img_attr in ("data-src", "data-lazy", "data-original", "data-srcset", "srcset", "src"):
                cand = self._normalize_image_url(img_el.get(img_attr))
                if cand:
                    image_url = cand
                    break

        raw_specs: Dict[str, Any] = {}
        if mpn:
            raw_specs["mpn"] = mpn
        if vendor:
            raw_specs["brand"] = vendor

        listing = self.make_listing(
            title=title,
            price_inr=price_inr,
            in_stock=in_stock,
            url=url or self.base_url,
            sku=sku,
            category=category,
            raw_specs=raw_specs,
            mrp_inr=mrp_inr,
            stock_text=stock_text,
            image_url=image_url,
            vendor=vendor,
            mpn=mpn,
        )
        return listing if listing.is_valid() else None

    def _parse_html_bs4(self, html_text: str, category: str) -> List[StoreListing]:
        soup = self.parse_html(html_text)
        listings: List[StoreListing] = []
        for card in self._bs4_select_cards(soup):
            listing = self._parse_card_bs4(card, category)
            if listing is not None:
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # Fallback parser B: Pure-stdlib DOM (when HAS_BS4 is False)
    # ------------------------------------------------------------------

    @staticmethod
    def _stdlib_select_cards(root: _MiniNode) -> List[_MiniNode]:
        candidates = root.find_all(classes=_CARD_CLASSES)
        if not candidates:
            return []

        selected: List[_MiniNode] = []
        selected_ids: Set[int] = set()

        for node in candidates:
            inner_cards = node.find_all(classes=_INNER_CARD_CLASSES)
            if node.has_class("product-grid") and not (node.classes & _INNER_CARD_CLASSES) and inner_cards:
                continue
            if len(inner_cards) > 1:
                continue
            ancestor_selected = False
            parent = node.parent
            while parent is not None:
                if id(parent) in selected_ids:
                    ancestor_selected = True
                    break
                parent = parent.parent
            if ancestor_selected:
                continue
            selected.append(node)
            selected_ids.add(id(node))

        def _in_chrome(n: _MiniNode) -> bool:
            p = n.parent
            while p is not None:
                if p.tag in _NAV_CHROME_TAGS:
                    return True
                p = p.parent
            return False

        non_chrome = [n for n in selected if not _in_chrome(n)]
        return non_chrome or selected

    def _parse_card_stdlib(self, card: _MiniNode, category: str) -> Optional[StoreListing]:
        title = ""
        raw_href = ""

        # Check title anchors inside .name, .product-entities-title, .wd-entities-title, .product-title, h4, h3, .title
        title_containers: List[_MiniNode] = []
        caption = card.find_first(class_name="caption")
        if caption is not None:
            name_in_cap = caption.find_first(class_name="name")
            if name_in_cap is not None:
                title_containers.append(name_in_cap)
            h4_in_cap = caption.find_first(tag="h4")
            if h4_in_cap is not None:
                title_containers.append(h4_in_cap)

        for cls_name in ("name", "product-entities-title", "wd-entities-title", "product-title", "title"):
            node = card.find_first(class_name=cls_name)
            if node is not None and node not in title_containers:
                title_containers.append(node)
        for tag_name in ("h4", "h3"):
            node = card.find_first(tag=tag_name)
            if node is not None and node not in title_containers:
                title_containers.append(node)

        for container in title_containers:
            link = container if container.tag == "a" else container.find_first(tag="a")
            if link is not None:
                title = link.get_text() or _clean_text(link.attr("title"))
                raw_href = link.attr("href").strip()
                if title:
                    break

        if not title:
            for container in title_containers:
                title = container.get_text()
                if title:
                    break

        if not title:
            return None

        if not raw_href:
            img_wrap = card.find_first(class_name="image")
            if img_wrap is not None:
                img_link = img_wrap.find_first(tag="a")
                if img_link is not None:
                    raw_href = img_link.attr("href").strip()
            if not raw_href:
                for link in card.find_all(tag="a"):
                    href_cand = link.attr("href").strip()
                    if href_cand and not href_cand.lower().startswith(("javascript:", "#", "mailto:")):
                        raw_href = href_cand
                        break

        url = self._canonicalize_url(raw_href)

        # Prices
        price_new_el = (
            card.find_first(classes=("price-new", "price-special", "ins"))
            or card.find_first(tag="ins")
        )
        price_old_el = (
            card.find_first(classes=("price-old", "old-price", "del"))
            or card.find_first(tag="del")
        )
        price_normal_el = card.find_first(classes=("price-normal", "price-regular"))

        price_inr = clean_price(price_new_el.get_text()) if price_new_el is not None else 0.0
        mrp_inr = clean_price(price_old_el.get_text()) if price_old_el is not None else 0.0

        if price_inr <= 0 and price_normal_el is not None:
            price_inr = clean_price(price_normal_el.get_text())

        if price_inr <= 0:
            price_container = card.find_first(class_name="price")
            if price_container is not None:
                price_txt = price_container.get_text(exclude_classes={"price-tax"})
                parsed_p, parsed_mrp = self._extract_prices_from_text(price_txt)
                price_inr = parsed_p
                if mrp_inr <= 0 and parsed_mrp > price_inr:
                    mrp_inr = parsed_mrp

        if price_inr <= 0:
            return None
        if mrp_inr <= price_inr:
            mrp_inr = 0.0

        # Stock status
        in_stock = True
        stock_text = "In Stock"
        if card.classes & _OOS_CLASSES:
            in_stock = False
            stock_text = "Out of Stock"

        if in_stock:
            oos_node = card.find_first(classes=_OOS_CLASSES)
            if oos_node is not None:
                in_stock = False
                stock_text = oos_node.get_text() or "Out of Stock"

        if in_stock:
            for node in card.iter_descendants():
                if node.tag != "button" and not node.has_any_class(("btn-cart", "button-cart")):
                    continue
                btn_text = node.get_text()
                is_cart_btn = (
                    node.has_any_class(("btn-cart", "button-cart"))
                    or "cart" in node.attr("onclick").lower()
                    or "cart" in btn_text.lower()
                    or "notify" in btn_text.lower()
                    or "stock" in btn_text.lower()
                )
                if not is_cart_btn:
                    continue
                disabled_attr = node.has_attr("disabled") or node.attr("aria-disabled").lower() == "true"
                if disabled_attr or node.has_class("disabled") or (node.classes & _OOS_CLASSES):
                    in_stock = False
                    stock_text = btn_text or "Out of Stock"
                    break
                if _OOS_TEXT_RE.search(btn_text):
                    in_stock = False
                    stock_text = btn_text or "Out of Stock"
                    break

        if in_stock:
            m_oos = _OOS_TEXT_RE.search(card.get_text())
            if m_oos:
                in_stock = False
                stock_text = m_oos.group(1).title()

        # SKU, MPN & Vendor
        sku = ""
        mpn = ""
        vendor = ""

        for attr_name in ("data-sku", "data-product-sku", "data-product-id", "data-id"):
            val = _clean_text(card.attr(attr_name))
            if val:
                sku = val
                break
        mpn = _clean_text(card.attr("data-mpn")) or _clean_text(card.attr("data-model"))

        if not sku:
            for desc in card.iter_descendants():
                for attr_name in ("data-sku", "data-product-sku", "data-product-id"):
                    val = _clean_text(desc.attr(attr_name))
                    if val:
                        sku = val
                        break
                if sku:
                    break

        stat2 = card.find_first(class_name="stat-2")
        if stat2 is not None:
            for sp in stat2.find_all(tag="span"):
                if sp.has_class("stats-label"):
                    continue
                val = _LABEL_PREFIX_RE.sub("", sp.get_text()).strip()
                if val:
                    if not sku:
                        sku = val
                    if not mpn:
                        mpn = val
                    break

        for cls_name in ("sku", "product-sku", "model", "product-model"):
            el = card.find_first(class_name=cls_name)
            if el is not None:
                val = _LABEL_PREFIX_RE.sub("", el.get_text()).strip()
                if val:
                    if not sku:
                        sku = val
                    if cls_name in ("model", "product-model") and not mpn:
                        mpn = val

        if not sku:
            for desc in card.iter_descendants():
                onclick = desc.attr("onclick")
                if onclick:
                    m_cart = _CART_ADD_ID_RE.search(onclick)
                    if m_cart:
                        sku = m_cart.group(1)
                        break

        if not mpn:
            mpn = _extract_parenthesized_mpn(title)

        stat1 = card.find_first(class_name="stat-1")
        if stat1 is not None:
            brand_link = stat1.find_first(tag="a")
            if brand_link is not None:
                vendor = _LABEL_PREFIX_RE.sub("", brand_link.get_text()).strip()
            else:
                for sp in stat1.find_all(tag="span"):
                    if sp.has_class("stats-label"):
                        continue
                    val = _LABEL_PREFIX_RE.sub("", sp.get_text()).strip()
                    if val:
                        vendor = val
                        break
        if not vendor:
            for cls_name in ("brand", "manufacturer"):
                b_node = card.find_first(class_name=cls_name)
                if b_node is not None:
                    vendor = _LABEL_PREFIX_RE.sub("", b_node.get_text()).strip()
                    if vendor:
                        break

        # Image URL
        image_url = ""
        img_wrap = card.find_first(classes=("image", "product-img"))
        img_node = (img_wrap.find_first(tag="img") if img_wrap is not None else None) or card.find_first(tag="img")
        if img_node is not None:
            for img_attr in ("data-src", "data-lazy", "data-original", "data-srcset", "srcset", "src"):
                cand = self._normalize_image_url(img_node.attr(img_attr))
                if cand:
                    image_url = cand
                    break

        raw_specs: Dict[str, Any] = {}
        if mpn:
            raw_specs["mpn"] = mpn
        if vendor:
            raw_specs["brand"] = vendor

        listing = self.make_listing(
            title=title,
            price_inr=price_inr,
            in_stock=in_stock,
            url=url or self.base_url,
            sku=sku,
            category=category,
            raw_specs=raw_specs,
            mrp_inr=mrp_inr,
            stock_text=stock_text,
            image_url=image_url,
            vendor=vendor,
            mpn=mpn,
        )
        return listing if listing.is_valid() else None

    def _parse_html_stdlib(self, html_text: str, category: str) -> List[StoreListing]:
        root = _MiniDOMBuilder.parse(html_text)
        listings: List[StoreListing] = []
        for card in self._stdlib_select_cards(root):
            listing = self._parse_card_stdlib(card, category)
            if listing is not None:
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # Deduplication & main category parser
    # ------------------------------------------------------------------

    def _deduplicate(self, listings: Sequence[StoreListing]) -> List[StoreListing]:
        base_norm = self.base_url.rstrip("/").lower()
        by_url: Dict[str, StoreListing] = {}
        by_title: Dict[str, StoreListing] = {}
        unique: List[StoreListing] = []

        for item in listings:
            if not item.is_valid():
                continue
            url_key = item.url.rstrip("/").lower()
            has_specific_url = bool(url_key and url_key != base_norm)
            title_key = _normalize_title_key(item.title)

            existing = (by_url.get(url_key) if has_specific_url else None) or (
                by_title.get(title_key) if title_key else None
            )
            if existing is not None:
                # Merge richer metadata from duplicate entries without creating a second listing.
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
                if existing.url.rstrip("/").lower() == base_norm and has_specific_url:
                    existing.url = item.url
                    by_url[url_key] = existing
                for k, v in item.raw_specs.items():
                    if v and k not in existing.raw_specs:
                        existing.raw_specs[k] = v
                continue

            if has_specific_url:
                by_url[url_key] = item
            if title_key:
                by_title[title_key] = item
            unique.append(item)

        return unique

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse a Vedant Computers category HTML page into normalized ``StoreListing`` objects."""
        if not html_text or not isinstance(html_text, str) or not html_text.strip():
            return []

        cat = str(category or "").strip().lower()
        try:
            if self._is_blocked_html(html_text):
                return []

            # 1. Primary extraction via Schema.org JSON-LD
            listings = self._parse_jsonld(html_text, cat)

            # 2. Fallback to Vedant OpenCart / Journal 3 HTML product cards
            if not listings:
                if HAS_BS4 and _base.HAS_BS4:
                    try:
                        listings = self._parse_html_bs4(html_text, cat)
                    except RuntimeError:
                        listings = self._parse_html_stdlib(html_text, cat)
                else:
                    listings = self._parse_html_stdlib(html_text, cat)

            # 3. Deduplicate listings per page
            return self._deduplicate(listings)
        except Exception as exc:
            logger.warning("VedantScraper failed parsing category %s HTML: %s", cat, exc)
            return []

    # ------------------------------------------------------------------
    # Sync & async category scraping entry points
    # ------------------------------------------------------------------

    def _resolve_targets(self, categories: Optional[Sequence[str]] = None) -> List[Tuple[str, str]]:
        cat_map: Dict[str, str] = dict(self.CATEGORY_PATHS)
        cfg_paths = self.config.get("category_paths")
        if isinstance(cfg_paths, dict):
            for k, v in cfg_paths.items():
                ck = str(k).strip().lower()
                cv = str(v).strip()
                if ck and cv:
                    cat_map[ck] = cv

        selected = list(categories) if categories is not None else list(self.supported_categories)
        targets: List[Tuple[str, str]] = []
        seen: Set[str] = set()
        base = self.base_url.rstrip("/")

        for raw_cat in selected:
            cat = str(raw_cat or "").strip().lower()
            if not cat or cat in seen:
                continue
            path = cat_map.get(cat)
            if not path:
                continue
            seen.add(cat)
            url = path if path.startswith(("http://", "https://")) else f"{base}/{path.lstrip('/')}"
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
        if not html_text or self._is_blocked_html(html_text):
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
                "/pc-components/" in low_path
                or "route=product/category" in low_query
            )
            if not is_cat_link or "product_id=" in low_query:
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

    @staticmethod
    def _is_imunify360_html(html_text: str) -> bool:
        return bool(html_text and _IMUNIFY_MARKER_RE.search(html_text))

    @staticmethod
    def _format_block_error(reason: str) -> str:
        detail = reason.strip() or "Imunify360 bot-protection"
        return f"Blocked by {detail} on vedantcomputers.com (whitelist IP or set config['cookie'])"

    def _scrape_url_pages(self, cat: str, url: str, max_pages: int) -> Tuple[List[StoreListing], bool]:
        items: List[StoreListing] = []
        seen_keys: Set[str] = set()
        blocked = False

        for page in range(1, max_pages + 1):
            params = {"page": page} if page > 1 else None
            try:
                html_text = self.fetch_text(url, params=params)
            except Exception as exc:
                if page == 1 and self._is_blocked_exc(exc):
                    blocked = True
                    code = getattr(exc, "status_code", 403)
                    self._last_block_reason = f"Imunify360/WAF bot-protection (HTTP {code})"
                logger.warning("VedantScraper sync scrape error for %s (%s): %s", cat, url, exc)
                break
            if page == 1 and self._is_blocked_html(html_text):
                blocked = True
                self._last_block_reason = (
                    "Imunify360 bot-protection"
                    if self._is_imunify360_html(html_text)
                    else "WAF/bot-protection challenge"
                )
                break
            page_items = self.parse_category_html(html_text, cat)
            if not page_items:
                break
            added = 0
            for item in page_items:
                key = item.url.rstrip("/").lower() if item.url else _normalize_title_key(item.title)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                items.append(item)
                added += 1
            if added == 0:
                break
        return items, blocked

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously fetch and parse Vedant Computers category pages with OpenCart fallbacks."""
        listings: List[StoreListing] = []
        self._last_block_reason = ""
        targets = self._resolve_targets(categories)
        max_pages = self._max_pages()
        blocked_count = 0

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
                        blocked = True
                        break
            if not items and blocked:
                blocked_count += 1
            listings.extend(items)

        deduped = self._deduplicate(listings)
        if not deduped and blocked_count > 0:
            raise RuntimeError(self._format_block_error(self._last_block_reason))
        return deduped

    async def _ascrape_url_pages(self, cat: str, url: str, max_pages: int) -> Tuple[List[StoreListing], bool]:
        items: List[StoreListing] = []
        seen_keys: Set[str] = set()
        blocked = False

        for page in range(1, max_pages + 1):
            params = {"page": page} if page > 1 else None
            try:
                html_text = await self.afetch_text(url, params=params)
            except Exception as exc:
                if page == 1 and self._is_blocked_exc(exc):
                    blocked = True
                    code = getattr(exc, "status_code", 403)
                    self._last_block_reason = f"Imunify360/WAF bot-protection (HTTP {code})"
                logger.warning("VedantScraper async scrape error for %s (%s): %s", cat, url, exc)
                break
            if page == 1 and self._is_blocked_html(html_text):
                blocked = True
                self._last_block_reason = (
                    "Imunify360 bot-protection"
                    if self._is_imunify360_html(html_text)
                    else "WAF/bot-protection challenge"
                )
                break
            page_items = self.parse_category_html(html_text, cat)
            if not page_items:
                break
            added = 0
            for item in page_items:
                key = item.url.rstrip("/").lower() if item.url else _normalize_title_key(item.title)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                items.append(item)
                added += 1
            if added == 0:
                break
        return items, blocked

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Asynchronously fetch and parse Vedant Computers category pages with OpenCart fallbacks."""
        self._last_block_reason = ""
        targets = self._resolve_targets(categories)
        if not targets:
            return []
        max_pages = self._max_pages()

        async def _scrape_one(cat: str, url: str) -> Tuple[List[StoreListing], bool]:
            items, blocked = await self._ascrape_url_pages(cat, url, max_pages)
            if not items and not blocked:
                discovered = await self._adiscover_homepage_categories()
                for fb_url in self._fallback_urls_for_category(cat, url, discovered):
                    fb_items, fb_blocked = await self._ascrape_url_pages(cat, fb_url, 1)
                    if fb_items:
                        items = fb_items
                        break
                    if fb_blocked:
                        blocked = True
                        break
            return items, blocked

        results = await asyncio.gather(*(_scrape_one(cat, url) for cat, url in targets), return_exceptions=True)
        listings: List[StoreListing] = []
        blocked_count = 0
        for res in results:
            if isinstance(res, tuple):
                cat_items, was_blocked = res
                if not cat_items and was_blocked:
                    blocked_count += 1
                listings.extend(cat_items)
        deduped = self._deduplicate(listings)
        if not deduped and blocked_count > 0:
            raise RuntimeError(self._format_block_error(self._last_block_reason))
        return deduped
