"""Computech Store (computechstore.in) WooCommerce scraper plugin for RigForge."""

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
    StoreListing,
    clean_price,
    extract_jsonld_products,
)

# Markers that indicate an anti-bot / Cloudflare interstitial rather than a real catalog page.
_BLOCKED_MARKERS: Tuple[str, ...] = (
    "<title>just a moment",
    "attention required! | cloudflare",
    "cf-browser-verification",
    "id=\"challenge-running\"",
    "id='challenge-running'",
    "id=\"cf-challenge-running\"",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "__cf_chl_opt",
    "/_fs-ch-",
)

# Non-MPN parenthetical specs/annotations commonly seen in PC hardware titles.
_NON_MPN_PAREN_RE = re.compile(
    r"^(?:"
    r"\d+\s*x\s*\d+\s*(?:gb|tb|mb|mm)"
    r"|\d+(?:\.\d+)?\s*(?:gb|tb|mb|ghz|mhz|mt/s|mts|w|watts?|mm|hz|ms|inch|in|cm|years?|yrs?|pin|cores?|threads?)"
    r"|ddr[345](?:-\d+)?"
    r"|pcie\s*(?:gen\s*)?\d(?:\.\d)?"
    r"|gen\s*\d"
    r"|atx\s*\d(?:\.\d)?"
    r"|cl\d{2}"
    r"|lga\s*\d{4}"
    r"|am[45]"
    r"|wi-?fi\s*\d[e]?"
    r"|80\+\s*\w+"
    r"|rev\.?\s*\d(?:\.\d)?"
    r"|v\d(?:\.\d)?"
    r"|bulk|oem|tray|box|black|white|grey|gray|silver|red|blue|rgb|argb|wifi|non-?wifi"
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

_CARD_CLASSES: Set[str] = {
    "product-grid-item",
    "wd-product",
    "product-small",
    "product-wrapper",
}

_OUT_OF_STOCK_CLASSES: Set[str] = {
    "outofstock",
    "out-of-stock",
    "sold-out",
    "soldout",
    "outofstock-badge",
}

_OUT_OF_STOCK_PHRASES: Tuple[str, ...] = (
    "out of stock",
    "sold out",
    "currently unavailable",
)

_OUT_OF_STOCK_BUTTON_PHRASES: Tuple[str, ...] = (
    "read more",
    "out of stock",
    "sold out",
    "notify me",
    "unavailable",
)


def _clean_text(text: Any) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", html.unescape(str(text))).strip()


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _extract_mpn_from_title(title: str) -> str:
    """Extract a likely manufacturer part number from parenthesized/bracketed title segments."""
    if not title:
        return ""
    for match in re.finditer(r"[\(\[]([^()\[\]]{5,48})[\)\]]", title):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        if _NON_MPN_PAREN_RE.match(candidate):
            continue
        lower = candidate.lower()
        if any(
            word in lower
            for word in (
                "warranty",
                "without",
                "with ",
                "cooler",
                "edition",
                "series",
                "included",
                "processor",
                "graphics",
                "motherboard",
                "memory",
                "cabinet",
                "monitor",
                "supply",
                "front",
                "glass",
                "mesh",
            )
        ):
            continue
        # Require at least one letter and one digit, mostly uppercase/code characters, max 2 space-separated tokens.
        tokens = candidate.split()
        if len(tokens) > 2:
            continue
        if not (re.search(r"[A-Za-z]", candidate) and re.search(r"\d", candidate)):
            continue
        if len(re.sub(r"[^A-Za-z0-9]", "", candidate)) < 6:
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-/_.\s]{4,46}", candidate):
            continue
        # Prefer uppercase or mixed code-like tokens (e.g. 100-100001084WOF, GV-N5080AERO OC-16GD, BX8071514600KF).
        letters = [ch for ch in candidate if ch.isalpha()]
        upper_ratio = sum(1 for ch in letters if ch.isupper()) / max(1, len(letters))
        if upper_ratio >= 0.7:
            return candidate
    return ""


def _parse_availability(val: Any) -> Tuple[bool, str]:
    """Interpret schema.org availability strings/URIs into (in_stock, stock_text)."""
    if val is None or val == "":
        return True, "In Stock"
    raw = str(val).strip().lower()
    if any(tok in raw for tok in ("outofstock", "out_of_stock", "out of stock", "soldout", "sold out", "discontinued")):
        return False, "Out of Stock"
    if "backorder" in raw:
        return False, "Backorder"
    if "preorder" in raw or "pre-order" in raw:
        return True, "Pre-Order"
    if any(tok in raw for tok in ("instock", "in_stock", "in stock", "limitedavailability", "onlineonly", "instoreonly")):
        return True, "In Stock"
    return True, "In Stock"


def _extract_brand_name(brand: Any) -> str:
    if isinstance(brand, str):
        return _clean_text(brand)
    if isinstance(brand, dict):
        return _clean_text(brand.get("name") or brand.get("brand") or "")
    if isinstance(brand, list):
        for item in brand:
            found = _extract_brand_name(item)
            if found:
                return found
    return ""


def _extract_image_url(image: Any) -> str:
    if isinstance(image, str):
        return image.strip()
    if isinstance(image, dict):
        for key in ("url", "contentUrl", "src"):
            val = image.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    if isinstance(image, list):
        for item in image:
            found = _extract_image_url(item)
            if found:
                return found
    return ""


def _extract_mrp_from_offer(offer: Dict[str, Any], sale_price: float) -> float:
    spec = offer.get("priceSpecification")
    specs = spec if isinstance(spec, list) else ([spec] if isinstance(spec, dict) else [])
    for entry in specs:
        if not isinstance(entry, dict):
            continue
        ptype = str(entry.get("priceType") or "").lower()
        if any(k in ptype for k in ("listprice", "srp", "msrp", "regular", "strikethrough")):
            candidate = clean_price(entry.get("price"))
            if candidate > sale_price:
                return candidate
    return 0.0


def _pick_first_srcset_url(srcset: str) -> str:
    for part in srcset.split(","):
        token = part.strip().split()
        if token and token[0] and not token[0].startswith("data:"):
            return token[0]
    return ""


class _LiteElement:
    """Minimal stdlib DOM node used when BeautifulSoup is unavailable."""

    __slots__ = ("tag", "attrs", "classes", "children", "text_parts", "parent")

    def __init__(self, tag: str, attrs: Dict[str, str], parent: Optional["_LiteElement"] = None) -> None:
        self.tag = tag
        self.attrs = attrs
        cls_raw = attrs.get("class", "")
        self.classes: Set[str] = {c.lower() for c in cls_raw.split() if c}
        self.children: List[_LiteElement] = []
        self.text_parts: List[str] = []
        self.parent = parent

    def has_class(self, name: str) -> bool:
        return name.lower() in self.classes

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name.lower(), default)

    def iter_descendants(self, *, include_self: bool = False) -> Iterable["_LiteElement"]:
        if include_self:
            yield self
        stack = list(reversed(self.children))
        while stack:
            node = stack.pop()
            yield node
            if node.children:
                stack.extend(reversed(node.children))

    def get_text(self) -> str:
        parts: List[str] = []
        self._collect_text(parts)
        return _clean_text(" ".join(parts))

    def _collect_text(self, out: List[str]) -> None:
        if self.tag in ("script", "style", "noscript"):
            return
        if self.text_parts:
            out.extend(self.text_parts)
        for child in self.children:
            child._collect_text(out)


class _LiteHTMLTreeBuilder(HTMLParser):
    """Forgiving stdlib HTML tree builder for pure-stdlib `.pyz` compatibility."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _LiteElement("document", {})
        self._stack: List[_LiteElement] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): ("" if v is None else v) for k, v in attrs if k}
        parent = self._stack[-1]
        elem = _LiteElement(tag_l, attr_map, parent=parent)
        parent.children.append(elem)
        if tag_l not in _VOID_TAGS:
            self._stack.append(elem)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): ("" if v is None else v) for k, v in attrs if k}
        parent = self._stack[-1]
        elem = _LiteElement(tag_l, attr_map, parent=parent)
        parent.children.append(elem)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_l:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data and self._stack:
            self._stack[-1].text_parts.append(data)


class ComputechScraper(BaseScraper):
    """Store scraper plugin for Computech Store (computechstore.in)."""

    store_id = "computech"
    retailer_name = "Computech Store"
    base_url = "https://computechstore.in"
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

    # ------------------------------------------------------------------
    # URL & blocked-page helpers
    # ------------------------------------------------------------------

    def _canonicalize_url(self, raw_url: str, *, default: Optional[str] = None) -> str:
        """Resolve relative URLs to absolute canonical URLs, stripping `utm_*` params and `#fragment`."""
        fallback = self.base_url if default is None else default
        if not raw_url:
            return fallback
        cleaned = html.unescape(str(raw_url)).strip()
        if not cleaned or cleaned.startswith("#"):
            return fallback
        lower = cleaned.lower()
        if lower.startswith(("javascript:", "mailto:", "tel:", "data:")):
            return fallback

        joined = urllib.parse.urljoin(self.base_url.rstrip("/") + "/", cleaned)
        parsed = urllib.parse.urlsplit(joined)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return fallback

        filtered_qs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_")
        ]
        query = urllib.parse.urlencode(filtered_qs, doseq=True)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))

    @staticmethod
    def _is_blocked_html(html_text: str) -> bool:
        if not html_text or not html_text.strip():
            return True
        sample = html_text[:20000].lower()
        return any(marker in sample for marker in _BLOCKED_MARKERS)

    def _category_url(self, category: str) -> Optional[str]:
        cat = str(category or "").strip().lower()
        custom_paths = self.config.get("category_paths")
        if isinstance(custom_paths, dict) and cat in custom_paths:
            path = str(custom_paths[cat]).strip()
        else:
            path = self.CATEGORY_PATHS.get(cat, "")
        if not path:
            return None
        if path.startswith(("http://", "https://")):
            return path
        return f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"

    def _selected_categories(self, categories: Optional[Sequence[str]] = None) -> List[str]:
        if categories is None:
            return list(self.supported_categories)
        out: List[str] = []
        seen: Set[str] = set()
        for raw in categories:
            cat = str(raw or "").strip().lower()
            if cat and cat not in seen and self._category_url(cat):
                seen.add(cat)
                out.append(cat)
        return out

    # ------------------------------------------------------------------
    # JSON-LD primary parser
    # ------------------------------------------------------------------

    def _parse_jsonld_offers(self, raw_offers: Any) -> Tuple[float, float, bool, str, str]:
        """Return (price_inr, mrp_inr, in_stock, stock_text, offer_url) from JSON-LD offers."""
        if not raw_offers:
            return 0.0, 0.0, True, "In Stock", ""

        def _extract_offer_row(offer: Dict[str, Any]) -> Optional[Tuple[bool, float, float, str, str]]:
            price = clean_price(offer.get("price"))
            if price <= 0:
                price = clean_price(offer.get("lowPrice"))
            if price <= 0:
                spec = offer.get("priceSpecification")
                if isinstance(spec, dict):
                    price = clean_price(spec.get("price") or spec.get("minPrice"))
                elif isinstance(spec, list):
                    for s in spec:
                        if isinstance(s, dict):
                            p = clean_price(s.get("price") or s.get("minPrice"))
                            if p > 0:
                                price = p
                                break
            if price <= 0:
                return None
            mrp = _extract_mrp_from_offer(offer, price)
            in_stock, stock_text = _parse_availability(offer.get("availability"))
            offer_url = str(offer.get("url") or "").strip()
            return (in_stock, price, mrp, stock_text, offer_url)

        candidates: List[Tuple[bool, float, float, str, str]] = []
        items = raw_offers if isinstance(raw_offers, list) else [raw_offers]
        for item in items:
            if not isinstance(item, dict):
                continue
            nested = item.get("offers")
            nested_rows: List[Tuple[bool, float, float, str, str]] = []
            if isinstance(nested, (dict, list)):
                nested_list = nested if isinstance(nested, list) else [nested]
                for sub in nested_list:
                    if isinstance(sub, dict):
                        row = _extract_offer_row(sub)
                        if row is not None:
                            nested_rows.append(row)
            if nested_rows:
                candidates.extend(nested_rows)
            else:
                row = _extract_offer_row(item)
                if row is not None:
                    candidates.append(row)

        if not candidates:
            return 0.0, 0.0, True, "In Stock", ""

        # Prefer in-stock offers, then lowest positive price.
        candidates.sort(key=lambda row: (not row[0], row[1]))
        in_stock, price, mrp, stock_text, offer_url = candidates[0]
        return price, mrp, in_stock, stock_text, offer_url

    def _extract_from_jsonld(self, html_text: str, category: str) -> List[StoreListing]:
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

            price_inr, mrp_inr, in_stock, stock_text, offer_url = self._parse_jsonld_offers(node.get("offers"))
            if price_inr <= 0:
                continue

            raw_url = str(node.get("url") or offer_url or "").strip()
            if not raw_url:
                node_id = str(node.get("@id") or "").strip()
                if node_id.startswith(("http://", "https://")):
                    raw_url = node_id
            url = self._canonicalize_url(raw_url)

            sku = _clean_text(node.get("sku") or "")
            mpn = _clean_text(node.get("mpn") or "") or _extract_mpn_from_title(title)
            vendor = _extract_brand_name(node.get("brand"))
            raw_image = _extract_image_url(node.get("image"))
            image_url = self._canonicalize_url(raw_image, default="") if raw_image else ""

            raw_specs: Dict[str, Any] = {"source": "jsonld"}
            if mpn:
                raw_specs["mpn"] = mpn
            if vendor:
                raw_specs["brand"] = vendor

            listing = self.make_listing(
                title=title,
                price_inr=price_inr,
                in_stock=in_stock,
                url=url,
                sku=sku,
                category=category,
                raw_specs=raw_specs,
                mrp_inr=mrp_inr if mrp_inr > price_inr else 0.0,
                stock_text=stock_text,
                image_url=image_url,
                vendor=vendor,
                mpn=mpn,
            )
            if listing.is_valid():
                listings.append(listing)

        return listings

    # ------------------------------------------------------------------
    # WooCommerce HTML fallback (BeautifulSoup path)
    # ------------------------------------------------------------------

    @staticmethod
    def _bs4_is_product_link(href: str) -> bool:
        if not href:
            return False
        low = href.strip().lower()
        if low.startswith(("#", "javascript:", "mailto:", "tel:")):
            return False
        if "add-to-cart=" in low or low.endswith("/cart/") or "/compare" in low or "/wishlist" in low:
            return False
        return True

    def _bs4_extract_card(self, card: Any, category: str) -> Optional[StoreListing]:
        # 1. Title & canonical product URL
        title = ""
        raw_url = ""
        title_selectors = (
            "h2.woocommerce-loop-product__title a",
            "h2.woocommerce-loop-product__title",
            ".wd-entities-title a",
            ".wd-entities-title",
            ".product-title a",
            ".product-title",
            "h3.woocommerce-loop-product__title a",
            "h3.woocommerce-loop-product__title",
            ".woocommerce-loop-product__title a",
            ".woocommerce-loop-product__title",
            "a[href*='/product/'] h3",
            "h3 a[href*='/product/']",
            "h3",
        )
        for sel in title_selectors:
            el = card.select_one(sel)
            if el is not None:
                text = _clean_text(el.get_text(" ", strip=True))
                if text:
                    title = text
                    if el.name == "a" and self._bs4_is_product_link(str(el.get("href") or "")):
                        raw_url = str(el.get("href") or "")
                    else:
                        parent_a = el.find_parent("a", href=True)
                        if parent_a and self._bs4_is_product_link(str(parent_a.get("href") or "")):
                            raw_url = str(parent_a.get("href") or "")
                    break

        if not raw_url:
            for link_sel in (
                "a.woocommerce-LoopProduct-link[href]",
                ".product-element-top a[href]",
                ".product-image-link[href]",
                "a[href]",
            ):
                for a_el in card.select(link_sel):
                    href = str(a_el.get("href") or "")
                    if self._bs4_is_product_link(href):
                        raw_url = href
                        if not title:
                            cand = _clean_text(a_el.get("title") or a_el.get_text(" ", strip=True))
                            if cand:
                                title = cand
                        break
                if raw_url:
                    break

        if not title:
            return None

        # 2. Sale price vs Regular / MRP price
        sale_price = 0.0
        for sel in ("ins .woocommerce-Price-amount", "ins", ".sale-price .woocommerce-Price-amount", ".sale-price"):
            el = card.select_one(sel)
            if el is not None:
                p = clean_price(el.get_text(" ", strip=True))
                if p > 0:
                    sale_price = p
                    break

        regular_price = 0.0
        for sel in (
            "del .woocommerce-Price-amount",
            "del",
            ".regular-price .woocommerce-Price-amount",
            ".regular-price",
            "span.line-through",
            ".line-through",
        ):
            el = card.select_one(sel)
            if el is not None:
                p = clean_price(el.get_text(" ", strip=True))
                if p > 0:
                    regular_price = p
                    break

        price_inr = sale_price
        mrp_inr = regular_price if (sale_price > 0 and regular_price > sale_price) else 0.0

        if price_inr <= 0:
            for amount_el in card.select(".price .woocommerce-Price-amount, .woocommerce-Price-amount, .price"):
                if amount_el.find_parent("del") is not None:
                    continue
                p = clean_price(amount_el.get_text(" ", strip=True))
                if p > 0:
                    price_inr = p
                    break
            if price_inr <= 0:
                for span_el in card.select("span"):
                    span_classes = {str(c).lower() for c in (span_el.get("class") or [])}
                    if "line-through" in span_classes or span_el.find_parent("del") is not None:
                        continue
                    txt = _clean_text(span_el.get_text(" ", strip=True))
                    if "₹" in txt or txt.lower().startswith("rs"):
                        p = clean_price(txt)
                        if p > 0:
                            price_inr = p
                            break
            if price_inr > 0 and regular_price > price_inr:
                mrp_inr = regular_price
            elif price_inr <= 0 and regular_price > 0:
                price_inr = regular_price
                mrp_inr = 0.0

        if price_inr <= 0:
            return None

        # 3. Stock status
        in_stock = True
        stock_text = "In Stock"
        card_classes = {str(c).lower() for c in (card.get("class") or [])}
        if card_classes & _OUT_OF_STOCK_CLASSES:
            in_stock = False
            stock_text = "Out of Stock"
        elif card.select_one(".out-of-stock, .outofstock, .sold-out, .soldout, .outofstock-badge") is not None:
            in_stock = False
            stock_text = "Out of Stock"
        else:
            card_text_low = _clean_text(card.get_text(" ", strip=True)).lower()
            if any(phrase in card_text_low for phrase in _OUT_OF_STOCK_PHRASES):
                in_stock = False
                stock_text = "Out of Stock"
            else:
                for btn in card.select("a.button, button, .add_to_cart_button, .wd-add-btn a"):
                    btn_classes = {str(c).lower() for c in (btn.get("class") or [])}
                    btn_text = _clean_text(btn.get_text(" ", strip=True)).lower()
                    is_disabled = btn.has_attr("disabled") or "disabled" in btn_classes
                    if is_disabled or any(phrase in btn_text for phrase in _OUT_OF_STOCK_BUTTON_PHRASES):
                        in_stock = False
                        stock_text = "Out of Stock"
                        break

        # 4. SKU & MPN
        sku = _clean_text(card.get("data-product_sku") or card.get("data-sku") or "")
        if not sku:
            sku_holder = card.select_one("[data-product_sku], [data-sku]")
            if sku_holder is not None:
                sku = _clean_text(sku_holder.get("data-product_sku") or sku_holder.get("data-sku") or "")
        if not sku:
            sku_el = card.select_one(".sku, .product-sku, [itemprop='sku']")
            if sku_el is not None:
                sku = re.sub(r"^sku\s*[:#-]?\s*", "", _clean_text(sku_el.get_text(" ", strip=True)), flags=re.I)

        mpn = _clean_text(card.get("data-mpn") or "")
        if not mpn:
            mpn_el = card.select_one("[data-mpn], .mpn, [itemprop='mpn']")
            if mpn_el is not None:
                mpn = _clean_text(mpn_el.get("data-mpn") or mpn_el.get_text(" ", strip=True))
        if not mpn:
            mpn = _extract_mpn_from_title(title)

        # 5. Image URL
        image_url = ""
        img_el = card.select_one("img")
        if img_el is not None:
            for attr_name in ("data-src", "data-lazy-src", "data-original", "data-large_image", "src"):
                val = str(img_el.get(attr_name) or "").strip()
                if val and not val.lower().startswith("data:"):
                    image_url = self._canonicalize_url(val, default="")
                    if image_url:
                        break
            if not image_url:
                for ss_attr in ("data-srcset", "srcset"):
                    ss = str(img_el.get(ss_attr) or "").strip()
                    if ss:
                        first_u = _pick_first_srcset_url(ss)
                        if first_u:
                            image_url = self._canonicalize_url(first_u, default="")
                            if image_url:
                                break

        url = self._canonicalize_url(raw_url)
        raw_specs: Dict[str, Any] = {"source": "html"}
        if mpn:
            raw_specs["mpn"] = mpn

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
            mpn=mpn,
        )
        return listing if listing.is_valid() else None

    def _extract_from_html_bs4(self, html_text: str, category: str) -> List[StoreListing]:
        soup = self.parse_html(html_text)
        candidates = soup.select("li.product, .product-grid-item, .wd-product, .product-small, .product-wrapper")
        if not candidates:
            # Computech Tailwind/Alpine storefront product cards
            candidates = [
                el
                for el in soup.select("div.group")
                if el.select_one("a[href*='/product/']") is not None and el.select_one("h3") is not None
            ]
        if not candidates:
            return []

        candidate_ids = {id(el) for el in candidates}
        top_level_cards = []
        for el in candidates:
            if any(id(anc) in candidate_ids for anc in el.parents):
                continue
            top_level_cards.append(el)

        listings: List[StoreListing] = []
        for card in top_level_cards:
            try:
                listing = self._bs4_extract_card(card, category)
            except Exception:
                continue
            if listing is not None:
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # WooCommerce HTML fallback (Pure-stdlib HTMLParser path)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_card_node(node: _LiteElement) -> bool:
        if node.tag == "li" and node.has_class("product"):
            return True
        if node.classes & _CARD_CLASSES:
            return True
        if node.tag == "div" and node.has_class("group") and node.has_class("flex-col"):
            has_product_link = False
            has_h3 = False
            for desc in node.iter_descendants():
                if desc.tag == "a" and "/product/" in desc.attr("href").lower():
                    has_product_link = True
                elif desc.tag == "h3":
                    has_h3 = True
                if has_product_link and has_h3:
                    return True
        return False

    @staticmethod
    def _has_ancestor_tag(node: _LiteElement, tag_name: str, stop_at: _LiteElement) -> bool:
        cur = node.parent
        while cur is not None and cur is not stop_at:
            if cur.tag == tag_name:
                return True
            cur = cur.parent
        return False

    def _stdlib_extract_card(self, card: _LiteElement, category: str) -> Optional[StoreListing]:
        descendants = list(card.iter_descendants(include_self=True))

        # 1. Title & URL
        title = ""
        raw_url = ""
        title_classes = ("woocommerce-loop-product__title", "wd-entities-title", "product-title")

        for cls_name in title_classes:
            for node in descendants:
                if node.has_class(cls_name):
                    # Prefer child <a> inside title element if present
                    child_a = next(
                        (n for n in node.iter_descendants() if n.tag == "a" and self._bs4_is_product_link(n.attr("href"))),
                        None,
                    )
                    text = child_a.get_text() if child_a is not None else node.get_text()
                    if text:
                        title = text
                        if child_a is not None:
                            raw_url = child_a.attr("href")
                        elif node.tag == "a" and self._bs4_is_product_link(node.attr("href")):
                            raw_url = node.attr("href")
                        else:
                            cur = node.parent
                            while cur is not None and cur is not card.parent:
                                if cur.tag == "a" and self._bs4_is_product_link(cur.attr("href")):
                                    raw_url = cur.attr("href")
                                    break
                                cur = cur.parent
                        break
            if title:
                break

        if not title:
            for node in descendants:
                if node.tag == "h3":
                    text = node.get_text()
                    if text:
                        title = text
                        cur = node.parent
                        while cur is not None and cur is not card.parent:
                            if cur.tag == "a" and self._bs4_is_product_link(cur.attr("href")):
                                raw_url = cur.attr("href")
                                break
                            cur = cur.parent
                        break

        if not raw_url:
            for node in descendants:
                if node.tag == "a":
                    href = node.attr("href")
                    if self._bs4_is_product_link(href):
                        raw_url = href
                        if not title:
                            cand = _clean_text(node.attr("title") or node.get_text())
                            if cand:
                                title = cand
                        break

        if not title:
            return None

        # 2. Sale price vs Regular / MRP price
        sale_price = 0.0
        for node in descendants:
            if node.tag == "ins" or node.has_class("sale-price"):
                p = clean_price(node.get_text())
                if p > 0:
                    sale_price = p
                    break

        regular_price = 0.0
        for node in descendants:
            if node.tag == "del" or node.has_class("regular-price") or node.has_class("line-through"):
                p = clean_price(node.get_text())
                if p > 0:
                    regular_price = p
                    break

        price_inr = sale_price
        mrp_inr = regular_price if (sale_price > 0 and regular_price > sale_price) else 0.0

        if price_inr <= 0:
            for node in descendants:
                if node.has_class("woocommerce-price-amount") or node.has_class("price"):
                    if self._has_ancestor_tag(node, "del", card):
                        continue
                    p = clean_price(node.get_text())
                    if p > 0:
                        price_inr = p
                        break
            if price_inr <= 0:
                for node in descendants:
                    if node.tag == "span" and not node.has_class("line-through") and not self._has_ancestor_tag(node, "del", card):
                        txt = node.get_text()
                        if "₹" in txt or txt.lower().startswith("rs"):
                            p = clean_price(txt)
                            if p > 0:
                                price_inr = p
                                break
            if price_inr > 0 and regular_price > price_inr:
                mrp_inr = regular_price
            elif price_inr <= 0 and regular_price > 0:
                price_inr = regular_price
                mrp_inr = 0.0

        if price_inr <= 0:
            return None

        # 3. Stock status
        in_stock = True
        stock_text = "In Stock"
        if card.classes & _OUT_OF_STOCK_CLASSES:
            in_stock = False
            stock_text = "Out of Stock"
        elif any(n.classes & _OUT_OF_STOCK_CLASSES for n in descendants):
            in_stock = False
            stock_text = "Out of Stock"
        else:
            card_text_low = card.get_text().lower()
            if any(phrase in card_text_low for phrase in _OUT_OF_STOCK_PHRASES):
                in_stock = False
                stock_text = "Out of Stock"
            else:
                for node in descendants:
                    in_wd_add_btn = node.parent is not None and node.parent.has_class("wd-add-btn")
                    is_btn = (
                        node.tag == "button"
                        or (
                            node.tag == "a"
                            and (node.has_class("button") or node.has_class("add_to_cart_button") or in_wd_add_btn)
                        )
                    )
                    if not is_btn:
                        continue
                    is_disabled = "disabled" in node.attrs or node.has_class("disabled")
                    btn_text = node.get_text().lower()
                    if is_disabled or any(phrase in btn_text for phrase in _OUT_OF_STOCK_BUTTON_PHRASES):
                        in_stock = False
                        stock_text = "Out of Stock"
                        break

        # 4. SKU & MPN
        sku = ""
        for node in descendants:
            cand = _clean_text(node.attr("data-product_sku") or node.attr("data-sku"))
            if cand:
                sku = cand
                break
        if not sku:
            for node in descendants:
                if node.has_class("sku") or node.has_class("product-sku") or node.attr("itemprop").lower() == "sku":
                    cand = re.sub(r"^sku\s*[:#-]?\s*", "", node.get_text(), flags=re.I)
                    if cand:
                        sku = cand
                        break

        mpn = ""
        for node in descendants:
            cand = _clean_text(node.attr("data-mpn"))
            if cand:
                mpn = cand
                break
        if not mpn:
            for node in descendants:
                if node.has_class("mpn") or node.attr("itemprop").lower() == "mpn":
                    cand = node.get_text()
                    if cand:
                        mpn = cand
                        break
        if not mpn:
            mpn = _extract_mpn_from_title(title)

        # 5. Image URL
        image_url = ""
        for node in descendants:
            if node.tag != "img":
                continue
            for attr_name in ("data-src", "data-lazy-src", "data-original", "data-large_image", "src"):
                val = node.attr(attr_name).strip()
                if val and not val.lower().startswith("data:"):
                    image_url = self._canonicalize_url(val, default="")
                    if image_url:
                        break
            if not image_url:
                for ss_attr in ("data-srcset", "srcset"):
                    ss = node.attr(ss_attr).strip()
                    if ss:
                        first_u = _pick_first_srcset_url(ss)
                        if first_u:
                            image_url = self._canonicalize_url(first_u, default="")
                            if image_url:
                                break
            if image_url:
                break

        url = self._canonicalize_url(raw_url)
        raw_specs: Dict[str, Any] = {"source": "html_stdlib"}
        if mpn:
            raw_specs["mpn"] = mpn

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
            mpn=mpn,
        )
        return listing if listing.is_valid() else None

    def _extract_from_html_stdlib(self, html_text: str, category: str) -> List[StoreListing]:
        builder = _LiteHTMLTreeBuilder()
        try:
            builder.feed(html_text)
            builder.close()
        except Exception:
            return []

        top_cards: List[_LiteElement] = []
        stack: List[_LiteElement] = list(reversed(builder.root.children))
        while stack:
            node = stack.pop()
            if self._is_card_node(node):
                top_cards.append(node)
                continue  # Do not double-match nested wrappers inside a matched card
            if node.children:
                stack.extend(reversed(node.children))

        listings: List[StoreListing] = []
        for card in top_cards:
            try:
                listing = self._stdlib_extract_card(card, category)
            except Exception:
                continue
            if listing is not None:
                listings.append(listing)
        return listings

    # ------------------------------------------------------------------
    # Deduplication & main HTML parser entry point
    # ------------------------------------------------------------------

    def _deduplicate_listings(self, listings: Sequence[StoreListing]) -> List[StoreListing]:
        base_norm = self.base_url.rstrip("/").lower()
        seen_by_url: Dict[str, StoreListing] = {}
        seen_by_title: Dict[str, StoreListing] = {}
        deduped: List[StoreListing] = []

        for item in listings:
            if not item.is_valid():
                continue
            url_key = item.url.rstrip("/").lower()
            title_key = _normalize_title_key(item.title)

            has_specific_url = bool(url_key and url_key != base_norm)
            existing: Optional[StoreListing] = None
            if has_specific_url and url_key in seen_by_url:
                existing = seen_by_url[url_key]
            elif title_key and title_key in seen_by_title:
                existing = seen_by_title[title_key]

            if existing is not None:
                if existing.mrp_inr <= existing.price_inr and item.mrp_inr > existing.price_inr:
                    existing.mrp_inr = item.mrp_inr
                if not existing.sku and item.sku:
                    existing.sku = item.sku
                if not existing.mpn and item.mpn:
                    existing.mpn = item.mpn
                if not existing.vendor and item.vendor:
                    existing.vendor = item.vendor
                if not existing.image_url and item.image_url:
                    existing.image_url = item.image_url
                if existing.url.rstrip("/").lower() == base_norm and has_specific_url:
                    existing.url = item.url
                if item.raw_specs:
                    for key, val in item.raw_specs.items():
                        if key not in existing.raw_specs or not existing.raw_specs[key]:
                            existing.raw_specs[key] = val
                if has_specific_url and url_key not in seen_by_url:
                    seen_by_url[url_key] = existing
                if title_key and title_key not in seen_by_title:
                    seen_by_title[title_key] = existing
                continue

            if has_specific_url:
                seen_by_url[url_key] = item
            if title_key:
                seen_by_title[title_key] = item
            deduped.append(item)

        return deduped

    def parse_category_html(self, html_text: str, category: str) -> List[StoreListing]:
        """Parse a Computech Store WooCommerce category page into deduplicated ``StoreListing`` objects."""
        if not isinstance(html_text, str) or not html_text.strip():
            return []
        if self._is_blocked_html(html_text):
            return []

        cat = str(category or "").strip().lower()
        combined: List[StoreListing] = []

        # 1. Primary extraction via JSON-LD
        combined.extend(self._extract_from_jsonld(html_text, cat))

        # 2. HTML fallback for WooCommerce product cards (BS4 when installed, pure-stdlib otherwise)
        html_listings: List[StoreListing] = []
        if HAS_BS4 and _base.HAS_BS4:
            try:
                html_listings = self._extract_from_html_bs4(html_text, cat)
            except Exception:
                html_listings = self._extract_from_html_stdlib(html_text, cat)
        else:
            html_listings = self._extract_from_html_stdlib(html_text, cat)

        combined.extend(html_listings)

        # 3. Deduplicate by canonical URL or normalized title
        return self._deduplicate_listings(combined)

    # ------------------------------------------------------------------
    # Sync & Async scrape interfaces
    # ------------------------------------------------------------------

    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Synchronously fetch and parse requested categories, isolating per-category errors."""
        listings: List[StoreListing] = []
        for cat in self._selected_categories(categories):
            url = self._category_url(cat)
            if not url:
                continue
            try:
                html_text = self.fetch_text(url)
                listings.extend(self.parse_category_html(html_text, cat))
            except Exception:
                continue
        return listings

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Asynchronously fetch and parse requested categories, isolating per-category errors."""
        selected = self._selected_categories(categories)
        cats: List[str] = []
        tasks: List[Any] = []
        for cat in selected:
            url = self._category_url(cat)
            if not url:
                continue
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
