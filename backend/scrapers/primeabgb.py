"""PrimeABGB (India) WooCommerce store scraper plugin for RigForge."""

from __future__ import annotations

import asyncio
import html
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import base as _base
from .base import (
    HAS_BS4,
    BaseScraper,
    StoreListing,
    clean_price,
    extract_jsonld_products,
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

_TRACKING_QUERY_PREFIXES: Tuple[str, ...] = ("utm_",)
_TRACKING_QUERY_KEYS: Set[str] = {"fbclid", "gclid", "mc_cid", "mc_eid"}

_CARD_CLASSES: Set[str] = {"type-product", "product-wrapper", "product-inner"}

_OUT_OF_STOCK_CLASSES: Set[str] = {
    "outofstock",
    "out-of-stock",
    "sold-out",
    "soldout",
}

_OUT_OF_STOCK_PHRASES: Tuple[str, ...] = (
    "out of stock",
    "outofstock",
    "sold out",
    "call for price",
    "currently unavailable",
)

_SCHEMA_OOS_TOKENS: Tuple[str, ...] = (
    "outofstock",
    "out_of_stock",
    "out of stock",
    "soldout",
    "sold out",
    "discontinued",
    "unavailable",
)

_SCHEMA_INSTOCK_TOKENS: Tuple[str, ...] = (
    "instock",
    "in_stock",
    "in stock",
    "limitedavailability",
    "onlineonly",
    "preorder",
    "backorder",
)

_CLOUDFLARE_MARKERS: Tuple[str, ...] = (
    "cf-browser-verification",
    "cf-chl-bypass",
    "challenge-platform",
    "cf-challenge",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "just a moment...",
)

_NON_MPN_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:DDR[345]|GDDR\dX?|AM[45]|LGA\d{4}|ATX|MATX|EATX|ITX|SFX|PCIE\d?)$"),
    re.compile(r"^(?:RTX|GTX|RX|ARC)\d{3,4}(?:TI|XT|XTX|GRE|SUPER)?$"),
    re.compile(r"^\d{1,4}(?:GB|TB|MB|MHZ|GHZ|HZ|MM|W|RPM|DB|DBA|MS|FPS|PIN|V)$"),
    re.compile(r"^(?:1X|2X|4X|8X)\d{1,3}GB$"),
    re.compile(r"^(?:CL\d{2}|GEN[345]|WIFI\dE?|USB\d|HDMI\d|DP\d|M2|NVME|SATA)$"),
    re.compile(r"^(?:1080P|1440P|2160P|4K|8K|QHD|FHD|UHD|UWQHD)$"),
    re.compile(r"^DDR[345]\d{4}$"),
    re.compile(r"^ATX\d+$"),
    re.compile(r"^(?:80PLUS|80\+|GOLD|BRONZE|PLATINUM|TITANIUM)"),
    re.compile(r"^(?:RYZEN|CORE|INTEL|AMD)\d+[A-Z0-9]*$"),
)

_SPACE_RE = re.compile(r"\s+")
_TITLE_NORM_RE = re.compile(r"[^a-z0-9]+")
_PAREN_RE = re.compile(r"[\(\[]([^\)\]]{4,48})[\)\]]")
_SKU_PREFIX_RE = re.compile(r"^(?:sku|item\s*code|product\s*code)\s*[:#\-]?\s*", re.IGNORECASE)
_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _collapse_ws(text: str) -> str:
    return _SPACE_RE.sub(" ", html.unescape(str(text or ""))).strip()


def _normalize_title_key(title: str) -> str:
    return _TITLE_NORM_RE.sub(" ", _collapse_ws(title).lower()).strip()


def _is_plausible_mpn(candidate: str) -> bool:
    raw = _collapse_ws(candidate)
    if not raw or len(raw) > 40:
        return False
    # Reject multi-word marketing phrases (allow at most 2 tokens like "GV-N5080AERO OC-16GD")
    words = raw.split()
    if len(words) > 2:
        return False
    compact = re.sub(r"[^A-Z0-9]+", "", raw.upper())
    if len(compact) < 5 or len(compact) > 32:
        return False
    if not (any(ch.isdigit() for ch in compact) and any(ch.isalpha() for ch in compact)):
        return False
    for pat in _NON_MPN_PATTERNS:
        if pat.match(compact):
            return False
    return True


def _extract_mpn_from_title(title: str) -> str:
    """Extract a parenthesized/bracketed manufacturer part number from a product title."""
    matches = _PAREN_RE.findall(str(title or ""))
    for group in reversed(matches):
        cleaned = _collapse_ws(group)
        if _is_plausible_mpn(cleaned):
            return cleaned
        for part in re.split(r"[,|/;]+", cleaned):
            part = part.strip()
            if _is_plausible_mpn(part):
                return part
    return ""


def _parse_srcset_first(srcset: str) -> str:
    if not srcset:
        return ""
    first = srcset.split(",")[0].strip()
    if not first:
        return ""
    return first.split()[0].strip()


class _LiteNode:
    """Minimal stdlib DOM node for pure-Python HTML fallback when BeautifulSoup is unavailable."""

    __slots__ = ("tag", "attrs", "classes", "children", "parent", "text_parts")

    def __init__(
        self,
        tag: str,
        attrs: Optional[Dict[str, str]] = None,
        parent: Optional["_LiteNode"] = None,
    ) -> None:
        self.tag: str = tag
        self.attrs: Dict[str, str] = attrs or {}
        raw_cls = self.attrs.get("class", "")
        self.classes: Set[str] = {c.lower() for c in raw_cls.split() if c}
        self.children: List["_LiteNode"] = []
        self.parent: Optional["_LiteNode"] = parent
        self.text_parts: List[str] = []

    def has_class(self, class_name: str) -> bool:
        return class_name.lower() in self.classes

    def get(self, key: str, default: str = "") -> str:
        return self.attrs.get(key.lower(), default)

    def iter_descendants(self) -> Iterable["_LiteNode"]:
        stack: List[_LiteNode] = list(reversed(self.children))
        while stack:
            node = stack.pop()
            yield node
            if node.children:
                stack.extend(reversed(node.children))

    def find_all(self, predicate: Callable[["_LiteNode"], bool]) -> List["_LiteNode"]:
        return [node for node in self.iter_descendants() if predicate(node)]

    def find_first(self, predicate: Callable[["_LiteNode"], bool]) -> Optional["_LiteNode"]:
        for node in self.iter_descendants():
            if predicate(node):
                return node
        return None

    def get_text(
        self,
        *,
        exclude_tags: Set[str] = frozenset(),
        exclude_classes: Set[str] = frozenset(),
    ) -> str:
        parts: List[str] = []

        def _walk(node: "_LiteNode") -> None:
            if node.tag in _SKIP_TEXT_TAGS or node.tag in exclude_tags:
                return
            if exclude_classes and (node.classes & exclude_classes):
                return
            for chunk in node.text_parts:
                parts.append(chunk)
            for child in node.children:
                _walk(child)

        _walk(self)
        return _collapse_ws(" ".join(parts))


class _LiteDOMBuilder(HTMLParser):
    """Resilient stdlib HTMLParser building a ``_LiteNode`` tree on arbitrary/malformed HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _LiteNode("document")
        self._stack: List[_LiteNode] = [self.root]
        self._skip_depth: int = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = html.unescape(v) if v is not None else ""
        parent = self._stack[-1]
        node = _LiteNode(t, attr_map, parent=parent)
        parent.children.append(node)
        if t in _SKIP_TEXT_TAGS:
            self._skip_depth += 1
        if t not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = html.unescape(v) if v is not None else ""
        parent = self._stack[-1]
        node = _LiteNode(t, attr_map, parent=parent)
        parent.children.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                popped = self._stack[idx:]
                del self._stack[idx:]
                for node in popped:
                    if node.tag in _SKIP_TEXT_TAGS and self._skip_depth > 0:
                        self._skip_depth -= 1
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        self._stack[-1].text_parts.append(data)


def _parse_lite_dom(html_text: str) -> _LiteNode:
    builder = _LiteDOMBuilder()
    try:
        builder.feed(html_text)
        builder.close()
    except Exception:
        pass
    return builder.root


class PrimeABGBScraper(BaseScraper):
    """RigForge store scraper plugin for PrimeABGB (https://www.primeabgb.com)."""

    store_id = "primeabgb"
    retailer_name = "PrimeABGB"
    base_url = "https://www.primeabgb.com"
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
        "cpu": "/buy-online-price-india/cpu-processor/",
        "gpu": "/buy-online-price-india/graphic-cards-gpu/",
        "motherboard": "/buy-online-price-india/motherboards/",
        "ram": "/buy-online-price-india/ram-memory/",
        "storage": "/buy-online-price-india/ssd/",
        "psu": "/buy-online-price-india/power-supplies-smps/",
        "case": "/buy-online-price-india/pc-cases-cabinet/",
        "cooler": "/buy-online-price-india/cpu-cooler/",
        "monitor": "/buy-online-price-india/led-monitors/",
    }

    # ------------------------------------------------------------------
    # URL, JSON-LD & normalization helpers
    # ------------------------------------------------------------------

    def _use_bs4(self) -> bool:
        return bool(HAS_BS4 and getattr(_base, "HAS_BS4", False))

    def _canonicalize_url(self, raw_url: Any) -> str:
        raw = str(raw_url or "").strip()
        if not raw:
            return ""
        low = raw.lower()
        if low.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            return ""
        joined = urllib.parse.urljoin(self.base_url.rstrip("/") + "/", raw)
        parsed = urllib.parse.urlsplit(joined)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        filtered_query: List[Tuple[str, str]] = []
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            kl = k.lower()
            if any(kl.startswith(pref) for pref in _TRACKING_QUERY_PREFIXES) or kl in _TRACKING_QUERY_KEYS:
                continue
            filtered_query.append((k, v))
        query = urllib.parse.urlencode(filtered_query)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))

    @staticmethod
    def _is_blocked_html(html_text: str) -> bool:
        low = html_text.lower()
        if any(marker in low for marker in _CLOUDFLARE_MARKERS):
            # Only classify as blocked if there are no obvious WooCommerce/JSON-LD product structures
            if (
                "woocommerce-loop-product__title" not in low
                and "application/ld+json" not in low
                and "product-wrapper" not in low
                and "product-inner" not in low
            ):
                return True
        title_match = _TITLE_TAG_RE.search(html_text)
        if title_match:
            page_title = _collapse_ws(title_match.group(1)).lower()
            if page_title in ("just a moment...", "attention required! | cloudflare", "access denied"):
                return True
        return False

    @staticmethod
    def _parse_availability(availability: Any) -> Tuple[Optional[bool], str]:
        if availability is None:
            return None, ""
        text = str(availability).strip()
        if not text:
            return None, ""
        low = text.lower()
        for token in _SCHEMA_OOS_TOKENS:
            if token in low:
                return False, "Out of Stock"
        for token in _SCHEMA_INSTOCK_TOKENS:
            if token in low:
                if "preorder" in low:
                    return True, "Pre-Order"
                if "backorder" in low:
                    return True, "Backorder"
                return True, "In Stock"
        return None, ""

    @staticmethod
    def _extract_price_spec(spec_raw: Any) -> Tuple[float, float]:
        """Return (sale_or_base_price, list_price_mrp) from schema.org priceSpecification."""
        specs: List[Dict[str, Any]] = []
        if isinstance(spec_raw, dict):
            specs = [spec_raw]
        elif isinstance(spec_raw, list):
            specs = [item for item in spec_raw if isinstance(item, dict)]

        sale_price = 0.0
        base_price = 0.0
        list_price = 0.0
        for spec in specs:
            val = clean_price(spec.get("price") or spec.get("minPrice"))
            if val <= 0:
                continue
            ptype = str(spec.get("priceType") or "").lower()
            if "listprice" in ptype or "srp" in ptype or "msrp" in ptype:
                list_price = max(list_price, val)
            elif "saleprice" in ptype:
                sale_price = val if sale_price <= 0 else min(sale_price, val)
            else:
                base_price = val if base_price <= 0 else min(base_price, val)

        chosen = sale_price if sale_price > 0 else base_price
        return chosen, list_price

    def _extract_offer_fields(
        self, offers_raw: Any
    ) -> Tuple[float, float, bool, str, str, str]:
        """Extract (price_inr, mrp_inr, in_stock, stock_text, offer_url, offer_sku) from JSON-LD offers."""
        flat_offers: List[Dict[str, Any]] = []

        def _collect(obj: Any) -> None:
            if isinstance(obj, list):
                for item in obj:
                    _collect(item)
            elif isinstance(obj, dict):
                flat_offers.append(obj)
                nested = obj.get("offers")
                if isinstance(nested, (dict, list)):
                    _collect(nested)

        _collect(offers_raw)
        if not flat_offers:
            return 0.0, 0.0, True, "In Stock", "", ""

        candidates: List[Tuple[int, float, float, bool, str, str, str]] = []
        for offer in flat_offers:
            otype = str(offer.get("@type") or "").lower()
            spec_price, spec_mrp = self._extract_price_spec(offer.get("priceSpecification"))

            low_price = clean_price(offer.get("lowPrice"))
            direct_price = clean_price(offer.get("price"))
            high_price = clean_price(offer.get("highPrice"))
            mrp_explicit = clean_price(
                offer.get("listPrice")
                or offer.get("regularPrice")
                or offer.get("compareAtPrice")
                or offer.get("mrp")
            )

            if "aggregateoffer" in otype:
                price = low_price if low_price > 0 else (direct_price if direct_price > 0 else spec_price)
            else:
                price = direct_price if direct_price > 0 else (low_price if low_price > 0 else spec_price)

            mrp = max(spec_mrp, mrp_explicit)
            if high_price > price > 0 and mrp <= price:
                mrp = high_price
            if mrp <= price:
                mrp = 0.0

            avail_bool, avail_text = self._parse_availability(offer.get("availability"))
            in_stock = True if avail_bool is None else avail_bool
            stock_text = avail_text or ("In Stock" if in_stock else "Out of Stock")

            offer_url = str(offer.get("url") or "").strip()
            offer_sku = str(offer.get("sku") or "").strip()

            if price > 0:
                # Prefer in-stock offers first, then lowest positive price
                priority = 0 if in_stock else 1
                candidates.append((priority, price, mrp, in_stock, stock_text, offer_url, offer_sku))

        if not candidates:
            return 0.0, 0.0, True, "In Stock", "", ""

        candidates.sort(key=lambda item: (item[0], item[1]))
        _, price, mrp, in_stock, stock_text, offer_url, offer_sku = candidates[0]
        return price, mrp, in_stock, stock_text, offer_url, offer_sku

    @staticmethod
    def _extract_brand(brand_raw: Any) -> str:
        if isinstance(brand_raw, str):
            return _collapse_ws(brand_raw)
        if isinstance(brand_raw, dict):
            return _collapse_ws(brand_raw.get("name") or brand_raw.get("alternateName") or "")
        if isinstance(brand_raw, list):
            for item in brand_raw:
                name = PrimeABGBScraper._extract_brand(item)
                if name:
                    return name
        return ""

    def _extract_image(self, image_raw: Any) -> str:
        if isinstance(image_raw, str):
            return self._canonicalize_url(image_raw)
        if isinstance(image_raw, dict):
            return self._canonicalize_url(image_raw.get("url") or image_raw.get("contentUrl") or "")
        if isinstance(image_raw, list):
            for item in image_raw:
                url = self._extract_image(item)
                if url:
                    return url
        return ""

    def _parse_jsonld(self, html_text: str, category: str) -> List[StoreListing]:
        nodes = extract_jsonld_products(html_text)
        listings: List[StoreListing] = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            title = _collapse_ws(node.get("name") or "")
            if not title:
                continue

            price_inr, mrp_inr, in_stock, stock_text, offer_url, offer_sku = self._extract_offer_fields(
                node.get("offers")
            )
            if price_inr <= 0:
                # Some JSON-LD Product nodes place price directly on the product node
                price_inr = clean_price(node.get("price"))
                avail_bool, avail_text = self._parse_availability(node.get("availability"))
                if avail_bool is not None:
                    in_stock = avail_bool
                    stock_text = avail_text
            if price_inr <= 0:
                continue

            raw_url = node.get("url") or offer_url or ""
            if not raw_url:
                node_id = str(node.get("@id") or "").strip()
                if node_id.startswith(("http://", "https://", "/")):
                    raw_url = node_id
            url = self._canonicalize_url(raw_url) or self.base_url

            sku = _collapse_ws(node.get("sku") or offer_sku or "")
            mpn = _collapse_ws(node.get("mpn") or node.get("productID") or "")
            if not mpn:
                mpn = _extract_mpn_from_title(title)

            vendor = self._extract_brand(node.get("brand"))
            image_url = self._extract_image(node.get("image"))

            raw_specs: Dict[str, Any] = {"source": "jsonld"}
            if vendor:
                raw_specs["brand"] = vendor
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listing = self.make_listing(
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
                vendor=vendor,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # HTML fallback: BeautifulSoup path
    # ------------------------------------------------------------------

    @staticmethod
    def _bs4_text_without_sr(el: Any) -> str:
        """Extract visible text from a BS4 element, ignoring `.screen-reader-text` children."""
        if el is None:
            return ""
        parts: List[str] = []
        for desc in el.descendants:
            if isinstance(desc, str):
                parent = getattr(desc, "parent", None)
                skip = False
                cur = parent
                while cur is not None and cur is not el.parent:
                    classes = cur.get("class") or []
                    if isinstance(classes, str):
                        classes = classes.split()
                    if any(str(c).lower() == "screen-reader-text" for c in classes):
                        skip = True
                        break
                    if getattr(cur, "name", "") in _SKIP_TEXT_TAGS:
                        skip = True
                        break
                    cur = getattr(cur, "parent", None)
                if not skip:
                    parts.append(str(desc))
        return _collapse_ws(" ".join(parts))

    def _bs4_extract_prices(self, card: Any) -> Tuple[float, float]:
        price_box = card.select_one(".price, .product-price") or card

        ins_el = price_box.find("ins")
        del_el = price_box.find("del")

        sale_price = 0.0
        if ins_el is not None:
            amt = ins_el.select_one(".woocommerce-Price-amount, .amount")
            sale_price = clean_price(self._bs4_text_without_sr(amt or ins_el))

        reg_price = 0.0
        if del_el is not None:
            amt = del_el.select_one(".woocommerce-Price-amount, .amount")
            reg_price = clean_price(self._bs4_text_without_sr(amt or del_el))

        if sale_price > 0:
            mrp = reg_price if reg_price > sale_price else 0.0
            return sale_price, mrp

        # Non-sale price: first .woocommerce-Price-amount / .amount not inside <del>
        for amt in price_box.select(".woocommerce-Price-amount, .amount"):
            if amt.find_parent("del") is not None:
                continue
            val = clean_price(self._bs4_text_without_sr(amt))
            if val > 0:
                mrp = reg_price if reg_price > val else 0.0
                return val, mrp

        # Last-resort text directly on price_box excluding <del>
        raw_texts: List[str] = []
        for desc in price_box.descendants:
            if isinstance(desc, str):
                parent = getattr(desc, "parent", None)
                if parent is not None and (parent.name == "del" or parent.find_parent("del") is not None):
                    continue
                classes = parent.get("class") or [] if parent is not None else []
                if any(str(c).lower() == "screen-reader-text" for c in classes):
                    continue
                raw_texts.append(str(desc))
        fallback_val = clean_price(_collapse_ws(" ".join(raw_texts)))
        if fallback_val > 0:
            mrp = reg_price if reg_price > fallback_val else 0.0
            return fallback_val, mrp
        return 0.0, 0.0

    @staticmethod
    def _bs4_extract_stock(card: Any) -> Tuple[bool, str]:
        card_classes = {str(c).lower() for c in (card.get("class") or [])}
        if card_classes & _OUT_OF_STOCK_CLASSES:
            return False, "Out of Stock"

        stock_els = card.select(
            ".out-of-stock, .stock.out-of-stock, .outofstock, .sold-out, .stock, .availability, .product-label, .badge"
        )
        stock_texts: List[str] = []
        for el in stock_els:
            el_classes = {str(c).lower() for c in (el.get("class") or [])}
            txt = _collapse_ws(el.get_text(" ", strip=True))
            if txt:
                stock_texts.append(txt)
            if el_classes & _OUT_OF_STOCK_CLASSES:
                low_txt = txt.lower()
                if "sold out" in low_txt:
                    return False, "Sold Out"
                if "call for price" in low_txt:
                    return False, "Call for Price"
                return False, "Out of Stock"

        combined_low = " ".join(stock_texts).lower()
        full_card_low = _collapse_ws(card.get_text(" ", strip=True)).lower()
        for source in (combined_low, full_card_low):
            if "call for price" in source:
                return False, "Call for Price"
            if "sold out" in source:
                return False, "Sold Out"
            if any(phrase in source for phrase in _OUT_OF_STOCK_PHRASES):
                return False, "Out of Stock"

        for btn in card.select("button, a.add_to_cart_button, .single_add_to_cart_button"):
            btn_classes = {str(c).lower() for c in (btn.get("class") or [])}
            if btn.has_attr("disabled") or "disabled" in btn_classes:
                return False, "Out of Stock"

        return True, "In Stock"

    def _parse_html_bs4(self, html_text: str, category: str) -> List[StoreListing]:
        soup = self.parse_html(html_text)
        candidates = soup.select("li.product, .type-product, .product-wrapper, .product-inner")
        if not candidates:
            return []

        # Keep only outermost card containers so nested wrappers (e.g. li.product > .product-inner)
        # do not duplicate items or drop classes on the outer <li>.
        candidate_ids = {id(el) for el in candidates}
        cards = [
            el
            for el in candidates
            if not any(id(parent) in candidate_ids for parent in el.parents)
        ]

        listings: List[StoreListing] = []
        for card in cards:
            title_el = card.select_one(
                "h2.woocommerce-loop-product__title, "
                ".woocommerce-loop-product__title, "
                ".product-title a, "
                ".product-title, "
                "h3.product-name a, "
                "h3.product-name, "
                ".product-name a, "
                ".product-name, "
                "h2 a, "
                "h3 a"
            )
            title = _collapse_ws(title_el.get_text(" ", strip=True)) if title_el is not None else ""
            if not title:
                link_fallback = card.select_one("a.woocommerce-LoopProduct-link")
                if link_fallback is not None:
                    title = _collapse_ws(link_fallback.get("title") or link_fallback.get_text(" ", strip=True))
            if not title:
                continue

            price_inr, mrp_inr = self._bs4_extract_prices(card)
            if price_inr <= 0:
                continue

            # Canonical URL extraction
            raw_href = ""
            if title_el is not None:
                if title_el.name == "a" and title_el.get("href"):
                    raw_href = str(title_el.get("href") or "")
                else:
                    inner_a = title_el.find("a", href=True)
                    if inner_a is not None:
                        raw_href = str(inner_a.get("href") or "")
            if not raw_href:
                link_el = card.select_one(
                    "a.woocommerce-LoopProduct-link[href], "
                    ".woocommerce-loop-product__link[href], "
                    ".product-title a[href], "
                    "h3.product-name a[href], "
                    ".product-image a[href], "
                    ".product-thumbnail a[href]"
                )
                if link_el is not None:
                    raw_href = str(link_el.get("href") or "")
            if not raw_href:
                for a_el in card.select("a[href]"):
                    href_cand = str(a_el.get("href") or "").strip()
                    if not href_cand or "add-to-cart=" in href_cand.lower():
                        continue
                    if self._canonicalize_url(href_cand):
                        raw_href = href_cand
                        break
            url = self._canonicalize_url(raw_href) or self.base_url

            in_stock, stock_text = self._bs4_extract_stock(card)

            # SKU & MPN extraction
            sku = ""
            mpn = ""
            for attr_name in ("data-product_sku", "data-sku"):
                if card.get(attr_name):
                    sku = _collapse_ws(card.get(attr_name))
                    break
            if card.get("data-mpn"):
                mpn = _collapse_ws(card.get("data-mpn"))

            if not sku:
                sku_attr_el = card.select_one("[data-product_sku], [data-sku]")
                if sku_attr_el is not None:
                    sku = _collapse_ws(sku_attr_el.get("data-product_sku") or sku_attr_el.get("data-sku") or "")
            if not sku:
                sku_el = card.select_one(".sku")
                if sku_el is not None:
                    sku = _SKU_PREFIX_RE.sub("", _collapse_ws(sku_el.get_text(" ", strip=True))).strip()
            if not mpn:
                mpn_attr_el = card.select_one("[data-mpn]")
                if mpn_attr_el is not None:
                    mpn = _collapse_ws(mpn_attr_el.get("data-mpn") or "")
            if not mpn:
                mpn = _extract_mpn_from_title(title)

            # Image URL extraction
            image_url = ""
            img_el = card.select_one("img")
            if img_el is not None:
                for attr_name in ("data-src", "data-lazy-src", "data-original", "src"):
                    cand = self._canonicalize_url(img_el.get(attr_name))
                    if cand:
                        image_url = cand
                        break
                if not image_url:
                    for attr_name in ("data-srcset", "srcset"):
                        cand = self._canonicalize_url(_parse_srcset_first(str(img_el.get(attr_name) or "")))
                        if cand:
                            image_url = cand
                            break

            # Brand / vendor extraction
            vendor = _collapse_ws(card.get("data-brand") or card.get("data-vendor") or "")
            if not vendor:
                brand_el = card.select_one(".product-brand, .brand")
                if brand_el is not None:
                    vendor = _collapse_ws(brand_el.get_text(" ", strip=True))

            raw_specs: Dict[str, Any] = {"source": "html_bs4"}
            if vendor:
                raw_specs["brand"] = vendor
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listing = self.make_listing(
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
                vendor=vendor,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # HTML fallback: Pure-stdlib html.parser path (when HAS_BS4 is False)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_lite_card(node: _LiteNode) -> bool:
        if node.tag == "li" and node.has_class("product"):
            return True
        if node.classes & _CARD_CLASSES:
            return True
        return False

    @staticmethod
    def _lite_find_title(card: _LiteNode) -> Tuple[str, Optional[_LiteNode]]:
        checks: Sequence[Callable[[_LiteNode], bool]] = (
            lambda n: n.tag == "h2" and n.has_class("woocommerce-loop-product__title"),
            lambda n: n.has_class("woocommerce-loop-product__title"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.has_class("product-title"),
            lambda n: n.has_class("product-title"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.tag == "h3" and n.parent.has_class("product-name"),
            lambda n: n.tag == "h3" and n.has_class("product-name"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.has_class("product-name"),
            lambda n: n.has_class("product-name"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.tag in ("h2", "h3"),
        )
        for pred in checks:
            found = card.find_first(pred)
            if found is not None:
                text = found.get_text()
                if text:
                    return text, found
        link_el = card.find_first(lambda n: n.tag == "a" and n.has_class("woocommerce-loopproduct-link"))
        if link_el is not None:
            text = _collapse_ws(link_el.get("title") or link_el.get_text())
            if text:
                return text, link_el
        return "", None

    @staticmethod
    def _lite_has_ancestor_tag(node: _LiteNode, stop_at: _LiteNode, tag_name: str) -> bool:
        cur = node.parent
        while cur is not None and cur is not stop_at:
            if cur.tag == tag_name:
                return True
            cur = cur.parent
        return False

    def _lite_extract_prices(self, card: _LiteNode) -> Tuple[float, float]:
        price_box = card.find_first(lambda n: n.has_class("price") or n.has_class("product-price")) or card
        sr_exclude = {"screen-reader-text"}

        ins_el = price_box.find_first(lambda n: n.tag == "ins")
        del_el = price_box.find_first(lambda n: n.tag == "del")

        sale_price = 0.0
        if ins_el is not None:
            amt = ins_el.find_first(lambda n: n.has_class("woocommerce-price-amount") or n.has_class("amount"))
            sale_price = clean_price((amt or ins_el).get_text(exclude_classes=sr_exclude))

        reg_price = 0.0
        if del_el is not None:
            amt = del_el.find_first(lambda n: n.has_class("woocommerce-price-amount") or n.has_class("amount"))
            reg_price = clean_price((amt or del_el).get_text(exclude_classes=sr_exclude))

        if sale_price > 0:
            mrp = reg_price if reg_price > sale_price else 0.0
            return sale_price, mrp

        for amt in price_box.find_all(lambda n: n.has_class("woocommerce-price-amount") or n.has_class("amount")):
            if self._lite_has_ancestor_tag(amt, price_box, "del"):
                continue
            val = clean_price(amt.get_text(exclude_classes=sr_exclude))
            if val > 0:
                mrp = reg_price if reg_price > val else 0.0
                return val, mrp

        fallback_val = clean_price(price_box.get_text(exclude_tags={"del"}, exclude_classes=sr_exclude))
        if fallback_val > 0:
            mrp = reg_price if reg_price > fallback_val else 0.0
            return fallback_val, mrp
        return 0.0, 0.0

    @staticmethod
    def _lite_extract_stock(card: _LiteNode) -> Tuple[bool, str]:
        if card.classes & _OUT_OF_STOCK_CLASSES:
            return False, "Out of Stock"

        stock_class_set = _OUT_OF_STOCK_CLASSES | {"stock", "availability", "product-label", "badge"}
        stock_texts: List[str] = []
        for el in card.find_all(lambda n: bool(n.classes & stock_class_set)):
            txt = el.get_text()
            if txt:
                stock_texts.append(txt)
            if el.classes & _OUT_OF_STOCK_CLASSES:
                low_txt = txt.lower()
                if "sold out" in low_txt:
                    return False, "Sold Out"
                if "call for price" in low_txt:
                    return False, "Call for Price"
                return False, "Out of Stock"

        combined_low = " ".join(stock_texts).lower()
        full_card_low = card.get_text().lower()
        for source in (combined_low, full_card_low):
            if "call for price" in source:
                return False, "Call for Price"
            if "sold out" in source:
                return False, "Sold Out"
            if any(phrase in source for phrase in _OUT_OF_STOCK_PHRASES):
                return False, "Out of Stock"

        for btn in card.find_all(
            lambda n: n.tag == "button"
            or (n.tag == "a" and n.has_class("add_to_cart_button"))
            or n.has_class("single_add_to_cart_button")
        ):
            if "disabled" in btn.attrs or btn.has_class("disabled"):
                return False, "Out of Stock"

        return True, "In Stock"

    def _parse_html_stdlib(self, html_text: str, category: str) -> List[StoreListing]:
        root = _parse_lite_dom(html_text)
        candidates = root.find_all(self._is_lite_card)
        if not candidates:
            return []

        candidate_ids = {id(node) for node in candidates}
        cards: List[_LiteNode] = []
        for node in candidates:
            cur = node.parent
            nested = False
            while cur is not None:
                if id(cur) in candidate_ids:
                    nested = True
                    break
                cur = cur.parent
            if not nested:
                cards.append(node)

        listings: List[StoreListing] = []
        for card in cards:
            title, title_node = self._lite_find_title(card)
            if not title:
                continue

            price_inr, mrp_inr = self._lite_extract_prices(card)
            if price_inr <= 0:
                continue

            # Canonical URL extraction
            raw_href = ""
            if title_node is not None:
                if title_node.tag == "a" and title_node.get("href"):
                    raw_href = title_node.get("href")
                else:
                    inner_a = title_node.find_first(lambda n: n.tag == "a" and bool(n.get("href")))
                    if inner_a is not None:
                        raw_href = inner_a.get("href")
            if not raw_href:
                preferred_link = card.find_first(
                    lambda n: n.tag == "a"
                    and bool(n.get("href"))
                    and (
                        n.has_class("woocommerce-loopproduct-link")
                        or n.has_class("woocommerce-loop-product__link")
                        or (
                            n.parent is not None
                            and (
                                n.parent.has_class("product-title")
                                or n.parent.has_class("product-name")
                                or n.parent.has_class("product-image")
                                or n.parent.has_class("product-thumbnail")
                            )
                        )
                    )
                )
                if preferred_link is not None:
                    raw_href = preferred_link.get("href")
            if not raw_href:
                for a_el in card.find_all(lambda n: n.tag == "a" and bool(n.get("href"))):
                    href_cand = a_el.get("href").strip()
                    if not href_cand or "add-to-cart=" in href_cand.lower():
                        continue
                    if self._canonicalize_url(href_cand):
                        raw_href = href_cand
                        break
            url = self._canonicalize_url(raw_href) or self.base_url

            in_stock, stock_text = self._lite_extract_stock(card)

            # SKU & MPN extraction
            sku = _collapse_ws(card.get("data-product_sku") or card.get("data-sku") or "")
            mpn = _collapse_ws(card.get("data-mpn") or "")
            if not sku:
                sku_attr_node = card.find_first(
                    lambda n: bool(n.get("data-product_sku") or n.get("data-sku"))
                )
                if sku_attr_node is not None:
                    sku = _collapse_ws(
                        sku_attr_node.get("data-product_sku") or sku_attr_node.get("data-sku") or ""
                    )
            if not sku:
                sku_el = card.find_first(lambda n: n.has_class("sku"))
                if sku_el is not None:
                    sku = _SKU_PREFIX_RE.sub("", sku_el.get_text()).strip()
            if not mpn:
                mpn_attr_node = card.find_first(lambda n: bool(n.get("data-mpn")))
                if mpn_attr_node is not None:
                    mpn = _collapse_ws(mpn_attr_node.get("data-mpn"))
            if not mpn:
                mpn = _extract_mpn_from_title(title)

            # Image URL extraction
            image_url = ""
            img_el = card.find_first(lambda n: n.tag == "img")
            if img_el is not None:
                for attr_name in ("data-src", "data-lazy-src", "data-original", "src"):
                    cand = self._canonicalize_url(img_el.get(attr_name))
                    if cand:
                        image_url = cand
                        break
                if not image_url:
                    for attr_name in ("data-srcset", "srcset"):
                        cand = self._canonicalize_url(_parse_srcset_first(img_el.get(attr_name)))
                        if cand:
                            image_url = cand
                            break

            # Brand / vendor extraction
            vendor = _collapse_ws(card.get("data-brand") or card.get("data-vendor") or "")
            if not vendor:
                brand_el = card.find_first(lambda n: n.has_class("product-brand") or n.has_class("brand"))
                if brand_el is not None:
                    vendor = brand_el.get_text()

            raw_specs: Dict[str, Any] = {"source": "html_stdlib"}
            if vendor:
                raw_specs["brand"] = vendor
            if mpn:
                raw_specs["mpn"] = mpn
            if sku:
                raw_specs["sku"] = sku

            listing = self.make_listing(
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
                vendor=vendor,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # Deduplication & public parsing / scraping interface
    # ------------------------------------------------------------------

    def _deduplicate_listings(self, listings: Iterable[StoreListing]) -> List[StoreListing]:
        base_norm = self.base_url.rstrip("/").lower()
        by_url: Dict[str, StoreListing] = {}
        by_title: Dict[str, StoreListing] = {}
        deduped: List[StoreListing] = []

        for item in listings:
            url_key = item.url.rstrip("/").lower()
            is_specific_url = bool(url_key and url_key != base_norm)
            title_key = _normalize_title_key(item.title)

            existing: Optional[StoreListing] = None
            if is_specific_url and url_key in by_url:
                existing = by_url[url_key]
            elif title_key and title_key in by_title:
                existing = by_title[title_key]

            if existing is not None:
                # Enrich kept listing with any missing metadata from the duplicate entry
                if not existing.sku and item.sku:
                    existing.sku = item.sku
                if not existing.mpn and item.mpn:
                    existing.mpn = item.mpn
                if not existing.vendor and item.vendor:
                    existing.vendor = item.vendor
                if not existing.image_url and item.image_url:
                    existing.image_url = item.image_url
                if existing.mrp_inr <= existing.price_inr and item.mrp_inr > existing.price_inr:
                    existing.mrp_inr = item.mrp_inr
                if existing.url.rstrip("/").lower() == base_norm and is_specific_url:
                    existing.url = item.url
                    by_url[url_key] = existing
                continue

            if is_specific_url:
                by_url[url_key] = item
            if title_key:
                by_title[title_key] = item
            deduped.append(item)
        return deduped

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse a PrimeABGB category HTML page via JSON-LD first, then WooCommerce HTML fallback."""
        if not html_text or not isinstance(html_text, str):
            return []

        try:
            if self._is_blocked_html(html_text):
                return []

            # 1. Primary extraction: schema.org JSON-LD Product / @graph / ItemList
            listings = self._parse_jsonld(html_text, category)

            # 2. Fallback extraction: PrimeABGB WooCommerce product cards
            if not listings:
                if self._use_bs4():
                    try:
                        listings = self._parse_html_bs4(html_text, category)
                    except Exception:
                        listings = self._parse_html_stdlib(html_text, category)
                else:
                    listings = self._parse_html_stdlib(html_text, category)

            return self._deduplicate_listings(listings)
        except Exception:
            return []

    def _resolve_categories(self, categories: Optional[Sequence[str]]) -> List[str]:
        if categories is None:
            return list(self.supported_categories)
        resolved: List[str] = []
        seen: Set[str] = set()
        for raw in categories:
            cat = str(raw or "").strip().lower()
            if cat and cat in self.CATEGORY_PATHS and cat not in seen:
                seen.add(cat)
                resolved.append(cat)
        return resolved

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously scrape requested PrimeABGB categories with per-category fault isolation."""
        selected = self._resolve_categories(categories)
        listings: List[StoreListing] = []
        for cat in selected:
            path = self.CATEGORY_PATHS.get(cat)
            if not path:
                continue
            url = f"{self.base_url.rstrip('/')}{path}"
            try:
                html_text = self.fetch_text(url)
                listings.extend(self.parse_category_html(html_text, cat))
            except Exception:
                continue
        return listings

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Asynchronously scrape requested PrimeABGB categories with per-category fault isolation."""
        selected = self._resolve_categories(categories)
        cats: List[str] = []
        tasks = []
        for cat in selected:
            path = self.CATEGORY_PATHS.get(cat)
            if not path:
                continue
            url = f"{self.base_url.rstrip('/')}{path}"
            cats.append(cat)
            tasks.append(self.afetch_text(url))

        if not tasks:
            return []

        pages = await asyncio.gather(*tasks, return_exceptions=True)
        listings: List[StoreListing] = []
        for cat, page in zip(cats, pages):
            if not isinstance(page, str):
                continue
            try:
                listings.extend(self.parse_category_html(page, cat))
            except Exception:
                continue
        return listings
