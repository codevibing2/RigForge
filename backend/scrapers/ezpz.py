"""EZPZ Solutions (ezpzsolutions.in) WooCommerce store scraper plugin for RigForge."""

from __future__ import annotations

import asyncio
import html
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from . import base as _base
from .base import BaseScraper, HAS_BS4, StoreListing, clean_price, extract_jsonld_products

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

_CARD_CONTAINER_TAGS: Set[str] = {"li", "article", "div"}

_CARD_CLASSES: Set[str] = {
    "product-grid-item",
    "product-card",
    "type-product",
}

_TRACKING_PARAMS: Set[str] = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "_ga",
    "_gl",
}

_OUT_OF_STOCK_CLASSES: Set[str] = {
    "outofstock",
    "out-of-stock",
    "sold-out",
    "soldout",
    "unavailable",
}

_NON_PRODUCT_LINK_CLASSES: Set[str] = {
    "add_to_cart_button",
    "ajax_add_to_cart",
    "added_to_cart",
    "compare",
    "wishlist",
    "add_to_wishlist",
    "yith-wcwl-add-to-wishlist",
    "quick-view",
    "quick-view-button",
}

_OUT_OF_STOCK_TEXT_RE = re.compile(
    r"\b(?:out\s+of\s+stock|sold\s+out|currently\s+unavailable|discontinued)\b",
    re.IGNORECASE,
)

_CLOUDFLARE_MARKERS: Tuple[str, ...] = (
    "cf-browser-verification",
    "cf_chl_opt",
    "cf-challenge-running",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "enable javascript and cookies to continue",
    "/cdn-cgi/challenge-platform/",
)

_MPN_SPEC_EXCLUDE_RE = re.compile(
    r"^(?:"
    r"\d+x\d+(?:gb|tb|mb)|"
    r"\d+(?:gb|tb|mb)x\d+|"
    r"\d+(?:gb|tb|mb|mhz|ghz|hz|ms|mm|w|v|a|p|k)|"
    r"cl\d+|"
    r"ddr\d+[a-z]?|"
    r"gen\d+(?:x\d+)?|"
    r"pcie\d+(?:\.\d+)?|"
    r"am\d+|"
    r"lga\d+|"
    r"wifi\d+[a-z]?|"
    r"usb\d+(?:\.\d+)?|"
    r"80\+.*|"
    r"m\.2|"
    r"nvme|"
    r"rgb|argb|"
    r"atx|matx|itx|eatx"
    r")$",
    re.IGNORECASE,
)

_MPN_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{3,38}[A-Za-z0-9]$")


def _clean_text(text: Any) -> str:
    """Decode HTML entities and collapse runs of whitespace."""
    if text is None:
        return ""
    return " ".join(html.unescape(str(text)).split()).strip()


def _extract_mpn_from_title(title: str) -> str:
    """Extract a likely manufacturer part number from parenthesized tokens in a product title."""
    if not title:
        return ""
    candidates = re.findall(r"\(([^()]{4,40})\)", title)
    for raw in reversed(candidates):
        token = raw.strip()
        if not token or " " in token:
            continue
        if not _MPN_TOKEN_RE.match(token):
            continue
        if not (re.search(r"[A-Za-z]", token) and re.search(r"\d", token)):
            continue
        if _MPN_SPEC_EXCLUDE_RE.match(token):
            continue
        return token
    return ""


def _strip_label_prefix(value: str, label: str) -> str:
    """Remove leading 'SKU:' or 'MPN:' prefixes from text values."""
    cleaned = _clean_text(value)
    if not cleaned:
        return ""
    return re.sub(rf"^{re.escape(label)}\s*[:#-]?\s*", "", cleaned, flags=re.IGNORECASE).strip()


def _is_cloudflare_challenge(html_text: str) -> bool:
    """Detect Cloudflare / bot-block interstitial pages with no product markup."""
    low = html_text.lower()
    if "<title>just a moment...</title>" in low or "attention required! | cloudflare" in low:
        return True
    if any(marker in low for marker in _CLOUDFLARE_MARKERS):
        if "woocommerce-loop-product__title" not in low and "application/ld+json" not in low:
            return True
    return False


def _parse_srcset_first(srcset: str) -> str:
    """Return the first URL from an HTML srcset attribute."""
    for part in srcset.split(","):
        token = part.strip().split(" ")[0].strip()
        if token and not token.lower().startswith("data:"):
            return token
    return ""


class _SimpleNode:
    """Minimal stdlib DOM node used when BeautifulSoup is unavailable."""

    __slots__ = ("tag", "attrs", "classes", "children", "text_parts", "parent")

    def __init__(self, tag: str, attrs: Dict[str, Optional[str]], parent: Optional["_SimpleNode"] = None) -> None:
        self.tag = tag
        self.attrs = attrs
        class_raw = attrs.get("class") or ""
        self.classes: Set[str] = {c.lower() for c in class_raw.split() if c}
        self.children: List[_SimpleNode] = []
        self.text_parts: List[str] = []
        self.parent = parent

    def has_class(self, name: str) -> bool:
        return name.lower() in self.classes

    def attr(self, name: str) -> str:
        val = self.attrs.get(name.lower())
        return "" if val is None else str(val).strip()

    def has_attr(self, name: str) -> bool:
        return name.lower() in self.attrs

    def text(self, *, exclude_tags: Tuple[str, ...] = ("script", "style")) -> str:
        parts: List[str] = []
        self._collect_text(parts, exclude_tags)
        return " ".join("".join(parts).split()).strip()

    def _collect_text(self, out: List[str], exclude_tags: Tuple[str, ...]) -> None:
        if self.tag in exclude_tags:
            return
        if self.text_parts:
            out.append(" ".join(self.text_parts))
        for child in self.children:
            if child.tag not in exclude_tags:
                out.append(" ")
                child._collect_text(out, exclude_tags)

    def iter_descendants(self) -> Iterator["_SimpleNode"]:
        for child in self.children:
            yield child
            yield from child.iter_descendants()

    def find_all(self, predicate: Callable[["_SimpleNode"], bool]) -> List["_SimpleNode"]:
        return [node for node in self.iter_descendants() if predicate(node)]

    def find_first(self, predicate: Callable[["_SimpleNode"], bool]) -> Optional["_SimpleNode"]:
        for node in self.iter_descendants():
            if predicate(node):
                return node
        return None


class _SimpleHTMLParser(HTMLParser):
    """Pure-stdlib fault-tolerant HTML tree builder for `.pyz` compatibility without bs4."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _SimpleNode("document", {})
        self._stack: List[_SimpleNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map: Dict[str, Optional[str]] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = v
        parent = self._stack[-1]
        node = _SimpleNode(t, attr_map, parent=parent)
        parent.children.append(node)
        if t not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map: Dict[str, Optional[str]] = {}
        for k, v in attrs:
            if k:
                attr_map[k.lower()] = v
        parent = self._stack[-1]
        node = _SimpleNode(t, attr_map, parent=parent)
        parent.children.append(node)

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
            self._stack[-1].text_parts.append(data)


def _parse_simple_dom(html_text: str) -> _SimpleNode:
    parser = _SimpleHTMLParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass
    return parser.root


class EzpzScraper(BaseScraper):
    """Scraper plugin for EZPZ Solutions (WooCommerce storefront, India/INR)."""

    store_id = "ezpz"
    retailer_name = "EZPZ Solutions"
    base_url = "https://ezpzsolutions.in"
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
        "cpu": "/product-category/processors/",
        "gpu": "/product-category/graphics-cards/",
        "motherboard": "/product-category/motherboards/",
        "ram": "/product-category/memory/",
        "storage": "/product-category/storage/",
        "psu": "/product-category/power-supply/",
        "case": "/product-category/cabinets/",
        "cooler": "/product-category/cpu-coolers/",
        "monitor": "/product-category/monitors/",
    }

    # ------------------------------------------------------------------
    # URL, normalization & deduplication helpers
    # ------------------------------------------------------------------

    def _canonicalize_url(self, raw_url: str) -> str:
        """Resolve relative URLs against base_url and strip tracking params & fragments."""
        raw = html.unescape(str(raw_url or "")).strip()
        if not raw:
            return ""
        low = raw.lower()
        if low.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
            return ""

        abs_url = urllib.parse.urljoin(self.base_url.rstrip("/") + "/", raw)
        try:
            parts = urllib.parse.urlsplit(abs_url)
        except Exception:
            return ""
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            return ""

        filtered_query = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(filtered_query)
        return urllib.parse.urlunsplit(
            (parts.scheme.lower(), parts.netloc.lower(), parts.path, query, "")
        )

    def _resolve_image_url(self, raw_url: str) -> str:
        raw = html.unescape(str(raw_url or "")).strip()
        if not raw or raw.lower().startswith("data:"):
            return ""
        return self._canonicalize_url(raw)

    @staticmethod
    def _normalize_title_key(title: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()

    @staticmethod
    def _listing_richness(item: StoreListing) -> int:
        return (
            int(bool(item.sku))
            + int(bool(item.mpn))
            + int(bool(item.vendor))
            + int(bool(item.image_url))
            + int(item.mrp_inr > 0)
            + int(item.in_stock)
        )

    @staticmethod
    def _merge_missing_fields(primary: StoreListing, secondary: StoreListing) -> None:
        if not primary.sku and secondary.sku:
            primary.sku = secondary.sku
        if not primary.mpn and secondary.mpn:
            primary.mpn = secondary.mpn
        if not primary.vendor and secondary.vendor:
            primary.vendor = secondary.vendor
        if not primary.image_url and secondary.image_url:
            primary.image_url = secondary.image_url
        if primary.mrp_inr <= 0 and secondary.mrp_inr > primary.price_inr:
            primary.mrp_inr = secondary.mrp_inr

    def _deduplicate_listings(
        self,
        listings: Sequence[StoreListing],
        *,
        prefer_richer: bool = False,
    ) -> List[StoreListing]:
        """Deduplicate valid listings by canonical product URL or normalized title."""
        base_norm = self.base_url.rstrip("/").lower()
        seen_urls: Dict[str, int] = {}
        seen_titles: Dict[str, int] = {}
        result: List[StoreListing] = []

        for item in listings:
            if not item.is_valid():
                continue
            url_key = item.url.rstrip("/").lower()
            if not url_key or url_key == base_norm:
                url_key = ""
            title_key = self._normalize_title_key(item.title)

            existing_idx: Optional[int] = None
            if url_key and url_key in seen_urls:
                existing_idx = seen_urls[url_key]
            elif title_key and title_key in seen_titles:
                existing_idx = seen_titles[title_key]

            if existing_idx is not None:
                if prefer_richer:
                    existing = result[existing_idx]
                    if self._listing_richness(item) > self._listing_richness(existing):
                        self._merge_missing_fields(item, existing)
                        result[existing_idx] = item
                    else:
                        self._merge_missing_fields(existing, item)
                continue

            idx = len(result)
            if url_key:
                seen_urls[url_key] = idx
            if title_key:
                seen_titles[title_key] = idx
            result.append(item)
        return result

    # ------------------------------------------------------------------
    # 1. Primary JSON-LD extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_availability(raw_avail: Any) -> Tuple[bool, str]:
        if not raw_avail:
            return True, "In Stock"
        low = str(raw_avail).strip().lower()
        if any(tok in low for tok in ("outofstock", "out_of_stock", "soldout", "sold_out", "discontinued")):
            return False, "Out of Stock"
        if "preorder" in low or "pre_order" in low:
            return True, "Pre-Order"
        if "backorder" in low or "back_order" in low:
            return True, "Backorder"
        return True, "In Stock"

    @staticmethod
    def _extract_price_spec(spec: Any) -> Tuple[float, float]:
        """Extract (sale_price, list_price/mrp) from schema.org priceSpecification."""
        specs = spec if isinstance(spec, list) else ([spec] if isinstance(spec, dict) else [])
        price = 0.0
        mrp = 0.0
        for entry in specs:
            if not isinstance(entry, dict):
                continue
            val = clean_price(entry.get("price") or entry.get("minPrice"))
            if val <= 0:
                continue
            p_type = str(entry.get("priceType") or "").lower()
            if any(tok in p_type for tok in ("listprice", "srp", "msrp", "strikethrough")):
                mrp = max(mrp, val)
            else:
                if price <= 0 or val < price:
                    price = val
        return price, mrp

    def _extract_offer_details(self, offers_raw: Any) -> Tuple[float, float, bool, str, str, str]:
        """Return (price_inr, mrp_inr, in_stock, stock_text, offer_url, offer_sku)."""
        if not offers_raw:
            return 0.0, 0.0, True, "In Stock", "", ""

        candidates: List[Dict[str, Any]] = []
        if isinstance(offers_raw, dict):
            candidates.append(offers_raw)
        elif isinstance(offers_raw, list):
            candidates.extend(x for x in offers_raw if isinstance(x, dict))

        best_in_stock: Optional[Tuple[float, float, bool, str, str, str]] = None
        best_any: Optional[Tuple[float, float, bool, str, str, str]] = None

        for offer in candidates:
            offer_type = str(offer.get("@type") or "").lower()
            price = clean_price(offer.get("price"))
            low_price = clean_price(offer.get("lowPrice"))
            high_price = clean_price(offer.get("highPrice"))
            spec_price, spec_mrp = self._extract_price_spec(offer.get("priceSpecification"))

            if price <= 0:
                price = low_price if low_price > 0 else spec_price

            mrp = 0.0
            if high_price > price:
                mrp = high_price
            if spec_mrp > price:
                mrp = max(mrp, spec_mrp)

            in_stock, stock_text = self._parse_availability(offer.get("availability"))
            offer_url = str(offer.get("url") or "").strip()
            offer_sku = str(offer.get("sku") or "").strip()

            # AggregateOffer may embed nested concrete Offer nodes
            nested = offer.get("offers")
            if nested and ("aggregateoffer" in offer_type or price <= 0 or not offer.get("availability")):
                n_price, n_mrp, n_stock, n_text, n_url, n_sku = self._extract_offer_details(nested)
                if price <= 0 and n_price > 0:
                    price = n_price
                if n_mrp > price:
                    mrp = max(mrp, n_mrp)
                if not offer.get("availability") and n_price > 0:
                    in_stock, stock_text = n_stock, n_text
                if not offer_url and n_url:
                    offer_url = n_url
                if not offer_sku and n_sku:
                    offer_sku = n_sku

            if price <= 0:
                continue

            entry = (price, mrp if mrp > price else 0.0, in_stock, stock_text, offer_url, offer_sku)
            if in_stock:
                if best_in_stock is None or entry[0] < best_in_stock[0]:
                    best_in_stock = entry
            if best_any is None or entry[0] < best_any[0]:
                best_any = entry

        chosen = best_in_stock or best_any
        return chosen if chosen is not None else (0.0, 0.0, True, "In Stock", "", "")

    def _extract_jsonld_listings(self, html_text: str, category: str) -> List[StoreListing]:
        listings: List[StoreListing] = []
        for node in extract_jsonld_products(html_text):
            if not isinstance(node, dict):
                continue
            title = _clean_text(node.get("name"))
            if not title:
                continue

            price_inr, mrp_inr, in_stock, stock_text, offer_url, offer_sku = self._extract_offer_details(
                node.get("offers")
            )
            if price_inr <= 0:
                continue

            raw_url = str(node.get("url") or offer_url or "").strip()
            if not raw_url:
                node_id = str(node.get("@id") or "").strip()
                if node_id.startswith(("http://", "https://", "/")):
                    raw_url = node_id
            url = self._canonicalize_url(raw_url) or self.base_url

            sku = _clean_text(node.get("sku") or offer_sku)
            mpn = _clean_text(node.get("mpn") or node.get("productID") or "") or _extract_mpn_from_title(title)

            brand_raw = node.get("brand") or node.get("manufacturer")
            vendor = ""
            if isinstance(brand_raw, dict):
                vendor = _clean_text(brand_raw.get("name"))
            elif isinstance(brand_raw, list) and brand_raw:
                first_brand = brand_raw[0]
                vendor = _clean_text(first_brand.get("name") if isinstance(first_brand, dict) else first_brand)
            elif brand_raw:
                vendor = _clean_text(brand_raw)

            img_raw = node.get("image")
            image_url = ""
            if isinstance(img_raw, list):
                for item in img_raw:
                    cand = item.get("url") or item.get("contentUrl") if isinstance(item, dict) else item
                    image_url = self._resolve_image_url(str(cand or ""))
                    if image_url:
                        break
            elif isinstance(img_raw, dict):
                image_url = self._resolve_image_url(str(img_raw.get("url") or img_raw.get("contentUrl") or ""))
            elif img_raw:
                image_url = self._resolve_image_url(str(img_raw))

            raw_specs: Dict[str, Any] = {"source": "jsonld"}
            if mpn:
                raw_specs["mpn"] = mpn
            if vendor:
                raw_specs["brand"] = vendor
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
                    vendor=vendor,
                    mpn=mpn,
                )
            )
        return listings

    # ------------------------------------------------------------------
    # 2A. WooCommerce HTML card fallback (BeautifulSoup path)
    # ------------------------------------------------------------------

    @staticmethod
    def _bs4_select_cards(soup: Any) -> List[Any]:
        """Select individual product card elements without duplicating nested wrappers."""
        raw_cards = soup.select("li.product, .product-grid-item, .product-card, .type-product")
        candidates = [el for el in raw_cards if getattr(el, "name", "") in _CARD_CONTAINER_TAGS]
        if not candidates:
            return []

        candidate_ids = {id(el) for el in candidates}
        # Drop multi-product wrapper containers that enclose 2+ sibling card candidates
        filtered: List[Any] = []
        for el in candidates:
            nested_count = sum(1 for desc in el.find_all(_CARD_CONTAINER_TAGS) if id(desc) in candidate_ids)
            if nested_count >= 2:
                continue
            filtered.append(el)

        kept_ids = {id(el) for el in filtered}
        # Keep outermost single-product card so classes like `li.product.outofstock` are preserved
        final_cards: List[Any] = []
        for el in filtered:
            has_kept_ancestor = any(id(anc) in kept_ids for anc in el.parents)
            if not has_kept_ancestor:
                final_cards.append(el)
        return final_cards

    @staticmethod
    def _bs4_extract_prices(card: Any) -> Tuple[float, float]:
        """Extract (price_inr, mrp_inr) preferring <ins> as sale price and <del> as MRP."""
        container = card.select_one(".price") or card.select_one(".product-price") or card

        ins_el = container.find("ins")
        del_el = container.find(["del", "s"])

        price_inr = clean_price(ins_el.get_text(" ", strip=True)) if ins_el else 0.0
        mrp_inr = clean_price(del_el.get_text(" ", strip=True)) if del_el else 0.0

        if price_inr <= 0:
            # Find price amounts not nested inside <del>/<s>
            amount_els = container.select(".woocommerce-Price-amount, .amount")
            for amt in amount_els:
                if amt.find_parent(["del", "s"]) is not None:
                    continue
                val = clean_price(amt.get_text(" ", strip=True))
                if val > 0:
                    price_inr = val
                    break

        if price_inr <= 0 and container is not card:
            # Strip <del>/<s> text from price container when amounts have no inner spans
            text_parts: List[str] = []
            for s in container.strings:
                parent = getattr(s, "parent", None)
                if parent is not None and (parent.name in ("del", "s") or parent.find_parent(["del", "s"]) is not None):
                    continue
                text_parts.append(str(s))
            price_inr = clean_price(" ".join(text_parts))

        if mrp_inr <= price_inr:
            mrp_inr = 0.0
        return price_inr, mrp_inr

    @staticmethod
    def _bs4_extract_stock(card: Any) -> Tuple[bool, str]:
        card_classes = {c.lower() for c in (card.get("class") or [])}
        if card_classes & _OUT_OF_STOCK_CLASSES:
            return False, "Out of Stock"

        if card.select_one(".out-of-stock, .outofstock, .sold-out, .soldout"):
            return False, "Out of Stock"

        for btn in card.select("button, input[type='submit'], a.button, .add_to_cart_button"):
            btn_classes = {c.lower() for c in (btn.get("class") or [])}
            if btn.has_attr("disabled") or "disabled" in btn_classes:
                return False, "Out of Stock"
            btn_text = _clean_text(btn.get_text(" ", strip=True))
            if _OUT_OF_STOCK_TEXT_RE.search(btn_text):
                return False, "Out of Stock"

        for stock_el in card.select(".stock, .stock-status, .availability, .product-label, .badge, .onsale"):
            if _OUT_OF_STOCK_TEXT_RE.search(_clean_text(stock_el.get_text(" ", strip=True))):
                return False, "Out of Stock"

        card_text = _clean_text(card.get_text(" ", strip=True))
        if _OUT_OF_STOCK_TEXT_RE.search(card_text):
            return False, "Out of Stock"

        return True, "In Stock"

    def _bs4_extract_url(self, card: Any) -> str:
        priority_selectors = (
            "a.woocommerce-LoopProduct-link[href]",
            ".woocommerce-loop-product__title a[href]",
            ".product-title a[href]",
            ".wd-entities-title a[href]",
            "h2 a[href]",
            "h3 a[href]",
        )
        for sel in priority_selectors:
            link = card.select_one(sel)
            if link and link.get("href"):
                url = self._canonicalize_url(str(link.get("href")))
                if url:
                    return url

        for link in card.select("a[href]"):
            href = str(link.get("href") or "").strip()
            if not href:
                continue
            link_classes = {c.lower() for c in (link.get("class") or [])}
            if link_classes & _NON_PRODUCT_LINK_CLASSES:
                continue
            if "add-to-cart=" in href.lower() or "add_to_wishlist" in href.lower():
                continue
            url = self._canonicalize_url(href)
            if url:
                return url
        return self.base_url

    def _bs4_extract_image(self, card: Any) -> str:
        img = (
            card.select_one("img.wp-post-image")
            or card.select_one("img.attachment-woocommerce_thumbnail")
            or card.find("img")
        )
        if not img:
            return ""
        for attr in ("data-src", "data-lazy-src", "data-original", "data-large_image", "src"):
            val = str(img.get(attr) or "").strip()
            if val and not val.lower().startswith("data:"):
                resolved = self._resolve_image_url(val)
                if resolved:
                    return resolved
        for attr in ("data-srcset", "srcset"):
            srcset = str(img.get(attr) or "").strip()
            if srcset:
                first = _parse_srcset_first(srcset)
                resolved = self._resolve_image_url(first)
                if resolved:
                    return resolved
        return ""

    @staticmethod
    def _bs4_extract_sku_mpn(card: Any, title: str) -> Tuple[str, str]:
        sku = ""
        mpn = ""

        for attr in ("data-product_sku", "data-sku"):
            val = _clean_text(card.get(attr))
            if val:
                sku = val
                break
        mpn = _clean_text(card.get("data-mpn"))

        if not sku:
            sku_holder = card.select_one("[data-product_sku], [data-sku]")
            if sku_holder:
                sku = _clean_text(sku_holder.get("data-product_sku") or sku_holder.get("data-sku"))

        if not sku:
            sku_el = card.select_one(".sku, .product-sku, [itemprop='sku']")
            if sku_el:
                sku = _strip_label_prefix(sku_el.get_text(" ", strip=True), "sku")

        if not mpn:
            mpn_holder = card.select_one("[data-mpn]")
            if mpn_holder:
                mpn = _clean_text(mpn_holder.get("data-mpn"))
        if not mpn:
            mpn_el = card.select_one(".mpn, [itemprop='mpn']")
            if mpn_el:
                mpn = _strip_label_prefix(mpn_el.get_text(" ", strip=True), "mpn")
        if not mpn:
            mpn = _extract_mpn_from_title(title)

        return sku, mpn

    def _extract_html_cards_bs4(self, html_text: str, category: str) -> List[StoreListing]:
        soup = self.parse_html(html_text)
        listings: List[StoreListing] = []
        title_selectors = (
            "h2.woocommerce-loop-product__title",
            ".woocommerce-loop-product__title",
            ".product-title a",
            ".product-title",
            ".wd-entities-title a",
            ".wd-entities-title",
            ".product-name a",
            ".product-name",
            "h2 a",
            "h3 a",
            "h2",
            "h3",
        )

        for card in self._bs4_select_cards(soup):
            title = ""
            for sel in title_selectors:
                el = card.select_one(sel)
                if el:
                    title = _clean_text(el.get_text(" ", strip=True))
                    if title:
                        break
            if not title:
                link = card.select_one("a.woocommerce-LoopProduct-link")
                if link:
                    title = _clean_text(link.get("title") or link.get_text(" ", strip=True))
            if not title:
                continue

            price_inr, mrp_inr = self._bs4_extract_prices(card)
            if price_inr <= 0:
                continue

            in_stock, stock_text = self._bs4_extract_stock(card)
            url = self._bs4_extract_url(card)
            image_url = self._bs4_extract_image(card)
            sku, mpn = self._bs4_extract_sku_mpn(card, title)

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
    # 2B. Pure-stdlib HTML card fallback (when HAS_BS4 is False)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_card_node(node: _SimpleNode) -> bool:
        if node.tag not in _CARD_CONTAINER_TAGS:
            return False
        if node.tag == "li" and "product" in node.classes:
            return True
        return bool(node.classes & _CARD_CLASSES)

    def _stdlib_select_cards(self, root: _SimpleNode) -> List[_SimpleNode]:
        candidates = root.find_all(self._is_card_node)
        if not candidates:
            return []
        candidate_ids = {id(n) for n in candidates}
        filtered: List[_SimpleNode] = []
        for node in candidates:
            nested_count = sum(1 for desc in node.iter_descendants() if id(desc) in candidate_ids)
            if nested_count >= 2:
                continue
            filtered.append(node)

        kept_ids = {id(n) for n in filtered}
        final_cards: List[_SimpleNode] = []
        for node in filtered:
            anc = node.parent
            has_kept_ancestor = False
            while anc is not None:
                if id(anc) in kept_ids:
                    has_kept_ancestor = True
                    break
                anc = anc.parent
            if not has_kept_ancestor:
                final_cards.append(node)
        return final_cards

    @staticmethod
    def _stdlib_extract_title(card: _SimpleNode) -> str:
        predicates: Tuple[Callable[[_SimpleNode], bool], ...] = (
            lambda n: n.tag == "h2" and n.has_class("woocommerce-loop-product__title"),
            lambda n: n.has_class("woocommerce-loop-product__title"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.has_class("product-title"),
            lambda n: n.has_class("product-title"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.has_class("wd-entities-title"),
            lambda n: n.has_class("wd-entities-title"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.has_class("product-name"),
            lambda n: n.has_class("product-name"),
            lambda n: n.tag == "a" and n.parent is not None and n.parent.tag in ("h2", "h3"),
            lambda n: n.tag in ("h2", "h3"),
        )
        for pred in predicates:
            el = card.find_first(pred)
            if el:
                title = _clean_text(el.text())
                if title:
                    return title
        link = card.find_first(lambda n: n.tag == "a" and n.has_class("woocommerce-loopproduct-link"))
        if link:
            return _clean_text(link.attr("title") or link.text())
        return ""

    @staticmethod
    def _has_ancestor_tag(node: _SimpleNode, tags: Set[str], stop_at: _SimpleNode) -> bool:
        cur = node.parent
        while cur is not None and cur is not stop_at:
            if cur.tag in tags:
                return True
            cur = cur.parent
        return False

    def _stdlib_extract_prices(self, card: _SimpleNode) -> Tuple[float, float]:
        container = (
            card.find_first(lambda n: n.has_class("price"))
            or card.find_first(lambda n: n.has_class("product-price"))
            or card
        )
        ins_el = container.find_first(lambda n: n.tag == "ins")
        del_el = container.find_first(lambda n: n.tag in ("del", "s"))

        price_inr = clean_price(ins_el.text()) if ins_el else 0.0
        mrp_inr = clean_price(del_el.text()) if del_el else 0.0

        if price_inr <= 0:
            amounts = container.find_all(
                lambda n: n.has_class("woocommerce-price-amount") or n.has_class("amount")
            )
            for amt in amounts:
                if self._has_ancestor_tag(amt, {"del", "s"}, container):
                    continue
                val = clean_price(amt.text())
                if val > 0:
                    price_inr = val
                    break

        if price_inr <= 0 and container is not card:
            price_inr = clean_price(container.text(exclude_tags=("del", "s", "script", "style")))

        if mrp_inr <= price_inr:
            mrp_inr = 0.0
        return price_inr, mrp_inr

    @staticmethod
    def _stdlib_extract_stock(card: _SimpleNode) -> Tuple[bool, str]:
        if card.classes & _OUT_OF_STOCK_CLASSES:
            return False, "Out of Stock"

        if card.find_first(lambda n: bool(n.classes & _OUT_OF_STOCK_CLASSES)):
            return False, "Out of Stock"

        buttons = card.find_all(
            lambda n: (
                n.tag == "button"
                or (n.tag == "input" and n.attr("type").lower() == "submit")
                or (n.tag == "a" and (n.has_class("button") or n.has_class("add_to_cart_button")))
            )
        )
        for btn in buttons:
            if btn.has_attr("disabled") or btn.has_class("disabled"):
                return False, "Out of Stock"
            if _OUT_OF_STOCK_TEXT_RE.search(_clean_text(btn.text())):
                return False, "Out of Stock"

        if _OUT_OF_STOCK_TEXT_RE.search(_clean_text(card.text())):
            return False, "Out of Stock"

        return True, "In Stock"

    def _stdlib_extract_url(self, card: _SimpleNode) -> str:
        priority_predicates: Tuple[Callable[[_SimpleNode], bool], ...] = (
            lambda n: n.tag == "a" and n.has_class("woocommerce-loopproduct-link") and bool(n.attr("href")),
            lambda n: (
                n.tag == "a"
                and bool(n.attr("href"))
                and n.parent is not None
                and (
                    n.parent.has_class("woocommerce-loop-product__title")
                    or n.parent.has_class("product-title")
                    or n.parent.has_class("wd-entities-title")
                    or n.parent.tag in ("h2", "h3")
                )
            ),
        )
        for pred in priority_predicates:
            link = card.find_first(pred)
            if link:
                url = self._canonicalize_url(link.attr("href"))
                if url:
                    return url

        for link in card.find_all(lambda n: n.tag == "a" and bool(n.attr("href"))):
            href = link.attr("href")
            if link.classes & _NON_PRODUCT_LINK_CLASSES:
                continue
            if "add-to-cart=" in href.lower() or "add_to_wishlist" in href.lower():
                continue
            url = self._canonicalize_url(href)
            if url:
                return url
        return self.base_url

    def _stdlib_extract_image(self, card: _SimpleNode) -> str:
        img = (
            card.find_first(lambda n: n.tag == "img" and n.has_class("wp-post-image"))
            or card.find_first(lambda n: n.tag == "img" and n.has_class("attachment-woocommerce_thumbnail"))
            or card.find_first(lambda n: n.tag == "img")
        )
        if not img:
            return ""
        for attr in ("data-src", "data-lazy-src", "data-original", "data-large_image", "src"):
            val = img.attr(attr)
            if val and not val.lower().startswith("data:"):
                resolved = self._resolve_image_url(val)
                if resolved:
                    return resolved
        for attr in ("data-srcset", "srcset"):
            srcset = img.attr(attr)
            if srcset:
                resolved = self._resolve_image_url(_parse_srcset_first(srcset))
                if resolved:
                    return resolved
        return ""

    @staticmethod
    def _stdlib_extract_sku_mpn(card: _SimpleNode, title: str) -> Tuple[str, str]:
        sku = _clean_text(card.attr("data-product_sku") or card.attr("data-sku"))
        mpn = _clean_text(card.attr("data-mpn"))

        if not sku:
            holder = card.find_first(lambda n: bool(n.attr("data-product_sku") or n.attr("data-sku")))
            if holder:
                sku = _clean_text(holder.attr("data-product_sku") or holder.attr("data-sku"))
        if not sku:
            sku_el = card.find_first(
                lambda n: n.has_class("sku") or n.has_class("product-sku") or n.attr("itemprop").lower() == "sku"
            )
            if sku_el:
                sku = _strip_label_prefix(sku_el.text(), "sku")

        if not mpn:
            holder = card.find_first(lambda n: bool(n.attr("data-mpn")))
            if holder:
                mpn = _clean_text(holder.attr("data-mpn"))
        if not mpn:
            mpn_el = card.find_first(lambda n: n.has_class("mpn") or n.attr("itemprop").lower() == "mpn")
            if mpn_el:
                mpn = _strip_label_prefix(mpn_el.text(), "mpn")
        if not mpn:
            mpn = _extract_mpn_from_title(title)

        return sku, mpn

    def _extract_html_cards_stdlib(self, html_text: str, category: str) -> List[StoreListing]:
        root = _parse_simple_dom(html_text)
        listings: List[StoreListing] = []
        for card in self._stdlib_select_cards(root):
            title = self._stdlib_extract_title(card)
            if not title:
                continue

            price_inr, mrp_inr = self._stdlib_extract_prices(card)
            if price_inr <= 0:
                continue

            in_stock, stock_text = self._stdlib_extract_stock(card)
            url = self._stdlib_extract_url(card)
            image_url = self._stdlib_extract_image(card)
            sku, mpn = self._stdlib_extract_sku_mpn(card, title)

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
    # Pagination helper & public category HTML parser
    # ------------------------------------------------------------------

    def _extract_next_page_url(self, html_text: str, current_url: str) -> str:
        """Find a WooCommerce 'next' pagination URL if present on the current page."""
        if not html_text:
            return ""
        patterns = (
            r'<link[^>]+rel=["\']next["\'][^>]+href=["\']([^"\']+)["\']',
            r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']next["\']',
            r'<a[^>]+class=["\'][^"\']*\bnext\b[^"\']*page-numbers[^"\']*["\'][^>]+href=["\']([^"\']+)["\']',
            r'<a[^>]+href=["\']([^"\']+)["\'][^>]+class=["\'][^"\']*\bnext\b[^"\']*page-numbers[^"\']*["\']',
        )
        for pat in patterns:
            m = re.search(pat, html_text, flags=re.IGNORECASE)
            if m:
                cand = self._canonicalize_url(m.group(1))
                if cand and cand.rstrip("/") != current_url.rstrip("/"):
                    return cand
        return ""

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse an EZPZ Solutions category page via JSON-LD first, then WooCommerce HTML fallback."""
        if not html_text or not isinstance(html_text, str) or not html_text.strip():
            return []

        cat = str(category or "").strip().lower()
        try:
            if _is_cloudflare_challenge(html_text):
                return []

            # 1. Primary extraction via schema.org JSON-LD
            jsonld_listings = self._extract_jsonld_listings(html_text, cat)
            if jsonld_listings:
                return self._deduplicate_listings(jsonld_listings, prefer_richer=True)

            # 2. Fallback to WooCommerce / Storefront product cards (BS4 or pure-stdlib)
            html_listings: List[StoreListing] = []
            if HAS_BS4 and _base.HAS_BS4:
                try:
                    html_listings = self._extract_html_cards_bs4(html_text, cat)
                except Exception:
                    html_listings = self._extract_html_cards_stdlib(html_text, cat)
            else:
                html_listings = self._extract_html_cards_stdlib(html_text, cat)

            return self._deduplicate_listings(html_listings)
        except Exception:
            return []

    # ------------------------------------------------------------------
    # Sync & async scrape entry points
    # ------------------------------------------------------------------

    def _resolve_categories(self, categories: Optional[Sequence[str]]) -> List[str]:
        raw = list(categories) if categories is not None else list(self.supported_categories)
        selected: List[str] = []
        seen: Set[str] = set()
        for item in raw:
            cat = str(item or "").strip().lower()
            if cat and cat in self.CATEGORY_PATHS and cat not in seen:
                seen.add(cat)
                selected.append(cat)
        return selected

    def _max_pages(self) -> int:
        try:
            val = int(self.config.get("max_pages", 1) or 1)
            return max(1, val)
        except (TypeError, ValueError):
            return 1

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously scrape EZPZ Solutions category pages, isolating per-category errors."""
        selected = self._resolve_categories(categories)
        max_pages = self._max_pages()
        base = self.base_url.rstrip("/")
        all_listings: List[StoreListing] = []

        for cat in selected:
            path = self.CATEGORY_PATHS.get(cat)
            if not path:
                continue
            cat_listings: List[StoreListing] = []
            next_url = f"{base}{path}"
            visited: Set[str] = set()

            try:
                for _ in range(max_pages):
                    if not next_url or next_url in visited:
                        break
                    visited.add(next_url)
                    html_text = self.fetch_text(next_url)
                    page_items = self.parse_category_html(html_text, cat)
                    cat_listings.extend(page_items)
                    if not page_items:
                        break
                    next_url = self._extract_next_page_url(html_text, next_url)
            except Exception:
                # Isolate per-category fetch/parse errors so remaining categories still run
                pass

            all_listings.extend(self._deduplicate_listings(cat_listings))
        return all_listings

    async def _ascrape_category(self, cat: str, path: str, max_pages: int) -> List[StoreListing]:
        base = self.base_url.rstrip("/")
        cat_listings: List[StoreListing] = []
        next_url = f"{base}{path}"
        visited: Set[str] = set()

        try:
            for _ in range(max_pages):
                if not next_url or next_url in visited:
                    break
                visited.add(next_url)
                html_text = await self.afetch_text(next_url)
                page_items = self.parse_category_html(html_text, cat)
                cat_listings.extend(page_items)
                if not page_items:
                    break
                next_url = self._extract_next_page_url(html_text, next_url)
        except Exception:
            pass

        return self._deduplicate_listings(cat_listings)

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Asynchronously scrape EZPZ Solutions category pages, isolating per-category errors."""
        selected = self._resolve_categories(categories)
        max_pages = self._max_pages()
        tasks = [
            self._ascrape_category(cat, self.CATEGORY_PATHS[cat], max_pages)
            for cat in selected
            if cat in self.CATEGORY_PATHS
        ]
        if not tasks:
            return []

        results = await asyncio.gather(*tasks, return_exceptions=True)
        all_listings: List[StoreListing] = []
        for res in results:
            if isinstance(res, list):
                all_listings.extend(res)
        return all_listings
